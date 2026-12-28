"""Independent search provider manager with honest provenance & zero silent spoofing (P0-04).

Explicitly distinguishes:
- requested_provider: engine requested by user (`auto` | `google` | `tavily` | `mmx` | `bing` | `duckduckgo`)
- actual_provider:    engine that actually ran (`google_cse` | `serpapi_google` | `tavily` | `mmx` | `duckduckgo_html` | `bing_cn`)
- provider_matched:   True iff actual engine satisfies requested engine
- fallback_used:      True iff a substitute engine ran instead of the requested one
- fallback_reason:    Honest human-readable explanation when substituted
- egress_region:      Network egress of executing node (`cn` | `us` | `jp` | ...)
- language:           Search language (`zh-CN` | `ja-JP` | `en-US` | `auto`)
- target_region:      Target content region (`cn` | `jp` | `us` | `global`)
- source_site:        Optional `site:` constraint parsed from query
- executed_host:      Real hostname of the executing node
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
import socket
import subprocess
import urllib.parse
import urllib.request
from typing import Any

from . import __version__ as LINZE_VER


def worker_user_agent(role: str = "LinZe-Worker") -> str:
    return f"{role}/{LINZE_VER} (+https://github.com/13220103449/LinZe)"


def _strip_tags(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


def parse_search_intent(query: str, explicit_provider: str = "") -> dict[str, Any]:
    """Extract requested engine, language, target region, and optional site: filter."""
    raw = (query or "").strip()
    low = raw.lower()
    req_p = (explicit_provider or "").strip().lower()
    if not req_p or req_p == "auto":
        if any(k in low for k in ("google", "谷歌")):
            req_p = "google"
        elif any(k in low for k in ("bing", "必应")):
            req_p = "bing"
        elif any(k in low for k in ("duckduckgo", "ddg")):
            req_p = "duckduckgo"
        elif "tavily" in low:
            req_p = "tavily"
        else:
            req_p = "auto"

    if any(k in low for k in ("日本", "吉卜力", "东京", "大阪", "日文", "yahoo.co.jp")):
        target_region, lang = "jp", "ja-JP"
    elif any(k in low for k in ("798", "北京", "上海", "国内", "微信", "公众号", "小红书", "美团", "大众点评", "百度")):
        target_region, lang = "cn", "zh-CN"
    elif req_p == "google" or any(k in low for k in ("海外", "国际", "美国", "english", "英文", "github", "hacker news")):
        target_region, lang = "us", "en-US" if re.search(r"[a-z]{4,}", low) and not re.search(r"[\u4e00-\u9fff]", raw) else "zh-CN"
    else:
        target_region, lang = "global", "zh-CN" if re.search(r"[\u4e00-\u9fff]", raw) else "en-US"

    m_site = re.search(r"site:([a-z0-9.-]+\.[a-z]{2,})", low)
    source_site = m_site.group(1) if m_site else ""
    return {
        "requested_provider": req_p,
        "target_region": target_region,
        "language": lang,
        "source_site": source_site,
    }


def _http_get_text(url: str, *, timeout: float = 15.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": worker_user_agent("LinZe-Search")})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(512 * 1024).decode("utf-8", errors="replace")


def _run_google_api(query: str, max_results: int, target_region: str, lang: str) -> tuple[bool, str, list[dict], str]:
    cse_key = os.environ.get("GOOGLE_CSE_KEY", "").strip()
    cse_cx = os.environ.get("GOOGLE_CSE_CX", "").strip()
    if cse_key and cse_cx:
        params = {
            "key": cse_key,
            "cx": cse_cx,
            "q": query,
            "num": str(max(1, min(10, max_results))),
        }
        if target_region in ("us", "jp", "cn"):
            params["gl"] = target_region
        if lang:
            params["hl"] = lang.split("-")[0]
        try:
            body = _http_get_text("https://www.googleapis.com/customsearch/v1?" + urllib.parse.urlencode(params))
            data = json.loads(body)
            items = [
                {"title": str(x.get("title") or ""), "url": str(x.get("link") or ""), "snippet": str(x.get("snippet") or "")[:300]}
                for x in (data.get("items") or [])[:max_results]
                if x.get("link")
            ]
            return True, "google_cse", items, ""
        except Exception as exc:  # noqa: BLE001
            return False, "google_cse", [], f"Google CSE 调用失败: {type(exc).__name__}"

    serp_key = os.environ.get("SERPAPI_KEY", "").strip()
    if serp_key:
        params = {"engine": "google", "q": query, "api_key": serp_key, "num": str(max(1, min(10, max_results)))}
        if target_region in ("us", "jp", "cn"):
            params["gl"] = target_region
        if lang:
            params["hl"] = lang.split("-")[0]
        try:
            body = _http_get_text("https://serpapi.com/search.json?" + urllib.parse.urlencode(params))
            data = json.loads(body)
            items = [
                {"title": str(x.get("title") or ""), "url": str(x.get("link") or ""), "snippet": str(x.get("snippet") or "")[:300]}
                for x in (data.get("organic_results") or [])[:max_results]
                if x.get("link")
            ]
            return True, "serpapi_google", items, ""
        except Exception as exc:  # noqa: BLE001
            return False, "serpapi_google", [], f"SerpAPI Google 调用失败: {type(exc).__name__}"

    return False, "", [], "未配置 Google 搜索 API（需 GOOGLE_CSE_KEY+GOOGLE_CSE_CX 或 SERPAPI_KEY）"


def _run_tavily(query: str, max_results: int, api_key: str) -> tuple[bool, list[dict], str]:
    key = (api_key or os.environ.get("TAVILY_API_KEY", "")).strip()
    if not key:
        return False, [], "未配置 Tavily API Key"
    data_b = json.dumps({"api_key": key, "query": query, "max_results": max_results}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.tavily.com/search",
        data=data_b,
        headers={"Content-Type": "application/json", "User-Agent": worker_user_agent("LinZe-Search")},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        items = [
            {"title": str(r.get("title") or ""), "url": str(r.get("url") or ""), "snippet": str(r.get("content") or "")[:300]}
            for r in (data.get("results") or [])[:max_results]
            if r.get("url")
        ]
        return True, items, ""
    except Exception as exc:  # noqa: BLE001
        return False, [], f"Tavily 调用失败: {type(exc).__name__}"


def _run_mmx(query: str, max_results: int) -> tuple[bool, list[dict], str]:
    if not shutil.which("mmx"):
        return False, [], "未安装 mmx CLI"
    try:
        r = subprocess.run(
            ["mmx", "search", "query", "--q", query, "--output", "json", "--quiet"],
            capture_output=True, text=True, timeout=35,
        )
        if r.returncode != 0:
            return False, [], (r.stderr or r.stdout)[:160]
        data = json.loads(r.stdout[r.stdout.find("{"):])
        res = data.get("organic") or data.get("results") or []
        items = [
            {
                "title": str(x.get("title") or ""),
                "url": str(x.get("link") or x.get("url") or ""),
                "snippet": re.sub(r"\s+", " ", str(x.get("snippet") or ""))[:300],
            }
            for x in res[:max_results]
            if (x.get("link") or x.get("url"))
        ]
        return True, items, ""
    except Exception as exc:  # noqa: BLE001
        return False, [], f"mmx 搜索失败: {type(exc).__name__}"


def _run_ddg(query: str, max_results: int, target_region: str = "global") -> tuple[bool, list[dict], str]:
    kl_map = {"cn": "cn-zh", "jp": "jp-jp", "us": "us-en"}
    params = {"q": query}
    if target_region in kl_map:
        params["kl"] = kl_map[target_region]
    try:
        body = _http_get_text("https://html.duckduckgo.com/html/?" + urllib.parse.urlencode(params))
    except Exception as exc:  # noqa: BLE001
        return False, [], f"{type(exc).__name__}: {str(exc)[:160]}"
    items: list[dict[str, Any]] = []
    for m in re.finditer(
        r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
        body, re.S,
    ):
        href = html.unescape(m.group(1))
        if "uddg=" in href:
            parsed_q = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
            if parsed_q.get("uddg"):
                href = parsed_q["uddg"][0]
        title = _strip_tags(m.group(2))
        if href.startswith(("http://", "https://")) and title:
            items.append({"title": title, "url": href, "snippet": ""})
        if len(items) >= max(1, min(12, int(max_results))):
            break
    return True, items, ""


def _run_bing(query: str, max_results: int) -> tuple[bool, list[dict], str]:
    try:
        body = _http_get_text("https://cn.bing.com/search?" + urllib.parse.urlencode({"q": query}))
    except Exception as exc:  # noqa: BLE001
        return False, [], f"{type(exc).__name__}: {str(exc)[:160]}"
    items: list[dict[str, Any]] = []
    for block in re.findall(r'<li class="b_algo"(.*?)</li>', body, re.S):
        m = re.search(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not m:
            continue
        snip = re.search(r"<p[^>]*>(.*?)</p>", block, re.S)
        items.append({
            "title": _strip_tags(m.group(2)),
            "url": html.unescape(m.group(1)),
            "snippet": _strip_tags(snip.group(1))[:300] if snip else "",
        })
        if len(items) >= max(1, min(12, int(max_results))):
            break
    return True, items, ""


def run_search(
    query: str,
    *,
    max_results: int = 6,
    provider: str = "auto",
    allow_fallback: bool = True,
    tavily_api_key: str = "",
    egress_region: str = "unknown",
    node_name: str = "",
) -> dict[str, Any]:
    """Execute search with strict provenance & zero silent provider substitution."""
    q = (query or "").strip()
    if not q:
        return {"ok": False, "error": "搜索词不能为空"}

    intent = parse_search_intent(q, explicit_provider=provider)
    req_p = intent["requested_provider"]
    target_region = intent["target_region"]
    lang = intent["language"]
    source_site = intent["source_site"]
    n = max(1, min(12, int(max_results or 6)))
    host = socket.gethostname()

    def _pack(ok: bool, actual: str, items: list[dict], *, matched: bool, fb: bool, fb_reason: str = "", err: str = "") -> dict[str, Any]:
        notice = ""
        if fb and fb_reason:
            notice = f"注意：你指定使用「{req_p}」，但{fb_reason}；实际改用替代引擎「{actual}」，不能视为 {req_p} 原生结果。"
        return {
            "ok": ok,
            "query": q,
            "requested_provider": req_p,
            "actual_provider": actual,
            "provider_matched": matched,
            "fallback_used": fb,
            "fallback_reason": fb_reason,
            "honest_notice": notice,
            "egress_region": egress_region or "unknown",
            "target_region": target_region,
            "language": lang,
            "source_site": source_site,
            "executed_host": host,
            "executed_node": node_name or host,
            "items": items,
            "evidence": [
                {"kind": "provider", "value": actual, "requested": req_p, "fallback_used": fb},
                {"kind": "host", "value": host, "egress_region": egress_region or "unknown"},
            ] + [{"kind": "search_url", "value": x["url"]} for x in items],
            "error": err,
        }

    # 1. User explicitly asked for Google
    if req_p == "google":
        ok_g, act_g, items_g, err_g = _run_google_api(q, n, target_region, lang)
        if ok_g and items_g:
            return _pack(True, act_g, items_g, matched=True, fb=False)
        if not allow_fallback:
            return _pack(False, "none", [], matched=False, fb=False, fb_reason=err_g, err=err_g)
        ok_d, items_d, err_d = _run_ddg(q, n, target_region)
        if ok_d:
            return _pack(True, "duckduckgo_html", items_d, matched=False, fb=True, fb_reason=err_g)
        ok_b, items_b, err_b = _run_bing(q, n)
        if ok_b:
            return _pack(True, "bing_cn", items_b, matched=False, fb=True, fb_reason=err_g)
        return _pack(False, "none", [], matched=False, fb=True, fb_reason=err_g, err="; ".join(filter(None, [err_g, err_d, err_b])))

    # 2. User explicitly asked for Bing
    if req_p == "bing":
        ok_b, items_b, err_b = _run_bing(q, n)
        if ok_b:
            return _pack(True, "bing_cn", items_b, matched=True, fb=False)
        if not allow_fallback:
            return _pack(False, "none", [], matched=False, fb=False, err=err_b)
        ok_d, items_d, err_d = _run_ddg(q, n, target_region)
        return _pack(ok_d, "duckduckgo_html" if ok_d else "none", items_d, matched=False, fb=True, fb_reason=err_b, err=err_d)

    # 3. User explicitly asked for DuckDuckGo
    if req_p == "duckduckgo":
        ok_d, items_d, err_d = _run_ddg(q, n, target_region)
        if ok_d:
            return _pack(True, "duckduckgo_html", items_d, matched=True, fb=False)
        if not allow_fallback:
            return _pack(False, "none", [], matched=False, fb=False, err=err_d)
        ok_b, items_b, err_b = _run_bing(q, n)
        return _pack(ok_b, "bing_cn" if ok_b else "none", items_b, matched=False, fb=True, fb_reason=err_d, err=err_b)

    # 4. User explicitly asked for Tavily
    if req_p == "tavily":
        ok_t, items_t, err_t = _run_tavily(q, n, tavily_api_key)
        if ok_t:
            return _pack(True, "tavily", items_t, matched=True, fb=False)
        if not allow_fallback:
            return _pack(False, "none", [], matched=False, fb=False, err=err_t)
        ok_d, items_d, err_d = _run_ddg(q, n, target_region)
        return _pack(ok_d, "duckduckgo_html" if ok_d else "none", items_d, matched=False, fb=True, fb_reason=err_t, err=err_d)

    # 5. Auto mode: prefer Tavily -> mmx (only if configured) -> DDG -> Bing
    errors: list[str] = []
    if tavily_api_key or os.environ.get("TAVILY_API_KEY"):
        ok_t, items_t, err_t = _run_tavily(q, n, tavily_api_key)
        if ok_t and items_t:
            return _pack(True, "tavily", items_t, matched=True, fb=False)
        if err_t:
            errors.append(err_t)
    if target_region == "cn" and shutil.which("mmx"):
        ok_m, items_m, err_m = _run_mmx(q, n)
        if ok_m and items_m:
            return _pack(True, "mmx", items_m, matched=True, fb=False)
        if err_m:
            errors.append(err_m)
    ok_d, items_d, err_d = _run_ddg(q, n, target_region)
    if ok_d and items_d:
        return _pack(True, "duckduckgo_html", items_d, matched=True, fb=False)
    if err_d:
        errors.append(err_d)
    ok_b, items_b, err_b = _run_bing(q, n)
    if ok_b and items_b:
        return _pack(True, "bing_cn", items_b, matched=True, fb=False)
    if err_b:
        errors.append(err_b)
    return _pack(False, "none", [], matched=False, fb=False, err="; ".join(errors or ["无结果"]))
