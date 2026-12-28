"""Task-Level Authorization & Scoped Dynamic Grant Rules (LinZe v3.19.0).

Allows a user to authorize a goal ONCE so LinZe, its Bots, sub-agents, MCP tools,
and remote Workers can autonomously execute every reasonable L0/L1 (and explicitly
task-authorized L2) intermediate step without spamming approval popups.

Security invariants:
- Child tasks inherit a STRICT SUBSET of parent grant (never widen scope or risk).
- Task grants auto-expire and are closed when a task completes/cancels.
- Scoped rules match by `(tool, action, resource_scope, risk)` instead of brittle
  full-command SHA hashes, and NEVER escalate read-only grants into write/delete/L3.
"""
from __future__ import annotations

import json
import re
import secrets
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

RISK_ORDER = {"L0": 0, "L1": 1, "L2": 2, "L3": 3}

SCOPED_RULE_TYPES = (
    "once",
    "task",
    "session",
    "workspace_readonly",
    "program_readonly",
    "bot_workspace",
    "mcp_readonly",
    "node_normal",
    "timed",
    "long_term",
)

TASK_AUTH_SCHEMA = """
CREATE TABLE IF NOT EXISTS task_grants (
    task_id TEXT PRIMARY KEY,
    parent_task_id TEXT DEFAULT '',
    user_id TEXT DEFAULT 'owner',
    conversation_id INTEGER DEFAULT 1,
    instruction TEXT NOT NULL,
    targets_json TEXT DEFAULT '[]',
    allowed_devices_json TEXT DEFAULT '["*"]',
    allowed_scopes_json TEXT DEFAULT '["workspace","home_readonly","web"]',
    allowed_tools_json TEXT DEFAULT '["*"]',
    allowed_actions_json TEXT DEFAULT '[]',
    denied_actions_json TEXT DEFAULT '["delete_user_data","wipe_db","modify_auth","payment","disclose_private","escalate_privilege"]',
    max_risk TEXT DEFAULT 'L1',
    reversible INTEGER DEFAULT 1,
    external_grants_json TEXT DEFAULT '[]',
    status TEXT DEFAULT 'active',       -- active | completed | cancelled | expired
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    closed_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS scoped_auth_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_type TEXT NOT NULL,            -- see SCOPED_RULE_TYPES
    tool TEXT DEFAULT '*',
    action TEXT DEFAULT '*',            -- readonly | write | exec | mcp_call | email_send | ...
    resource_scope TEXT DEFAULT '*',    -- e.g. workspace path, program name, mcp server slug, bot name
    max_risk TEXT DEFAULT 'L1',
    task_id TEXT DEFAULT '',
    conversation_id INTEGER,
    label TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    expires_at TEXT DEFAULT '',
    revoked INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_task_grants_status ON task_grants(status, expires_at);
CREATE INDEX IF NOT EXISTS idx_scoped_rules_active ON scoped_auth_rules(revoked, rule_type);
"""

_TLS = threading.local()


def _now_dt() -> datetime:
    return datetime.now().replace(microsecond=0)


def _now() -> str:
    return _now_dt().isoformat()


def init_task_auth_schema(store) -> None:
    with store._lock:
        store.db.executescript(TASK_AUTH_SCHEMA)
        store.db.commit()


def set_active_grant(grant: dict[str, Any] | None) -> None:
    _TLS.active_grant = grant


def get_active_grant() -> dict[str, Any] | None:
    return getattr(_TLS, "active_grant", None)


def clear_active_grant() -> None:
    _TLS.active_grant = None


