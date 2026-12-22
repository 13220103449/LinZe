"""External AI CLI discovery and multi-perspective roundtable."""
from __future__ import annotations

import shutil

EXTERNAL_CLIS = [
    ("opencode", "OpenCode 终端编程 Agent"),
    ("codex", "OpenAI Codex CLI"),
    ("claude", "Claude Code CLI"),
    ("gemini", "Gemini CLI"),
    ("ollama", "Ollama 本机模型运行时"),
    ("mmx", "MiniMax mmx CLI"),
]


def detect_external_ais() -> list[dict]:
    out = []
    for binary, desc in EXTERNAL_CLIS:
        path = shutil.which(binary)
        out.append({"name": binary, "desc": desc, "installed": bool(path), "path": path or ""})
    return out


def run_roundtable(agent, topic: str, perspectives: list[str] | None = None) -> dict:
    """Multi-perspective roundtable using active LLM (clearly labels each perspective)."""
    perspectives = perspectives or ["理性分析派（拆解成本、风险与数据）", "直觉创意派（找新机会与破局点）", "长期主义派（站在 3 年后回头看）"]
    results = []
    for p in perspectives[:4]:
        msgs = [
            {"role": "system", "content": f"你是多视角圆桌会议中的「{p}」。请针对用户的问题给出简洁、有锋芒的独立观点（不超过 180 字），直接说结论和理由。"},
            {"role": "user", "content": topic},
        ]
        try:
            r = agent.llm.chat(msgs, tools=None, max_tokens=450)
            results.append({"perspective": p, "view": (r.get("content") or "").strip()})
        except Exception as e:  # noqa: BLE001
            results.append({"perspective": p, "view": f"（调用失败：{e}）"})
    return {"topic": topic, "model": agent.cfg.get("llm", {}).get("model", ""), "perspectives": results}
