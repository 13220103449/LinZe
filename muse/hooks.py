"""Synchronous command Hooks with display-only `systemMessage` isolation.

Ported from MiniMax-AI/minimax-code `docs/hooks.md` (MIT License, pure stdlib).

A command Hook receives an event JSON payload on stdin and prints one JSON object
to stdout with exit code 0:
  - `systemMessage`: persisted as role='hook_notice' in display history (ANSI /
    terminal control sequences stripped). It is NEVER sent to the LLM, NEVER
    included in compaction input, and excluded from Markdown export/copy.
  - `decision`: `"block"` with optional `reason` can block `UserPromptSubmit` or
    `PreToolUse` actions.
  - `additionalContext`: optional text returned separately for live callers that
    explicitly consume it.
"""
from __future__ import annotations

import json
import shlex
import subprocess
from pathlib import Path
from typing import Any

from .display_sanitize import strip_terminal_controls
from .redact import redact_secrets
from .shell_env import sanitize_subprocess_env

HOOK_EVENTS: tuple[str, ...] = (
    "SessionStart",
    "UserPromptSubmit",
    "PreToolUse",
    "PostToolUse",
    "Stop",
    "PostCompact",
)
HOOK_NOTICE_ROLE = "hook_notice"
MAX_HOOKS_PER_EVENT = 8
MAX_TIMEOUT_SEC = 15
DEFAULT_TIMEOUT_SEC = 5


def get_hooks(store) -> dict[str, list[dict]]:
    raw = store.get_setting("hooks", {}) or {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, list[dict]] = {}
    for ev in HOOK_EVENTS:
        entries = raw.get(ev)
        if isinstance(entries, list):
            clean = []
            for item in entries[:MAX_HOOKS_PER_EVENT]:
                if isinstance(item, dict) and str(item.get("command") or "").strip():
                    clean.append({
                        "name": strip_terminal_controls(str(item.get("name") or "").strip())[:60],
                        "command": str(item["command"]).strip(),
                        "timeout": max(1, min(MAX_TIMEOUT_SEC, int(item.get("timeout") or DEFAULT_TIMEOUT_SEC))),
                        "enabled": bool(item.get("enabled", True)),
                        "matcher": str(item.get("matcher") or "").strip()[:80],
                    })
            if clean:
                out[ev] = clean
    return out


def save_hooks(store, hooks_map: dict) -> dict:
    if not isinstance(hooks_map, dict):
        return {"ok": False, "error": "hooks 配置必须是 JSON 对象"}
    normalized: dict[str, list[dict]] = {}
    for ev, entries in hooks_map.items():
        if ev not in HOOK_EVENTS:
            return {"ok": False, "error": f"不支持的 Hook 事件：{ev}（支持 {', '.join(HOOK_EVENTS)}）"}
        if not isinstance(entries, list):
            continue
        items = []
        for item in entries[:MAX_HOOKS_PER_EVENT]:
            if not isinstance(item, dict):
                continue
            cmd = str(item.get("command") or "").strip()
            if not cmd:
                continue
            items.append({
                "name": strip_terminal_controls(str(item.get("name") or "").strip())[:60],
                "command": cmd,
                "timeout": max(1, min(MAX_TIMEOUT_SEC, int(item.get("timeout") or DEFAULT_TIMEOUT_SEC))),
                "enabled": bool(item.get("enabled", True)),
                "matcher": str(item.get("matcher") or "").strip()[:80],
            })
        if items:
            normalized[ev] = items
    store.set_setting("hooks", normalized)
    return {"ok": True, "hooks": normalized}


def record_hook_notice(store, event: str, system_message: str,
                       conversation_id: int = 1, hook_name: str = "") -> int | None:
    """Persist an isolated display-only notice (`role='hook_notice'`)."""
    clean_msg = strip_terminal_controls(system_message).strip()
    if not clean_msg:
        return None
    title_ev = strip_terminal_controls(event).strip() or "Hook"
    title = f"Hook · {title_ev}" + (f" ({strip_terminal_controls(hook_name).strip()})" if hook_name else "")
    return store.add_message(
        HOOK_NOTICE_ROLE,
        clean_msg,
        meta={"category": "hook_notice", "hook_event": title_ev, "title": title},
        conversation_id=int(conversation_id or 1),
    )


