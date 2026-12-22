"""Multi-provider, multi-model pool with task-aware autonomous routing (strong / fast / free tiers)."""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime

TIERS = {
    "strong": {"label": "大模型（推理/代码/方案）", "short": "大模型"},
    "fast": {"label": "小模型（日常/问答/整理）", "short": "小模型"},
    "free": {"label": "免费模型（翻译/草稿/杂活）", "short": "免费"},
}

_FREE_MODEL_PAT = re.compile(
    r"(:free\b|[-_/]free\b|\bfree[-_/]|glm-4-flash|ernie-speed|ernie-lite|spark-lite|hunyuan-lite|doubao-lite|\b(0\.5|1|1\.5|2|3|4|7|8|9)b\b)",
    re.I,
)
_STRONG_MODEL_PAT = re.compile(
    r"(reasoner|\br1\b|\bo1\b|\bo3\b|\bo4\b|opus|sonnet|\bpro\b|\bmax\b|ultra|coder|gpt-5|gpt-4(?!o-mini)|claude-4|claude-3\.7|claude-3\.5-sonnet|deepseek-v3|deepseek-r1|minimax-m[12]|abab6\.5|kimi-k2|qwen3-235b|\b(70|72|235|405|671)b\b)",
    re.I,
)
_FAST_MODEL_PAT = re.compile(
    r"(mini|flash|haiku|turbo|lite|nano|small|instant|deepseek-chat|\b(14|27|32)b\b)",
    re.I,
)


def infer_model_tier(model_id: str, provider_name: str = "") -> str:
    """Automatically infer model tier (strong / fast / free) from model ID and provider name."""
    s = f"{model_id or ''} {provider_name or ''}".lower()
    if _FREE_MODEL_PAT.search(s):
        return "free"
    if _STRONG_MODEL_PAT.search(s):
        return "strong"
    if _FAST_MODEL_PAT.search(s):
        return "fast"
    return "fast"

STRONG_PAT = re.compile(
    r"(代码|编程|脚本|bug|报错|重构|架构|方案|策划|分析|报表|盈利|策略|合同|研究|深入|详细|对比|写一篇|长文|设计|部署|安全|审计|sql|python|javascript|api)",
    re.I,
)
FREE_PAT = re.compile(
    r"(翻译|起个?名|头脑风暴|草稿|润色|改写|笑话|随便聊聊|打卡|清单|测试|试试|扩写|缩写|表情)",
    re.I,
)


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def _mask(key: str) -> str:
    k = (key or "").strip()
    if not k:
        return ""
    if len(k) <= 8:
        return k[:2] + "•••"
    return k[:4] + "••••" + k[-4:]


def get_pool(store) -> list[dict]:
    raw = store.get_setting("llm_pool", None)
    return raw if isinstance(raw, list) else []


def save_pool(store, pool: list[dict]) -> None:
    store.set_setting("llm_pool", pool)


def public_pool(store) -> list[dict]:
    """Return pool with masked API keys (never leaks plaintext keys to frontend)."""
    out = []
    for p in get_pool(store):
        cp = {
            "id": p["id"],
            "name": p["name"],
            "base_url": p["base_url"],
            "has_key": bool(p.get("api_key")),
            "api_key_masked": _mask(p.get("api_key") or ""),
            "enabled": bool(p.get("enabled", True)),
            "models": list(p.get("models") or []),
            "updated_at": p.get("updated_at") or "",
        }
        out.append(cp)
    return out


def add_provider(store, name: str, base_url: str, api_key: str = "",
                 first_model: str = "", first_tier: str = "auto") -> dict:
    name = (name or "").strip()
    base_url = (base_url or "").strip().rstrip("/")
    if not name or not base_url:
        return {"ok": False, "error": "接入商名称和 API 网址不能为空"}
    pool = get_pool(store)
    pid = "pv_" + uuid.uuid4().hex[:8]
    models = []
    if (first_model or "").strip():
        auto = not first_tier or first_tier == "auto" or first_tier not in TIERS
        tier = infer_model_tier(first_model, name) if auto else first_tier
        models.append({"id": first_model.strip(), "label": first_model.strip(), "tier": tier,
                       "enabled": True, "auto_tier": auto})
    pool.append({
        "id": pid,
        "name": name,
        "base_url": base_url,
        "api_key": (api_key or "").strip(),
        "enabled": True,
        "models": models,
        "updated_at": _now(),
    })
    save_pool(store, pool)
    return {"ok": True, "id": pid, "providers": public_pool(store)}


