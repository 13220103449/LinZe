"""Opt-in Chat Completions transport. No redirect of credentials."""

import json
import os
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import re
import time
from contextvars import ContextVar

pictures = ContextVar("pictures",default=())
preview = ContextVar("reply_preview",default=None)


def read_stream(response,show):
    content = ""
    usage = {}
    reason = None
    remaining = 2_000_000
    next_update = 0
    while True:
        line = response.readline(remaining+1)
        remaining -= len(line)
        if not line or remaining < 0:
            raise ValueError("Incomplete or oversized stream")
        if not line.startswith(b"data:"):
            continue
        raw = line[5:].strip()
        if raw == b"[DONE]":
            break
        item = json.loads(raw)
        usage = item.get("usage") or usage
        if not item.get("choices"):
            continue
        choice = item["choices"][0]
        content += choice.get("delta",{}).get("content") or ""
        reason = choice.get("finish_reason") or reason
        if time.monotonic() >= next_update:
            next_update = time.monotonic()+0.35
            match = re.match(r'^\s*\{\s*"answer"\s*:\s*"',content)
            if match:
                partial = content[match.end():]
                try:
                    text = json.JSONDecoder().raw_decode('"'+partial+'"')[0]
                except ValueError:
                    continue
                show(text[:16000])
    return {"choices":[{"message":{"content":content},"finish_reason":reason}],"usage":usage}

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def from_env(prefix="LINZE_"):
    url, key, name = (
        os.getenv(prefix + k, "").strip() for k in ("URL", "KEY", "MODEL")
    )
    if key=="@vault":
        from .vault import secret
        key=secret(prefix+"KEY")
    target = urlsplit(url)
    local = prefix=="LINZE_LOCAL_" and target.hostname in ("localhost","127.0.0.1","::1")
    if (
        (not key and not local)
        or not name
        or (target.scheme != "https" and not (local and target.scheme=="http"))
        or (prefix=="LINZE_LOCAL_" and not local)
        or not target.hostname
        or target.username is not None
        or target.query
        or target.fragment
    ):
        raise ValueError("Set LINZE_URL (HTTPS), LINZE_KEY and LINZE_MODEL")
    from urllib.request import ProxyHandler
    client = build_opener(ProxyHandler({}),NoRedirect()) if local else build_opener(NoRedirect())

    def call(system, data, cap=None, row=None):
        body = {
            "model": name,
            "messages": [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": json.dumps(
                        data, ensure_ascii=False, separators=(",", ":")
                    ),
                },
            ],
        }
        if pictures.get():
            msg=body["messages"][1]
            msg["content"]=[{"type":"text","text":msg["content"]}]+[
                {"type":"image_url","image_url":{"url":"data:image/jpeg;base64,"+b}} for b in pictures.get()]
        if cap is not None:
            body["max_tokens"] = cap
        show = preview.get() if os.getenv("LINZE_STREAM")=="1" and "question" in data else None
        if show:
            body.update(stream=True,stream_options={"include_usage":True})
        req = Request(
            url,
            json.dumps(body).encode(),
            {"Content-Type": "application/json", "Authorization": "Bearer " + key},
        )
        with client.open(req, timeout=60) as response:
            if show:
                parsed = read_stream(response,show)
            else:
                raw = response.read(2_000_001)
                if len(raw) > 2_000_000:
                    raise ValueError("Response too large")
                parsed = json.loads(raw)
        response = parsed
        usage = response.get("usage") or {}
        if row is not None:
            for k, v in [
                ("prompt_tokens", "input"),
                ("completion_tokens", "output"),
                ("total_tokens", "total"),
            ]:
                if type(usage.get(k)) is int:
                    row[v] = usage[k]
            if "input" in row and "output" in row:
                row.setdefault("total", row["input"] + row["output"])
            cached = (usage.get("prompt_tokens_details") or {}).get(
                "cached_tokens", usage.get("prompt_cache_hit_tokens")
            )
            if type(cached) is int:
                row["cached"] = cached
        choice = response["choices"][0]
        if choice.get("finish_reason") == "length":
            from .budget import Pause

            raise Pause("输出达到上限，未把截断内容当作完成。请提高档位或拆分任务。")
        obj = json.loads(choice["message"]["content"])
        if not isinstance(obj, dict):
            raise ValueError("Expected a JSON object")
        return obj

    import hashlib
    call.credential_id=hashlib.sha256(key.encode()).digest() if key else None
    call.model_name=name
    call.metered = True
    return call