def run_hooks(
    store,
    event: str,
    payload: dict[str, Any] | None = None,
    *,
    conversation_id: int = 1,
    workspace: str | Path | None = None,
    matcher_target: str = "",
    persist_notices: bool = True,
) -> dict[str, Any]:
    """Run all enabled synchronous command hooks for `event`.

    Returns `{notices, blocked, block_reason, additional_contexts, errors}`.
    Fail-open on crashed/timed-out hooks so broken plugins cannot brick chat.
    """
    entries = get_hooks(store).get(event) or []
    result: dict[str, Any] = {
        "notices": [],
        "notice_ids": [],
        "blocked": False,
        "block_reason": "",
        "additional_contexts": [],
        "errors": [],
    }
    if not entries:
        return result

    env, _ = sanitize_subprocess_env(mode="scrub")
    stdin_data = json.dumps({"event": event, "conversation_id": int(conversation_id or 1), **(payload or {})},
                            ensure_ascii=False)
    cwd = str(workspace) if workspace else None

    for item in entries:
        if not item.get("enabled", True):
            continue
        mat = item.get("matcher") or ""
        if mat and matcher_target and mat != "*" and mat not in matcher_target:
            continue
        try:
            argv = shlex.split(item["command"])
        except ValueError as exc:
            result["errors"].append(f"{item.get('name') or event}: 命令解析失败 ({exc})")
            continue
        if not argv:
            continue
        try:
            proc = subprocess.run(
                argv,
                shell=False,
                input=stdin_data,
                capture_output=True,
                text=True,
                timeout=int(item.get("timeout") or DEFAULT_TIMEOUT_SEC),
                cwd=cwd,
                env=env,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            result["errors"].append(redact_secrets(f"{item.get('name') or event}: {exc}")[:200])
            continue
        if proc.returncode != 0:
            err = redact_secrets(strip_terminal_controls((proc.stderr or proc.stdout or "").strip()))[:200]
            result["errors"].append(f"{item.get('name') or event}: exit {proc.returncode} {err}".strip())
            continue
        raw_out = (proc.stdout or "").strip()
        if not raw_out:
            continue
        try:
            parsed = json.loads(raw_out)
        except json.JSONDecodeError:
            continue
        if not isinstance(parsed, dict):
            continue
        sys_msg = parsed.get("systemMessage")
        if isinstance(sys_msg, str) and sys_msg.strip():
            clean_msg = strip_terminal_controls(sys_msg).strip()
            result["notices"].append(clean_msg)
            if persist_notices:
                nid = record_hook_notice(store, event, clean_msg, conversation_id=conversation_id,
                                         hook_name=item.get("name", ""))
                if nid is not None:
                    result["notice_ids"].append(nid)
        add_ctx = parsed.get("additionalContext")
        if isinstance(add_ctx, str) and add_ctx.strip():
            result["additional_contexts"].append(add_ctx.strip()[:2000])
        if str(parsed.get("decision") or "").lower() == "block":
            result["blocked"] = True
            result["block_reason"] = strip_terminal_controls(str(parsed.get("reason") or "被 Hook 阻止")).strip()
            break
    return result


def export_conversation_markdown(store, conversation_id: int = 1, bot_name: str = "林泽") -> str:
    """Export conversation to clean Markdown, excluding `hook_notice` and internal events."""
    cid = int(conversation_id or 1)
    rows = store.messages_after(0, conversation_id=cid)
    lines = [f"# 会话导出 #{cid}", ""]
    for r in rows:
        role = r.get("role")
        if role in (HOOK_NOTICE_ROLE, "event"):
            continue
        speaker = "哥" if role == "user" else bot_name
        ts = str(r.get("created_at") or "")[:16].replace("T", " ")
        lines.append(f"### {speaker} · {ts}")
        lines.append(str(r.get("content") or ""))
        lines.append("")
    return "\n".join(lines).strip() + "\n"
