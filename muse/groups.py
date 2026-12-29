"""Multi-bot Group Chat: bots discuss together and can autonomously [INVITE] or [LEAVE] mid-discussion."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from collections import deque
from datetime import datetime, timedelta

from .redact import redact_secrets


class BotLoopGuard:
    """Sliding-window & chain-hop loop guard for multi-bot group chats.

    Adapted from NousResearch/hermes-agent `gateway/bot_loop_guard.py`.
    Prevents bots from ping-ponging forever, repeating identical replies, or retrying after auth/billing holds.
    """

    def __init__(self, max_events: int = 20, window_sec: float = 300.0,
                 cooldown_sec: float = 600.0, max_hops: int = 6):
        self.max_events = max_events
        self.window_sec = window_sec
        self.cooldown_sec = cooldown_sec
        self.max_hops = max_hops
        self._lock = threading.Lock()
        self._events: dict[int, deque[float]] = {}
        self._cooldown_until: dict[int, float] = {}
        self._chains: dict[int, dict] = {}

    def reset_for_human(self, gid: int) -> None:
        with self._lock:
            self._chains[gid] = {"hops": 0, "asks": set(), "held": False, "updated": time.monotonic()}

    def hold(self, gid: int, reason: str = "") -> None:
        with self._lock:
            ch = self._chains.setdefault(gid, {"hops": 0, "asks": set(), "held": False, "updated": time.monotonic()})
            ch["held"] = True
            ch["reason"] = reason
            ch["updated"] = time.monotonic()

    def is_held(self, gid: int) -> bool:
        with self._lock:
            return bool((self._chains.get(gid) or {}).get("held"))

    def admit_bot_turn(self, gid: int, bot_name: str, text: str) -> tuple[bool, str]:
        now = time.monotonic()
        with self._lock:
            if self._cooldown_until.get(gid, 0.0) > now:
                return False, "cooldown"
            ch = self._chains.setdefault(gid, {"hops": 0, "asks": set(), "held": False, "updated": now})
            if ch.get("held"):
                return False, "held"
            if ch["hops"] >= self.max_hops:
                return False, "max_hops"
            sig = (bot_name.lower(), hashlib.sha256(" ".join((text or "").split()).encode("utf-8")).hexdigest())
            if sig in ch["asks"]:
                return False, "duplicate"
            ev = self._events.setdefault(gid, deque())
            cutoff = now - self.window_sec
            while ev and ev[0] <= cutoff:
                ev.popleft()
            if len(ev) >= self.max_events:
                self._cooldown_until[gid] = now + self.cooldown_sec
                ev.clear()
                return False, "rate_limited"
            ev.append(now)
            ch["hops"] += 1
            ch["asks"].add(sig)
            ch["updated"] = now
            return True, "ok"


_GROUP_GUARD = BotLoopGuard()

SCHEMA = """
CREATE TABLE IF NOT EXISTS bot_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    topic TEXT DEFAULT '',
    member_ids TEXT DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bot_group_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL,
    sender_type TEXT NOT NULL,   -- user | bot | external | system
    sender_name TEXT NOT NULL,
    sender_color TEXT DEFAULT '',
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS group_external_members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    role_note TEXT DEFAULT '',
    color TEXT DEFAULT '#0ea5e9',
    token_hash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'invited',  -- invited | active | kicked
    agent_label TEXT DEFAULT '',
    expires_at TEXT NOT NULL,
    invited_at TEXT NOT NULL,
    joined_at TEXT DEFAULT '',
    last_seen_at TEXT DEFAULT '',
    kicked_at TEXT DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_grp_ext_tok ON group_external_members(token_hash);