def update_provider(store, pid: str, name: str | None = None, base_url: str | None = None,
                    api_key: str | None = None, enabled: bool | None = None) -> dict:
    pool = get_pool(store)
    for p in pool:
        if p["id"] == pid:
            if name is not None and name.strip():
                p["name"] = name.strip()
            if base_url is not None and base_url.strip():
                p["base_url"] = base_url.strip().rstrip("/")
            if api_key is not None and api_key.strip():
                p["api_key"] = api_key.strip()
            if enabled is not None:
                p["enabled"] = bool(enabled)
            p["updated_at"] = _now()
            save_pool(store, pool)
            return {"ok": True, "providers": public_pool(store)}
    return {"ok": False, "error": "未找到该接入商"}


def delete_provider(store, pid: str) -> dict:
    pool = [p for p in get_pool(store) if p["id"] != pid]
    save_pool(store, pool)
    return {"ok": True, "providers": public_pool(store)}


def add_model(store, pid: str, model_id: str, tier: str = "auto", label: str = "") -> dict:
    mid = (model_id or "").strip()
    if not mid:
        return {"ok": False, "error": "模型名称不能为空"}
    pool = get_pool(store)
    for p in pool:
        if p["id"] == pid:
            models = p.setdefault("models", [])
            if any(m["id"] == mid for m in models):
                return {"ok": False, "error": "该厂商下已存在同名模型"}
            auto = not tier or tier == "auto" or tier not in TIERS
            t = infer_model_tier(mid, p.get("name", "")) if auto else tier
            models.append({"id": mid, "label": (label or mid).strip(), "tier": t,
                           "enabled": True, "auto_tier": auto})
            p["updated_at"] = _now()
            save_pool(store, pool)
            return {"ok": True, "tier": t, "auto_tier": auto, "providers": public_pool(store)}
    return {"ok": False, "error": "未找到该接入商"}


def update_model(store, pid: str, model_id: str, tier: str | None = None,
                 enabled: bool | None = None) -> dict:
    pool = get_pool(store)
    for p in pool:
        if p["id"] == pid:
            for m in p.get("models") or []:
                if m["id"] == model_id:
                    if tier in TIERS:
                        m["tier"] = tier
                    if enabled is not None:
                        m["enabled"] = bool(enabled)
                    p["updated_at"] = _now()
                    save_pool(store, pool)
                    return {"ok": True, "providers": public_pool(store)}
    return {"ok": False, "error": "未找到该模型"}


def delete_model(store, pid: str, model_id: str) -> dict:
    pool = get_pool(store)
    for p in pool:
        if p["id"] == pid:
            p["models"] = [m for m in (p.get("models") or []) if m["id"] != model_id]
            p["updated_at"] = _now()
            save_pool(store, pool)
            return {"ok": True, "providers": public_pool(store)}
    return {"ok": False, "error": "未找到该接入商"}


def classify_task_tier(text: str) -> str:
    """Decide whether a user message belongs to strong / fast / free tier."""
    s = (text or "").strip()
    if not s:
        return "fast"
    if len(s) >= 220 or STRONG_PAT.search(s):
        return "strong"
    if FREE_PAT.search(s):
        return "free"
    return "fast"


def pick_model_for_task(store, text: str = "", preferred_tier: str | None = None) -> dict | None:
    """Pick the best enabled model for the task's tier (division of labor, NOT blind failover)."""
    want = preferred_tier if preferred_tier in TIERS else classify_task_tier(text)
    fallback_order = {
        "strong": ["strong", "fast", "free"],
        "fast": ["fast", "free", "strong"],
        "free": ["free", "fast", "strong"],
    }[want]
    pool = get_pool(store)
    candidates: dict[str, list[dict]] = {"strong": [], "fast": [], "free": []}
    for p in pool:
        if not p.get("enabled", True):
            continue
        for m in p.get("models") or []:
            if not m.get("enabled", True):
                continue
            mt = m.get("tier") if m.get("tier") in TIERS else "fast"
            candidates[mt].append({
                "provider_id": p["id"],
                "provider_name": p["name"],
                "base_url": p["base_url"],
                "api_key": p.get("api_key") or "",
                "model": m["id"],
                "label": m.get("label") or m["id"],
                "tier": mt,
                "wanted_tier": want,
                "exact_match": (mt == want),
            })
    for t in fallback_order:
        if candidates[t]:
            return candidates[t][0]
    return None


def routing_summary(store) -> dict:
    """Preview which model currently handles each tier."""
    return {
        tier: pick_model_for_task(store, preferred_tier=tier)
        for tier in ("strong", "fast", "free")
    }