def infer_task_permissions(instruction: str) -> dict[str, Any]:
    """Derive explicit L2 external grants & allowed actions from the user's own instruction.

    NEVER infers L3 permissions (deleting original user data, wiping DB, changing passwords,
    payment, or expanding self-privilege) from natural language!
    """
    txt = (instruction or "").strip()
    low = txt.lower()
    allowed_actions = ["readonly", "diag", "search", "web_read", "browser_read", "bot_delegate", "node_dispatch"]
    external_grants: list[str] = []
    max_risk = "L1"
    targets: list[str] = []

    if any(k in low for k in ("发送邮件", "发邮件", "send email", "回复邮件")) and any(
        k in low for k in ("确认", "发送给", "发给", "发吧", "直接发", "已经确认", "正文")
    ):
        allowed_actions.append("email_send")
        external_grants.append("email_send")
        max_risk = "L2"

    if any(k in low for k in ("发布", "release", "publish")) and any(k in low for k in ("github", "版本", "站点", "pages")):
        allowed_actions.append("publish_release")
        external_grants.append("publish_release")
        max_risk = "L2"

    if any(k in low for k in ("部署", "deploy")) and any(k in low for k in ("服务", "站点", "项目", "pages")):
        allowed_actions.append("deploy_service")
        external_grants.append("deploy_service")
        max_risk = "L2"

    if any(k in low for k in ("重启", "restart")) and any(k in low for k in ("服务", "应用", "林泽", "linze", "openclaw")):
        allowed_actions.append("restart_service")
        external_grants.append("restart_service")
        max_risk = "L2"

    if any(k in low for k in ("修复", "bug", "测试", "代码", "开发", "重构", "修改项目", "编写")):
        allowed_actions.extend(["code_edit", "run_tests", "create_branch"])
        targets.append("workspace_code")

    if any(k in low for k in ("798", "展览", "活动", "搜索", "查一下", "调查", "报告")):
        allowed_actions.extend(["write_report", "web_search", "fetch_url"])
        targets.append("research_report")

    if any(k in low for k in ("浏览器", "openclaw", "排查", "故障", "日志", "状态")):
        allowed_actions.extend(["cli_help", "inspect_logs", "browser_read", "inspect_workspace"])
        targets.append("diagnostics")

    if any(k in low for k in ("交接", "迁移", "学过来", "卸载openclaw", "聊天记录", "handover", "复制")):
        allowed_actions.extend(["local_task_script", "handover", "read_archive", "copy_to_workspace", "sqlite_readonly"])
        targets.append("agent_handover")

    if any(k in low for k in ("发消息", "通知", "提醒")) and any(k in low for k in ("飞书", "发给")):
        allowed_actions.append("send_message")
        external_grants.append("send_message")
        max_risk = "L2"

    return {
        "targets": list(dict.fromkeys(targets)),
        "allowed_actions": list(dict.fromkeys(allowed_actions)),
        "external_grants": list(dict.fromkeys(external_grants)),
        "max_risk": max_risk,
    }


def _hydrate_grant(row: dict | None) -> dict | None:
    if not row:
        return None
    out = dict(row)
    for col, dst in (
        ("targets_json", "targets"),
        ("allowed_devices_json", "allowed_devices"),
        ("allowed_scopes_json", "allowed_scopes"),
        ("allowed_tools_json", "allowed_tools"),
        ("allowed_actions_json", "allowed_actions"),
        ("denied_actions_json", "denied_actions"),
        ("external_grants_json", "external_grants"),
    ):
        try:
            out[dst] = json.loads(out.pop(col) or "[]")
        except (TypeError, json.JSONDecodeError):
            out[dst] = []
    out["reversible"] = bool(out.get("reversible"))
    return out


def create_task_grant(
    store,
    instruction: str,
    *,
    parent_task_id: str = "",
    user_id: str = "owner",
    conversation_id: int = 1,
    targets: list[str] | None = None,
    allowed_devices: list[str] | None = None,
    allowed_scopes: list[str] | None = None,
    allowed_tools: list[str] | None = None,
    allowed_actions: list[str] | None = None,
    denied_actions: list[str] | None = None,
    max_risk: str = "",
    ttl_minutes: int = 60,
    reversible: bool = True,
    external_grants: list[str] | None = None,
) -> dict[str, Any]:
    init_task_auth_schema(store)
    inferred = infer_task_permissions(instruction)
    tid = "tg_" + secrets.token_hex(6)
    now_dt = _now_dt()
    exp_s = (now_dt + timedelta(minutes=max(1, min(1440, int(ttl_minutes or 60))))).isoformat()
    eff_risk = max_risk if max_risk in RISK_ORDER else inferred["max_risk"]
    if eff_risk == "L3":
        eff_risk = "L2"  # Never auto-issue L3 task grants!

    t_targets = targets if targets is not None else inferred["targets"]
    t_devs = allowed_devices if allowed_devices is not None else ["*"]
    t_scopes = allowed_scopes if allowed_scopes is not None else ["workspace", "home_readonly", "web", "loopback"]
    t_tools = allowed_tools if allowed_tools is not None else ["*"]
    t_actions = allowed_actions if allowed_actions is not None else inferred["allowed_actions"]
    t_denied = denied_actions if denied_actions is not None else [
        "delete_user_data", "wipe_db", "format_disk", "modify_auth",
        "payment", "disclose_private", "escalate_privilege", "modify_approval_policy",
    ]
    t_ext = external_grants if external_grants is not None else inferred["external_grants"]

    store._exec(
        "INSERT INTO task_grants("
        "task_id, parent_task_id, user_id, conversation_id, instruction, targets_json, "
        "allowed_devices_json, allowed_scopes_json, allowed_tools_json, allowed_actions_json, "
        "denied_actions_json, max_risk, reversible, external_grants_json, status, created_at, expires_at"
        ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,'active',?,?)",
        (
            tid, parent_task_id, user_id, int(conversation_id or 1), (instruction or "")[:600],
            json.dumps(t_targets, ensure_ascii=False),
            json.dumps(t_devs, ensure_ascii=False),
            json.dumps(t_scopes, ensure_ascii=False),
            json.dumps(t_tools, ensure_ascii=False),
            json.dumps(t_actions, ensure_ascii=False),
            json.dumps(t_denied, ensure_ascii=False),
            eff_risk, int(bool(reversible)),
            json.dumps(t_ext, ensure_ascii=False),
            now_dt.isoformat(), exp_s,
        ),
    )
    return _hydrate_grant(store._one("SELECT * FROM task_grants WHERE task_id=?", (tid,))) or {}