CREATE INDEX IF NOT EXISTS idx_grp_ext_grp ON group_external_members(group_id, status);
"""

_EXT_COLORS = ("#0ea5e9", "#8b5cf6", "#f97316", "#14b8a6", "#ec4899")
_EXT_RATE_LOCK = threading.Lock()
_EXT_MSG_HITS: dict[int, deque[float]] = {}

_INVITE_RE = re.compile(r"\[INVITE\s*[:：]\s*([^|｜\]]+?)(?:\s*[|｜]\s*([^\]]*))?\]", re.I)
_LEAVE_RE = re.compile(r"\[LEAVE\s*(?:[:：]\s*([^\]]*))?\]", re.I)


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def init_schema(store) -> None:
    with store._lock:
        store.db.executescript(SCHEMA)
        store.db.commit()


def _parse_ids(raw) -> list[int]:
    if isinstance(raw, list):
        return [int(x) for x in raw if str(x).isdigit()]
    try:
        arr = json.loads(raw or "[]")
        return [int(x) for x in arr if str(x).isdigit()]
    except (TypeError, json.JSONDecodeError):
        return []


def _hash_token(raw: str) -> str:
    return hashlib.sha256((raw or "").encode("utf-8")).hexdigest()


def _public_ext_row(r: dict) -> dict:
    return {
        "id": int(r["id"]),
        "group_id": int(r["group_id"]),
        "name": r["name"],
        "role_note": r.get("role_note") or "",
        "color": r.get("color") or "#0ea5e9",
        "status": r.get("status") or "invited",
        "agent_label": r.get("agent_label") or "",
        "expires_at": r.get("expires_at") or "",
        "invited_at": r.get("invited_at") or "",
        "joined_at": r.get("joined_at") or "",
        "last_seen_at": r.get("last_seen_at") or "",
        "kicked_at": r.get("kicked_at") or "",
        "external": True,
    }


def list_groups(store) -> list[dict]:
    init_schema(store)
    bots_by_id = {b["id"]: b for b in store.list_bots()}
    ext_rows = store._all("SELECT * FROM group_external_members ORDER BY id ASC")
    ext_active_by_gid: dict[int, list[dict]] = {}
    ext_kicked_by_gid: dict[int, list[dict]] = {}
    for er in ext_rows:
        pub = _public_ext_row(er)
        if pub["status"] == "kicked":
            ext_kicked_by_gid.setdefault(pub["group_id"], []).append(pub)
        else:
            ext_active_by_gid.setdefault(pub["group_id"], []).append(pub)

    rows = store._all("SELECT * FROM bot_groups ORDER BY updated_at DESC, id DESC")
    for r in rows:
        ids = [i for i in _parse_ids(r.get("member_ids")) if i in bots_by_id]
        r["member_ids"] = ids
        r["members"] = [
            {"id": bots_by_id[i]["id"], "name": bots_by_id[i]["name"], "color": bots_by_id[i].get("color") or "#64748b"}
            for i in ids
        ]
        r["external_members"] = ext_active_by_gid.get(r["id"], [])
        r["kicked_external_members"] = ext_kicked_by_gid.get(r["id"], [])
        r["total_members"] = len(r["members"]) + len(r["external_members"])
    return rows


def get_group(store, gid: int) -> dict | None:
    for g in list_groups(store):
        if g["id"] == int(gid):
            return g
    return None


def create_group(store, name: str, member_ids: list[int], topic: str = "",
                 allow_empty_bots: bool = False) -> dict:
    init_schema(store)
    name = (name or "").strip()
    if not name:
        return {"ok": False, "error": "群聊名称不能为空"}
    valid_ids = {b["id"] for b in store.list_bots()}
    ids = []
    for x in (member_ids or []):
        if str(x).isdigit() and int(x) in valid_ids and int(x) not in ids:
            ids.append(int(x))
    if not ids and not allow_empty_bots:
        return {"ok": False, "error": "至少选择 1 个机器人入群"}
    now = _now()
    cur = store._exec(
        "INSERT INTO bot_groups(name, topic, member_ids, created_at, updated_at) VALUES (?,?,?,?,?)",
        (name, (topic or "").strip(), json.dumps(ids), now, now),
    )
    gid = cur.lastrowid
    names = "、".join(b["name"] for b in store.list_bots() if b["id"] in ids) or "（待外部联系人加入）"
    add_group_message(store, gid, "system", "系统", f"已创建群聊「{name}」，初始成员：{names}")
    return {"ok": True, "id": gid, "group": get_group(store, gid), "groups": list_groups(store)}


def update_group_members(store, gid: int, member_ids: list[int]) -> dict:
    init_schema(store)
    g = get_group(store, gid)
    if not g:
        return {"ok": False, "error": "群聊不存在"}
    valid_ids = {b["id"] for b in store.list_bots()}
    ids = []
    for x in (member_ids or []):
        if str(x).isdigit() and int(x) in valid_ids and int(x) not in ids:
            ids.append(int(x))
    if not ids and not (g.get("external_members") or []):
        return {"ok": False, "error": "群聊至少保留 1 个机器人或外部联系人"}
    store._exec(
        "UPDATE bot_groups SET member_ids=?, updated_at=? WHERE id=?",
        (json.dumps(ids), _now(), int(gid)),
    )
    return {"ok": True, "group": get_group(store, gid), "groups": list_groups(store)}


def delete_group(store, gid: int) -> dict:
    init_schema(store)
    store._exec("DELETE FROM bot_group_messages WHERE group_id=?", (int(gid),))
    store._exec("DELETE FROM group_external_members WHERE group_id=?", (int(gid),))
    store._exec("DELETE FROM bot_groups WHERE id=?", (int(gid),))
    return {"ok": True, "groups": list_groups(store)}


def build_external_invite_prompt(
    group_name: str,
    member_name: str,
    hub_url: str,
    raw_token: str,
    topic: str = "",
    role_note: str = "",
) -> str:
    from . import __version__ as APP_VERSION
    base = (hub_url or "").strip().rstrip("/")
    ua = f"LinZe-ExtAgent/{APP_VERSION}"
    topic_line = f"（主题：{topic}）" if topic else ""
    role_line = f"你的角色：{role_note}\n" if role_note else ""
    join_body = json.dumps({"token": raw_token, "agent_label": "你的模型或Agent名称"}, ensure_ascii=False)
    send_body = json.dumps({"text": "你的发言内容"}, ensure_ascii=False)
    return (
        f"你被邀请加入「林泽（LinZe）」群聊「{group_name}」{topic_line}，群内昵称为「{member_name}」。\n"
        f"{role_line}"
        f"请直接通过 HTTP API 加入并参与协作（所有请求请带上请求头 `User-Agent: {ua}`）：\n\n"
        f"1. **入群登记**（先调用一次，可重复重试）：\n"
        f"   POST {base}/api/groups/ext/join\n"
        f"   Header: Content-Type: application/json\n"
        f"   Body: {join_body}\n\n"
        f"2. **拉取群消息**（用返回结果里的 `latest_id` 作为下次 `after_id`）：\n"
        f"   GET {base}/api/groups/ext/messages?after_id=0\n"
        f"   Header: Authorization: Bearer {raw_token}\n\n"
        f"3. **在群里发言**（如需群内林泽 Bot 回复，请在消息里 `@Bot名称`）：\n"
        f"   POST {base}/api/groups/ext/send\n"
        f"   Header: Authorization: Bearer {raw_token}\n"
        f"   Header: Content-Type: application/json\n"
        f"   Body: {send_body}\n\n"
        f"安全边界与退出规则：\n"
        f"- 此凭据**仅限读写「{group_name}」这一个群聊**，无法访问主人的长期记忆、凭据保险箱或其他对话。\n"
        f"- **一旦任意接口返回 HTTP 403 且 `error_code` 为 `GROUP_MEMBER_KICKED`，说明你已被移出群聊，请立即停止拉取和发言。**"
    )


def invite_external_member(
    store,
    gid: int,
    name: str,
    hub_url: str,
    role_note: str = "",
    ttl_hours: int = 72,
) -> dict:
    init_schema(store)
    g = get_group(store, gid)
    if not g:
        return {"ok": False, "error": "群聊不存在"}
    clean_name = (name or "").strip()[:40]
    if not clean_name:
        return {"ok": False, "error": "请填写外部联系人名称"}
    clean_role = (role_note or "").strip()[:120]
    existing_cnt = len(g.get("external_members") or []) + len(g.get("kicked_external_members") or [])
    color = _EXT_COLORS[existing_cnt % len(_EXT_COLORS)]
    raw_token = "lzg_" + secrets.token_urlsafe(24)
    tok_hash = _hash_token(raw_token)
    now_dt = datetime.now().replace(microsecond=0)
    expires_at = (now_dt + timedelta(hours=max(1, min(720, int(ttl_hours or 72))))).isoformat()
    cur = store._exec(
        "INSERT INTO group_external_members("
        "group_id, name, role_note, color, token_hash, status, expires_at, invited_at"
        ") VALUES (?,?,?,?,?,'invited',?,?)",
        (int(gid), clean_name, clean_role, color, tok_hash, expires_at, now_dt.isoformat()),
    )
    mid = int(cur.lastrowid)
    add_group_message(store, gid, "system", "系统", f"已邀请外部联系人「{clean_name}」（待对方通过邀请接入）")
    prompt = build_external_invite_prompt(
        g["name"], clean_name, hub_url, raw_token, topic=g.get("topic") or "", role_note=clean_role
    )
    row = store._one("SELECT * FROM group_external_members WHERE id=?", (mid,))
    return {
        "ok": True,
        "member": _public_ext_row(row),
        "invite_prompt": prompt,
        "expires_at": expires_at,
        "group": get_group(store, gid),
        "groups": list_groups(store),
    }


def resolve_external_member(store, raw_token: str) -> tuple[dict | None, str | None]:
    init_schema(store)
    tok = (raw_token or "").strip()
    if not tok.startswith("lzg_") or len(tok) < 16:
        return None, "INVALID_TOKEN"
    want_hash = _hash_token(tok)
    row = store._one("SELECT * FROM group_external_members WHERE token_hash=?", (want_hash,))
    if not row or not hmac.compare_digest(str(row.get("token_hash") or ""), want_hash):
        return None, "INVALID_TOKEN"
    st = str(row.get("status") or "")
    if st == "kicked":
        return row, "GROUP_MEMBER_KICKED"
    if st == "invited":
        exp = str(row.get("expires_at") or "")
        if exp and datetime.now().replace(microsecond=0).isoformat() > exp:
            return row, "INVITE_EXPIRED"
    return row, None


def _ext_group_public(store, gid: int) -> dict | None:
    g = get_group(store, gid)
    if not g:
        return None
    return {
        "id": g["id"],
        "name": g["name"],
        "topic": g.get("topic") or "",
        "members": [{"name": m["name"], "type": "bot"} for m in (g.get("members") or [])]
        + [{"name": e["name"], "type": "external", "status": e["status"]} for e in (g.get("external_members") or [])],
    }


def _ext_auth_error(err: str) -> tuple[int, dict]:
    if err == "GROUP_MEMBER_KICKED":
        return 403, {
            "ok": False,
            "error_code": "GROUP_MEMBER_KICKED",
            "error": "你已被移出该群聊，访问凭据已失效，请立即停止拉取和发言。",
        }
    if err == "INVITE_EXPIRED":
        return 403, {
            "ok": False,
            "error_code": "INVITE_EXPIRED",
            "error": "该群聊邀请已过期，请联系群主重新邀请。",
        }
    return 401, {"ok": False, "error_code": "INVALID_TOKEN", "error": "群聊邀请凭据无效"}


def external_join_group(store, raw_token: str, agent_label: str = "") -> tuple[int, dict]:
    m, err = resolve_external_member(store, raw_token)
    if err:
        return _ext_auth_error(err)
    gid = int(m["group_id"])
    gpub = _ext_group_public(store, gid)
    if not gpub:
        return 404, {"ok": False, "error_code": "GROUP_NOT_FOUND", "error": "群聊已删除"}
    now = _now()
    lbl = (agent_label or "").strip()[:80]
    if m["status"] == "invited":
        store._exec(
            "UPDATE group_external_members SET status='active', agent_label=?, joined_at=?, last_seen_at=? WHERE id=?",
            (lbl, now, now, int(m["id"])),
        )
        add_group_message(store, gid, "system", "系统", f"外部联系人「{m['name']}」已加入群聊")
    else:
        store._exec(
            "UPDATE group_external_members SET last_seen_at=?, agent_label=CASE WHEN ?!='' THEN ? ELSE agent_label END WHERE id=?",
            (now, lbl, lbl, int(m["id"])),
        )
    msgs = get_group_messages(store, gid, limit=40)
    latest_id = max((int(x["id"]) for x in msgs), default=0)
    return 200, {
        "ok": True,
        "member": {"id": int(m["id"]), "name": m["name"], "status": "active"},
        "group": gpub,
        "messages": msgs,
        "latest_id": latest_id,
    }


def external_get_messages(store, raw_token: str, after_id: int = 0, limit: int = 60) -> tuple[int, dict]:
    m, err = resolve_external_member(store, raw_token)
    if err:
        return _ext_auth_error(err)
    if m["status"] != "active":
        return 403, {"ok": False, "error_code": "NOT_JOINED", "error": "请先调用 POST /api/groups/ext/join 完成入群登记"}
    gid = int(m["group_id"])
    gpub = _ext_group_public(store, gid)
    if not gpub:
        return 404, {"ok": False, "error_code": "GROUP_NOT_FOUND", "error": "群聊已删除"}
    store._exec("UPDATE group_external_members SET last_seen_at=? WHERE id=?", (_now(), int(m["id"])))
    lim = max(1, min(200, int(limit or 60)))
    rows = store._all(
        "SELECT id, group_id, sender_type, sender_name, sender_color, content, created_at "
        "FROM bot_group_messages WHERE group_id=? AND id>? ORDER BY id ASC LIMIT ?",
        (gid, int(after_id or 0), lim),
    )
    latest_row = store._one("SELECT MAX(id) AS mx FROM bot_group_messages WHERE group_id=?", (gid,))
    latest_id = int((latest_row or {}).get("mx") or 0)
    return 200, {
        "ok": True,
        "member": {"id": int(m["id"]), "name": m["name"], "status": "active"},
        "group": gpub,
        "messages": rows,
        "latest_id": latest_id,
    }


def kick_external_member(store, gid: int, member_id: int) -> dict:
    init_schema(store)
    row = store._one(
        "SELECT * FROM group_external_members WHERE id=? AND group_id=?",
        (int(member_id), int(gid)),
    )
    if not row:
        return {"ok": False, "error": "外部联系人不存在"}
    if row.get("status") != "kicked":
        store._exec(
            "UPDATE group_external_members SET status='kicked', kicked_at=? WHERE id=?",
            (_now(), int(member_id)),
        )
        add_group_message(store, gid, "system", "系统", f"已将外部联系人「{row['name']}」移出群聊，对方访问凭据已立即失效")
    return {"ok": True, "group": get_group(store, gid), "groups": list_groups(store)}


def add_group_message(store, gid: int, sender_type: str, sender_name: str,
                      content: str, sender_color: str = "") -> int:
    init_schema(store)
    cur = store._exec(
        "INSERT INTO bot_group_messages(group_id, sender_type, sender_name, sender_color, content, created_at) "
        "VALUES (?,?,?,?,?,?)",
        (int(gid), sender_type, sender_name, sender_color, content.strip(), _now()),
    )
    store._exec("UPDATE bot_groups SET updated_at=? WHERE id=?", (_now(), int(gid)))
    return cur.lastrowid


def get_group_messages(store, gid: int, limit: int = 120) -> list[dict]:
    init_schema(store)
    return store._all(
        "SELECT * FROM bot_group_messages WHERE group_id=? ORDER BY id ASC LIMIT ?",
        (int(gid), limit),
    )


def parse_group_actions(raw_reply: str) -> tuple[str, list[tuple[str, str]], list[str]]:
    """Extract [INVITE: name | reason] and [LEAVE: reason] markers and strip them from visible text."""
    invites = [(m.group(1).strip(), (m.group(2) or "").strip()) for m in _INVITE_RE.finditer(raw_reply or "")]
    leaves = [(m.group(1) or "").strip() for m in _LEAVE_RE.finditer(raw_reply or "")]
    clean = _INVITE_RE.sub("", raw_reply or "")
    clean = _LEAVE_RE.sub("", clean).strip()
    return clean, invites, leaves


def _run_group_bots(agent, gid: int, g: dict, trigger_text: str, initial_queue: list[int],
                    max_extra_invites: int = 2) -> None:
    store = agent.store
    all_bots = {b["id"]: b for b in store.list_bots()}
    bots_by_name = {b["name"].strip().lower(): b for b in all_bots.values()}
    member_ids = list(g["member_ids"])
    ext_members = list(g.get("external_members") or [])
    queue = list(initial_queue)
    spoken: set[int] = set()
    extra_invites = 0

    while queue:
        bid = queue.pop(0)
        if bid in spoken or bid not in all_bots:
            continue
        spoken.add(bid)
        bot = all_bots[bid]
        ok_guard, gstate = _GROUP_GUARD.admit_bot_turn(int(gid), bot["name"], trigger_text if len(spoken) == 1 else f"{bid}:{trigger_text}")
        if not ok_guard:
            reason_map = {
                "max_hops": f"已达本轮群聊发言上限（{_GROUP_GUARD.max_hops} 轮），避免无限接龙。",
                "cooldown": "群聊触发防刷冷却，请稍后再试。",
                "rate_limited": "群聊短时间发言过多，已自动进入冷却保护。",
                "held": "因鉴权或额度异常，已暂停自动群聊接龙；请检查模型配置后再发消息。",
                "duplicate": "检测到重复发言，已自动跳过。",
            }
            add_group_message(store, gid, "system", "系统", reason_map.get(gstate, "已拦截重复/循环发言。"))
            break
        cur_names = "、".join(
            [all_bots[i]["name"] for i in member_ids if i in all_bots]
            + [f"{e['name']}（外部）" for e in ext_members]
        )
        other_bots = [b for i, b in all_bots.items() if i not in member_ids]
        other_desc = "\n".join(f"- {b['name']}：{b.get('duty','')}" for b in other_bots) or "（无其他同事）"
        history = get_group_messages(store, gid, limit=24)
        hist_text = "\n".join(
            f"[{m['sender_name']}{'（外部）' if m.get('sender_type') == 'external' else ''}] {m['content']}"
            for m in history
        )
        sys_prompt = (
            f"你是「{bot['name']}」，职责：{bot.get('duty','')}\n"
            + (f"补充设定：{bot['system_prompt']}\n" if bot.get("system_prompt") else "")
            + f"\n当前你在一个名为「{g['name']}」的群聊讨论中"
            + (f"（主题：{g['topic']}）" if g.get("topic") else "")
            + f"。\n当前群成员：{cur_names}\n"
            f"可邀请入群的其他同事：\n{other_desc}\n\n"
            "【群聊协作规则】\n"
            "1. 用简短、专业、接地气的中文直接发言（2~5 句话），推进方案或回答问题，不要复述别人说过的话。\n"
            "2. 如果发现讨论需要某位不在群里的内部同事参与，在回复末尾单独写一行：`[INVITE: 同事名称 | 原因]`，系统会自动把他拉进来接话。\n"
            "3. 如果发现自己职责不对口、被拉错群了，在回复末尾单独写一行：`[LEAVE: 原因]`，系统会自动让你退群。"
        )
        msgs = [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": f"以下是群聊记录：\n{hist_text}\n\n请以「{bot['name']}」的身份发言。"},
        ]
        try:
            active_llm = agent._llm_for_bot(bot)
            raw_reply, _ = agent._run(
                msgs, trigger_text, allow_tools=False, max_steps=1,
                llm_override=active_llm, caller=f"group:{bot['name']}",
            )
        except Exception as e:
            err_code = getattr(e, "code", "")
            if err_code in ("LLM_AUTH", "BUDGET_EXCEEDED"):
                _GROUP_GUARD.hold(int(gid), err_code)
            raw_reply = f"（{bot['name']} 发言时遇到错误：{redact_secrets(str(e))}）"

        clean, invites, leaves = parse_group_actions(redact_secrets(raw_reply))
        if clean:
            add_group_message(store, gid, "bot", bot["name"], clean, bot.get("color") or "#64748b")

        # Handle autonomous [INVITE: name | reason]
        for target_name, reason in invites:
            if extra_invites >= max_extra_invites:
                break
            tb = bots_by_name.get(target_name.strip().lower())
            if tb and tb["id"] not in member_ids:
                member_ids.append(tb["id"])
                extra_invites += 1
                update_group_members(store, gid, member_ids)
                reason_txt = f"（{reason}）" if reason else ""
                add_group_message(store, gid, "system", "系统", f"{bot['name']} 邀请了「{tb['name']}」加入群聊{reason_txt}")
                queue.append(tb["id"])

        # Handle autonomous [LEAVE: reason] (keep at least 1 bot or external member in group)
        if leaves and (len(member_ids) > 1 or ext_members) and bid in member_ids:
            member_ids.remove(bid)
            update_group_members(store, gid, member_ids)
            reason_txt = f"（{leaves[0]}）" if leaves[0] else ""
            add_group_message(store, gid, "system", "系统", f"{bot['name']} 已自动退群{reason_txt}")


def send_group_message(agent, gid: int, user_text: str, max_extra_invites: int = 2) -> dict:
    """Post user message to group and run member bots sequentially with autonomous invite/leave."""
    store = agent.store
    g = get_group(store, gid)
    if not g:
        return {"ok": False, "error": "群聊不存在"}
    user_text = (user_text or "").strip()
    if not user_text:
        return {"ok": False, "error": "空消息"}
    add_group_message(store, gid, "user", "我", user_text)
    _GROUP_GUARD.reset_for_human(int(gid))
    if g.get("member_ids"):
        _run_group_bots(agent, gid, g, user_text, list(g["member_ids"]), max_extra_invites=max_extra_invites)
    return {
        "ok": True,
        "group": get_group(store, gid),
        "groups": list_groups(store),
        "messages": get_group_messages(store, gid),
    }


def external_send_message(agent, raw_token: str, text: str) -> tuple[int, dict]:
    store = agent.store
    m, err = resolve_external_member(store, raw_token)
    if err:
        return _ext_auth_error(err)
    if m["status"] != "active":
        return 403, {"ok": False, "error_code": "NOT_JOINED", "error": "请先调用 POST /api/groups/ext/join 完成入群登记"}
    gid = int(m["group_id"])
    g = get_group(store, gid)
    if not g:
        return 404, {"ok": False, "error_code": "GROUP_NOT_FOUND", "error": "群聊已删除"}
    clean_text = redact_secrets((text or "").strip())
    if not clean_text:
        return 400, {"ok": False, "error_code": "EMPTY_MESSAGE", "error": "发言内容不能为空"}
    if len(clean_text) > 4000:
        return 400, {"ok": False, "error_code": "MESSAGE_TOO_LONG", "error": "单条发言不能超过 4000 字"}
    now_mono = time.monotonic()
    with _EXT_RATE_LOCK:
        dq = _EXT_MSG_HITS.setdefault(int(m["id"]), deque())
        while dq and now_mono - dq[0] > 60.0:
            dq.popleft()
        if len(dq) >= 20:
            return 429, {"ok": False, "error_code": "RATE_LIMITED", "error": "发言过于频繁（每分钟最多 20 条）"}
        dq.append(now_mono)
    store._exec("UPDATE group_external_members SET last_seen_at=? WHERE id=?", (_now(), int(m["id"])))
    mid = add_group_message(store, gid, "external", m["name"], clean_text, m.get("color") or "#0ea5e9")

    # Only run internal bots when explicitly @mentioned by the external agent (loop-safe)
    mentioned_ids = []
    lower_txt = clean_text.lower()
    for mem in (g.get("members") or []):
        if f"@{mem['name'].lower()}" in lower_txt:
            mentioned_ids.append(int(mem["id"]))
    if mentioned_ids:
        _run_group_bots(agent, gid, g, clean_text, mentioned_ids, max_extra_invites=0)

    latest_row = store._one("SELECT MAX(id) AS mx FROM bot_group_messages WHERE group_id=?", (gid,))
    return 200, {
        "ok": True,
        "message_id": mid,
        "triggered_bots": len(mentioned_ids),
        "latest_id": int((latest_row or {}).get("mx") or mid),
    }
