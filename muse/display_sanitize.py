"""Display-layer sanitization for SQLite, SSE, and UI wire envelopes.

Ported from MiniMax-AI/minimax-code:
  - `packages/agent-core/src/event-bridge/display-sanitize.ts` (inline binary strip)
  - `docs/hooks.md` (terminal ANSI/control sequence stripping)

Guarantees:
  - Input objects are NEVER mutated (deep-copied before stripping), so in-memory
    tool results fed back to the LLM retain their original binary content.
  - Drops `image` / `video` / `audio` / `file` inline base64 content blocks and
    large (>=1024 char) base64-shaped `data` payloads from display/DB/SSE copies.
  - Preserves non-binary metadata (`details`, `tool`, `ok`, `args_bytes`, etc.).
"""
from __future__ import annotations

import copy
import json
import re
from typing import Any

INLINE_BINARY_THRESHOLD = 1024
_BASE64_SAMPLE_RE = re.compile(r"^[A-Za-z0-9+/_=\s-]+$")
_DATA_URI_B64_RE = re.compile(r"data:[a-zA-Z0-9.+/-]+;base64,[A-Za-z0-9+/=\s]{1024,}")
_ANSI_RE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"      # CSI sequences
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC sequences
    r"|\x1b[@-Z\\-_]"               # 2-char ESC sequences
)
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_BINARY_BLOCK_TYPES = frozenset({"image", "video", "audio", "file"})


def strip_terminal_controls(text: str) -> str:
    """Remove ANSI escape codes and C0/DEL control chars (preserving \\n and \\t)."""
    if not text:
        return ""
    cleaned = _ANSI_RE.sub("", str(text))
    return _CTRL_RE.sub("", cleaned)


def is_likely_base64(value: str) -> bool:
    if not value:
        return False
    sample = value[:256]
    return bool(_BASE64_SAMPLE_RE.match(sample))


def is_inline_binary_block(block: Any) -> bool:
    """True when a structured content block carries inline binary data."""
    if not isinstance(block, dict):
        return False
    data = block.get("data")
    if not isinstance(data, str):
        return False
    btype = str(block.get("type") or "").lower()
    if btype in _BINARY_BLOCK_TYPES:
        return True
    return len(data) >= INLINE_BINARY_THRESHOLD and is_likely_base64(data)


def _strip_data_uris(text: str) -> str:
    if "base64," not in text or len(text) < INLINE_BINARY_THRESHOLD:
        return text
    return _DATA_URI_B64_RE.sub(
        lambda m: f"<omitted:inline-base64 {len(m.group(0))} bytes>",
        text,
    )


def sanitize_value_for_display(value: Any, *, _copy: bool = True) -> Any:
    """Return a display-safe copy with inline binary/base64 stripped."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _strip_data_uris(value)
    if _copy:
        value = copy.deepcopy(value)
    if isinstance(value, list):
        return [
            sanitize_value_for_display(item, _copy=False)
            for item in value
            if not is_inline_binary_block(item)
        ]
    if isinstance(value, dict):
        out: dict[Any, Any] = {}
        for k, v in value.items():
            if k == "content" and isinstance(v, list):
                out[k] = [
                    sanitize_value_for_display(b, _copy=False)
                    for b in v
                    if not is_inline_binary_block(b)
                ]
            elif k == "data" and isinstance(v, str) and len(v) >= INLINE_BINARY_THRESHOLD and is_likely_base64(v):
                out[k] = f"<omitted:binary {len(v)} bytes>"
            else:
                out[k] = sanitize_value_for_display(v, _copy=False)
        return out
    return value


def sanitize_wire_tool_result(raw: str) -> str:
    """Sanitize an already-serialized tool result string before DB/SSE output."""
    if not isinstance(raw, str) or not raw:
        return raw
    stripped = raw.lstrip()
    if stripped and stripped[0] in "{[":
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return f"<omitted:invalid-json {len(raw)} bytes>" if len(raw) > INLINE_BINARY_THRESHOLD and is_likely_base64(stripped) else _strip_data_uris(raw)
        cleaned = sanitize_value_for_display(parsed)
        return json.dumps(cleaned, ensure_ascii=False)
    if len(raw) > INLINE_BINARY_THRESHOLD and is_likely_base64(stripped):
        return f"<omitted:non-json {len(raw)} bytes>"
    return _strip_data_uris(raw)


def sanitize_message_for_display(msg: dict) -> dict:
    """Return a display-safe copy of a message dict for SSE / HTTP API payloads."""
    out = dict(msg)
    if "meta" in out and isinstance(out["meta"], dict):
        out["meta"] = sanitize_value_for_display(out["meta"])
    if "content" in out and isinstance(out["content"], str):
        out["content"] = _strip_data_uris(out["content"])
    return out