def derive_child_grant(
    store,
    parent_grant: dict[str, Any] | str,
    *,
    allowed_tools: list[str] | None = None,
    allowed_scopes: list[str] | None = None,
    max_risk: str = "L1",
    ttl_minutes: int = 30,
) -> dict[str, Any]:
    """Narrow a parent grant for a Bot/sub-agent/Worker — NEVER widens privileges."""
    init_task_auth_schema(store)
    parent = (
        _hydrate_grant(store._one("SELECT * FROM task_grants WHERE task_id=?", (parent_grant,)))
        if isinstance(parent_grant, str) else parent_grant
    )
    if not parent:
        return create_task_grant(store, "restricted child task", allowed_tools=allowed_tools or [], max_risk="L0", ttl_minutes=ttl_minutes)

    p_risk = RISK_ORDER.get(str(parent.get("max_risk") or "L1"), 1)
    r_risk = RISK_ORDER.get(max_risk, 1)
    eff_risk = [k for k, v in RISK_ORDER.items() if v == min(p_risk, r_risk, 2)][0]

    p_tools = set(parent.get("allowed_tools") or ["*"])
    if allowed_tools is None:
        eff_tools = sorted(p_tools)
    elif "*" in p_tools:
        eff_tools = list(allowed_tools)
    else:
        eff_tools = [t for t in allowed_tools if t in p_tools]

    p_scopes = set(parent.get("allowed_scopes") or [])
    if allowed_scopes is None:
        eff_scopes = sorted(p_scopes)
    else:
        eff_scopes = [s for s in allowed_scopes if s in p_scopes]

    return create_task_grant(
        store,
        f"[child] {parent.get('instruction', '')[:120]}",
        parent_task_id=str(parent.get("task_id") or ""),
        user_id=str(parent.get("user_id") or "owner"),
        conversation_id=int(parent.get("conversation_id") or 1),
        targets=list(parent.get("targets") or []),
        allowed_devices=list(parent.get("allowed_devices") or ["*"]),
        allowed_scopes=eff_scopes,
        allowed_tools=eff_tools,
        allowed_actions=list(parent.get("allowed_actions") or []),
        denied_actions=list(parent.get("denied_actions") or []),
        max_risk=eff_risk,
        ttl_minutes=ttl_minutes,
        external_grants=list(parent.get("external_grants") or []) if eff_risk == "L2" else [],
    )


def close_task_grant(store, task_id: str, status: str = "completed") -> bool:
    init_task_auth_schema(store)
    st = status if status in ("completed", "cancelled", "expired") else "completed"
    now_s = _now()
    cur = store._exec(
        "UPDATE task_grants SET status=?, closed_at=? WHERE (task_id=? OR parent_task_id=?) AND status='active'",
        (st, now_s, task_id, task_id),
    )
    return cur.rowcount > 0


def list_active_grants(store, limit: int = 20) -> list[dict]:
    init_task_auth_schema(store)
    now_s = _now()
    store._exec("UPDATE task_grants SET status='expired', closed_at=? WHERE status='active' AND expires_at<?", (now_s, now_s))
    rows = store._all("SELECT * FROM task_grants WHERE status='active' ORDER BY created_at DESC LIMIT ?", (int(limit),))
    return [_hydrate_grant(r) for r in rows if r]


