"""Per-tool context size observability.

Ported from MiniMax-AI/minimax-code `packages/agent-core/src/pi-turn-runner/tool-context-size.ts`
(MIT License, pure Python stdlib).

Fail-open measurement of argument and result bytes/estimated tokens per tool
name, surfacing the `largest` context offender for `/api/context/budget` and UI.
"""
from __future__ import annotations

import json
from typing import Any

_UNSERIALIZABLE = "[unserializable]"


def _safe_json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return _UNSERIALIZABLE


def estimate_text_tokens(text: str) -> int:
    """Conservative mixed CJK/English estimate (~3 UTF-8 bytes per token)."""
    if not text:
        return 0
    return max(1, len(text.encode("utf-8", errors="replace")) // 3)


def measure_bytes_and_tokens(text: str) -> tuple[int, int]:
    b = len(text.encode("utf-8", errors="replace"))
    t = max(1, b // 3) if b > 0 else 0
    return b, t


def measure_tool_context(messages: list[dict]) -> dict[str, Any]:
    """Measure tool argument & result footprint from OpenAI-format message list."""
    by_call_id: dict[str, str] = {}
    by_tool: dict[str, dict[str, int]] = {}
    totals = {
        "argument_bytes": 0,
        "argument_tokens": 0,
        "result_bytes": 0,
        "result_tokens": 0,
        "item_count": 0,
    }
    largest: dict[str, Any] | None = None

    def record(tool_name: str, kind: str, b: int, t: int) -> None:
        nonlocal largest
        entry = by_tool.setdefault(
            tool_name,
            {"calls": 0, "argument_bytes": 0, "argument_tokens": 0, "result_bytes": 0, "result_tokens": 0},
        )
        if kind == "arguments":
            entry["calls"] += 1
            entry["argument_bytes"] += b
            entry["argument_tokens"] += t
            totals["argument_bytes"] += b
            totals["argument_tokens"] += t
        else:
            entry["result_bytes"] += b
            entry["result_tokens"] += t
            totals["result_bytes"] += b
            totals["result_tokens"] += t
        totals["item_count"] += 1
        cand = {"kind": kind, "tool": tool_name, "bytes": b, "tokens": t}
        if largest is None or cand["tokens"] > largest["tokens"] or (
            cand["tokens"] == largest["tokens"] and cand["bytes"] > largest["bytes"]
        ):
            largest = cand

    for msg in messages:
        role = msg.get("role")
        if role == "assistant":
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function") or {}
                tname = str(fn.get("name") or "unknown")
                cid = str(tc.get("id") or "")
                if cid:
                    by_call_id[cid] = tname
                args_raw = fn.get("arguments")
                txt = args_raw if isinstance(args_raw, str) else _safe_json(args_raw)
                b, t = measure_bytes_and_tokens(txt)
                record(tname, "arguments", b, t)
        elif role == "tool":
            cid = str(msg.get("tool_call_id") or "")
            tname = by_call_id.get(cid, "unknown")
            txt = msg.get("content")
            if not isinstance(txt, str):
                txt = _safe_json(txt)
            b, t = measure_bytes_and_tokens(txt)
            record(tname, "result", b, t)

    ranked = sorted(
        ({"tool": k, **v} for k, v in by_tool.items()),
        key=lambda x: -(x["argument_bytes"] + x["result_bytes"]),
    )
    return {**totals, "by_tool": ranked, "largest": largest}


def measure_stored_tool_usage(rows: list[dict]) -> dict[str, Any]:
    """Aggregate tool footprint from persisted `messages` rows (`meta.tools`)."""
    by_tool: dict[str, dict[str, int]] = {}
    totals = {
        "argument_bytes": 0,
        "argument_tokens": 0,
        "result_bytes": 0,
        "result_tokens": 0,
        "item_count": 0,
    }
    largest: dict[str, Any] | None = None

    def consider(kind: str, tname: str, b: int, t: int) -> None:
        nonlocal largest
        cand = {"kind": kind, "tool": tname, "bytes": b, "tokens": t}
        if largest is None or cand["tokens"] > largest["tokens"] or (
            cand["tokens"] == largest["tokens"] and cand["bytes"] > largest["bytes"]
        ):
            largest = cand

    for row in rows:
        meta = row.get("meta")
        if not isinstance(meta, dict):
            continue
        for u in meta.get("tools") or []:
            if not isinstance(u, dict):
                continue
            tname = str(u.get("tool") or "unknown")
            ab = int(u.get("args_bytes") or len(_safe_json(u.get("args") or {}).encode("utf-8", "replace")))
            rb = int(u.get("result_bytes") or len(str(u.get("result") or "").encode("utf-8", "replace")))
            at = max(1, ab // 3) if ab > 0 else 0
            rt = max(1, rb // 3) if rb > 0 else 0
            entry = by_tool.setdefault(
                tname,
                {"calls": 0, "argument_bytes": 0, "argument_tokens": 0, "result_bytes": 0, "result_tokens": 0},
            )
            entry["calls"] += 1
            entry["argument_bytes"] += ab
            entry["argument_tokens"] += at
            entry["result_bytes"] += rb
            entry["result_tokens"] += rt
            totals["argument_bytes"] += ab
            totals["argument_tokens"] += at
            totals["result_bytes"] += rb
            totals["result_tokens"] += rt
            totals["item_count"] += 2
            consider("arguments", tname, ab, at)
            consider("result", tname, rb, rt)

    ranked = sorted(
        ({"tool": k, **v} for k, v in by_tool.items()),
        key=lambda x: -(x["argument_bytes"] + x["result_bytes"]),
    )
    return {**totals, "by_tool": ranked, "largest": largest}
