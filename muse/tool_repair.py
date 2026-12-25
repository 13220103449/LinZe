"""Schema-guided tool-call repair & argument coercion.

Adapted from NousResearch/hermes-agent `tools/arg_coercion.py` and OpenClaw `packages/tool-call-repair/`.
Helps small, free, and local models execute tools reliably without breaking strict contracts.
"""
from __future__ import annotations

import json
import re
from typing import Any

_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*([\s\S]*?)\s*```\s*$", re.I)
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")
_PLAIN_BRACKET_RE = re.compile(r"(?:^|\n)[ \t]*\[tool:([A-Za-z0-9_-]+)\][ \t]*(\{[\s\S]*?\})", re.I)
_PLAIN_XML_RE = re.compile(r"<function=([A-Za-z0-9_-]+)>\s*(\{[\s\S]*?\})\s*</function>", re.I)


def repair_json_args(raw: Any) -> dict[str, Any]:
    """Parse tool-call JSON arguments tolerating code fences, trailing commas, and surrounding text."""
    if isinstance(raw, dict):
        return dict(raw)
    s = str(raw or "").strip()
    if not s:
        return {}
    m = _FENCE_RE.match(s)
    if m:
        s = m.group(1).strip()
    for candidate in (s, _TRAILING_COMMA_RE.sub(r"\1", s)):
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
        except (ValueError, TypeError):
            pass
    # Extract outermost balanced {...} if model wrapped JSON with commentary
    start = s.find("{")
    end = s.rfind("}")
    if start != -1 and end > start:
        chunk = _TRAILING_COMMA_RE.sub(r"\1", s[start:end + 1])
        obj = json.loads(chunk)
        if not isinstance(obj, dict):
            raise ValueError("arguments must be an object")
        return obj
    raise ValueError("arguments must be a JSON object")


def _coerce_scalar(value: str, expected: str | list[str]) -> Any:
    types = [expected] if isinstance(expected, str) else list(expected)
    trimmed = value.strip()
    low = trimmed.lower()
    if "null" in types and low in ("null", "none"):
        return None
    if "boolean" in types:
        if low == "true":
            return True
        if low == "false":
            return False
    if "integer" in types and re.fullmatch(r"[+-]?\d+", trimmed):
        return int(trimmed)
    if "number" in types:
        try:
            if "." in trimmed or "e" in low or re.fullmatch(r"[+-]?\d+", trimmed):
                num = float(trimmed)
                return int(num) if ("integer" in types and num.is_integer()) else num
        except ValueError:
            pass
    if ("array" in types and trimmed.startswith("[")) or ("object" in types and trimmed.startswith("{")):
        try:
            parsed = json.loads(trimmed)
            if ("array" in types and isinstance(parsed, list)) or ("object" in types and isinstance(parsed, dict)):
                return parsed
        except (ValueError, TypeError):
            pass
    return value


def coerce_tool_args(args: dict[str, Any], parameters_schema: dict | None) -> dict[str, Any]:
    """Conservatively coerce string-encoded args to match a tool's JSON Schema."""
    if not isinstance(args, dict) or not isinstance(parameters_schema, dict):
        return args
    props = parameters_schema.get("properties")
    if not isinstance(props, dict):
        return args
    out = dict(args)
    for k, v in list(out.items()):
        ps = props.get(k)
        if not isinstance(ps, dict):
            continue
        expected = ps.get("type")
        if not expected:
            continue
        types = [expected] if isinstance(expected, str) else list(expected)
        if "string" in types and isinstance(v, str):
            continue
        if isinstance(v, str):
            coerced = _coerce_scalar(v, types)
            if coerced is not v:
                out[k] = coerced
                continue
            if "array" in types and "string" not in types:
                out[k] = [v]
        elif v is not None and not isinstance(v, (list, tuple)) and types == ["array"]:
            out[k] = [v]
    return out


def extract_plain_text_tool_calls(text: str, allowed_names: set[str] | None = None) -> tuple[str, list[dict]]:
    """Recover plain-text `[tool:name] {...}` or `<function=name>{...}</function>` tool calls.

    Returns (cleaned_text, synthetic_openai_tool_calls). Only matches names inside `allowed_names`
    when provided so ordinary prose/examples are never mistaken for executable calls.
    """
    src = str(text or "")
    if not src or ("[tool:" not in src.lower() and "<function=" not in src.lower()):
        return src, []
    found: list[dict] = []
    spans: list[tuple[int, int]] = []
    for pat in (_PLAIN_BRACKET_RE, _PLAIN_XML_RE):
        for m in pat.finditer(src):
            name = m.group(1).strip()
            if allowed_names is not None and name not in allowed_names:
                continue
            try:
                parsed = repair_json_args(m.group(2))
            except (ValueError, json.JSONDecodeError):
                continue
            spans.append((m.start(), m.end()))
            found.append({
                "id": f"repair_{len(found) + 1}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(parsed, ensure_ascii=False)},
            })
    if not found:
        return src, []
    cleaned = src
    for start, end in sorted(spans, reverse=True):
        cleaned = (cleaned[:start] + cleaned[end:]).strip()
    return cleaned, found