def grant_allows(grant: dict[str, Any] | None, *, tool: str, action: str, risk: str, scope: str = "") -> tuple[bool, str]:
    """Check whether an active task grant authorizes `(tool, action, risk, scope)`."""
    if not grant or grant.get("status") != "active":
        return False, "无活跃任务授权"
    exp = str(grant.get("expires_at") or "")
    if exp and exp < _now():
        return False, "任务授权已过期"
    # L3 is NEVER bypassed by task grants!
    if RISK_ORDER.get(risk, 3) >= 3:
        return False, "L3 重大风险必须人工确认"
    denied = set(grant.get("denied_actions") or [])
    if action in denied:
        return False, f"动作 {action} 在任务禁止列表中"
    if RISK_ORDER.get(risk, 3) > RISK_ORDER.get(str(grant.get("max_risk") or "L1"), 1):
        return False, f"风险等级 {risk} 超出当前任务授权上限 {grant.get('max_risk')}"
    allowed_tools = set(grant.get("allowed_tools") or ["*"])
    if "*" not in allowed_tools and tool not in allowed_tools:
        return False, f"工具 {tool} 不在子任务继承范围内"
    allowed_scopes = set(grant.get("allowed_scopes") or [])
    if scope and allowed_scopes and "*" not in allowed_scopes and scope not in allowed_scopes:
        return False, f"资源范围 {scope} 超出授权"
    if risk == "L2":
        ext_g = set(grant.get("external_grants") or [])
        act_g = set(grant.get("allowed_actions") or [])
        if action not in ext_g and action not in act_g:
            return False, f"外部/中等风险动作 {action} 尚未获本次任务明确授权"
    return True, f"已由任务授权 {grant.get('task_id')} 继承放行（{risk}）"


# ------------------------------------------------------------------ Scoped Rules
def grant_scoped_rule(
    store,
    rule_type: str,
    *,
    tool: str = "*",
    action: str = "*",
    resource_scope: str = "*",
    max_risk: str = "L1",
    task_id: str = "",
    conversation_id: int | None = None,
    ttl_minutes: int = 0,
    label: str = "",
) -> dict[str, Any]:
    init_task_auth_schema(store)
    rt = rule_type if rule_type in SCOPED_RULE_TYPES else "long_term"
    mr = max_risk if max_risk in ("L0", "L1", "L2") else "L1"
    # Read-only rule types can NEVER escalate beyond L0!
    if rt in ("workspace_readonly", "program_readonly", "mcp_readonly"):
        mr = "L0"
    now_dt = _now_dt()
    exp_s = (now_dt + timedelta(minutes=int(ttl_minutes))).isoformat() if ttl_minutes and int(ttl_minutes) > 0 else ""
    cur = store._exec(
        "INSERT INTO scoped_auth_rules(rule_type, tool, action, resource_scope, max_risk, task_id, conversation_id, label, created_at, expires_at, revoked) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,0)",
        (
            rt, (tool or "*").strip()[:64], (action or "*").strip()[:64],
            (resource_scope or "*").strip()[:200], mr, task_id,
            int(conversation_id) if conversation_id is not None else None,
            (label or f"{rt}:{tool}:{resource_scope}")[:160],
            now_dt.isoformat(), exp_s,
        ),
    )
    return {"ok": True, "id": cur.lastrowid, "rule_type": rt, "max_risk": mr, "expires_at": exp_s}


def list_scoped_rules(store, include_revoked: bool = False) -> list[dict]:
    init_task_auth_schema(store)
    where = "" if include_revoked else "WHERE revoked=0"
    return store._all(f"SELECT * FROM scoped_auth_rules {where} ORDER BY id DESC LIMIT 200")


def revoke_scoped_rule(store, rule_id: int) -> bool:
    init_task_auth_schema(store)
    return store._exec("UPDATE scoped_auth_rules SET revoked=1 WHERE id=?", (int(rule_id),)).rowcount > 0


def match_scoped_rule(
    store,
    *,
    tool: str,
    action: str,
    resource_scope: str = "",
    risk: str = "L0",
    task_id: str = "",
    conversation_id: int | None = None,
) -> dict | None:
    """Match an active scoped authorization rule without allowing scope/risk escalation."""
    if RISK_ORDER.get(risk, 3) >= 3:
        return None
    init_task_auth_schema(store)
    now_s = _now()
    for r in store._all("SELECT * FROM scoped_auth_rules WHERE revoked=0 ORDER BY id DESC"):
        if r.get("expires_at") and r["expires_at"] < now_s:
            continue
        if RISK_ORDER.get(risk, 3) > RISK_ORDER.get(str(r.get("max_risk") or "L0"), 0):
            continue
        if r.get("task_id") and r["task_id"] != task_id:
            continue
        if r.get("conversation_id") is not None and conversation_id is not None and int(r["conversation_id"]) != int(conversation_id):
            continue
        if r["tool"] != "*" and r["tool"] != tool:
            continue
        if r["action"] != "*" and r["action"] != action:
            continue
        rs = r["resource_scope"] or "*"
        if rs != "*":
            if not resource_scope:
                continue
            if rs.startswith("/"):
                try:
                    Path(resource_scope).resolve().relative_to(Path(rs).resolve())
                except (ValueError, OSError):
                    continue
            elif rs.lower() not in resource_scope.lower() and resource_scope.lower() != rs.lower():
                continue
        return r
    return None
