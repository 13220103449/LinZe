"""Multi-bot Group Chat: bots discuss together and can autonomously [INVITE] or [LEAVE] mid-discussion."""
from __future__ import annotations

import json
import re
from datetime import datetime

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
    sender_type TEXT NOT NULL,   -- user | bot | system
    sender_name TEXT NOT NULL,
    sender_color TEXT DEFAULT '',
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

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


def list_groups(store) -> list[dict]:
    init_schema(store)
    bots_by_id = {b["id"]: b for b in store.list_bots()}
    rows = store._all("SELECT * FROM bot_groups ORDER BY updated_at DESC, id DESC")
    for r in rows:
        ids = [i for i in _parse_ids(r.get("member_ids")) if i in bots_by_id]
        r["member_ids"] = ids
        r["members"] = [
            {"id": bots_by_id[i]["id"], "name": bots_by_id[i]["name"], "color": bots_by_id[i].get("color") or "#64748b"}
            for i in ids
        ]
    return rows


def get_group(store, gid: int) -> dict | None:
    for g in list_groups(store):
        if g["id"] == int(gid):
            return g
    return None


def create_group(store, name: str, member_ids: list[int], topic: str = "") -> dict:
    init_schema(store)
    name = (name or "").strip()
    if not name:
        return {"ok": False, "error": "群聊名称不能为空"}
    valid_ids = {b["id"] for b in store.list_bots()}
    ids = []
    for x in (member_ids or []):
        if int(x) in valid_ids and int(x) not in ids:
            ids.append(int(x))
    if not ids:
        return {"ok": False, "error": "至少选择 1 个机器人入群"}
    now = _now()
    cur = store._exec(
        "INSERT INTO bot_groups(name, topic, member_ids, created_at, updated_at) VALUES (?,?,?,?,?)",
        (name, (topic or "").strip(), json.dumps(ids), now, now),
    )
    gid = cur.lastrowid
    names = "、".join(b["name"] for b in store.list_bots() if b["id"] in ids)
    add_group_message(store, gid, "system", "系统", f"已创建群聊「{name}」，初始成员：{names}")
    return {"ok": True, "id": gid, "group": get_group(store, gid), "groups": list_groups(store)}


def update_group_members(store, gid: int, member_ids: list[int]) -> dict:
    init_schema(store)
    valid_ids = {b["id"] for b in store.list_bots()}
    ids = []
    for x in (member_ids or []):
        if int(x) in valid_ids and int(x) not in ids:
            ids.append(int(x))
    if not ids:
        return {"ok": False, "error": "群聊至少保留 1 个机器人"}
    store._exec(
        "UPDATE bot_groups SET member_ids=?, updated_at=? WHERE id=?",
        (json.dumps(ids), _now(), int(gid)),
    )
    return {"ok": True, "group": get_group(store, gid), "groups": list_groups(store)}


def delete_group(store, gid: int) -> dict:
    init_schema(store)
    store._exec("DELETE FROM bot_group_messages WHERE group_id=?", (int(gid),))
    store._exec("DELETE FROM bot_groups WHERE id=?", (int(gid),))
    return {"ok": True, "groups": list_groups(store)}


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

    all_bots = {b["id"]: b for b in store.list_bots()}
    bots_by_name = {b["name"].strip().lower(): b for b in all_bots.values()}
    member_ids = list(g["member_ids"])
    queue = list(member_ids)
    spoken: set[int] = set()
    extra_invites = 0

    while queue:
        bid = queue.pop(0)
        if bid in spoken or bid not in all_bots:
            continue
        spoken.add(bid)
        bot = all_bots[bid]
        cur_names = "、".join(all_bots[i]["name"] for i in member_ids if i in all_bots)
        other_bots = [b for i, b in all_bots.items() if i not in member_ids]
        other_desc = "\n".join(f"- {b['name']}：{b.get('duty','')}" for b in other_bots) or "（无其他同事）"
        history = get_group_messages(store, gid, limit=24)
        hist_text = "\n".join(
            f"[{m['sender_name']}] {m['content']}" for m in history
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
            "2. 如果发现讨论需要某位不在群里的同事参与，在回复末尾单独写一行：`[INVITE: 同事名称 | 原因]`，系统会自动把他拉进来接话。\n"
            "3. 如果发现自己职责不对口、被拉错群了，在回复末尾单独写一行：`[LEAVE: 原因]`，系统会自动让你退群。"
        )
        msgs = [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": f"以下是群聊记录：\n{hist_text}\n\n请以「{bot['name']}」的身份发言。"},
        ]
        try:
            active_llm = agent._llm_for_bot(bot)
            raw_reply, _ = agent._run(
                msgs, user_text, allow_tools=False, max_steps=1,
                llm_override=active_llm, caller=f"group:{bot['name']}",
            )
        except Exception as e:
            raw_reply = f"（{bot['name']} 发言时遇到错误：{e}）"

        clean, invites, leaves = parse_group_actions(raw_reply)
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

        # Handle autonomous [LEAVE: reason] (keep at least 1 bot in group)
        if leaves and len(member_ids) > 1 and bid in member_ids:
            member_ids.remove(bid)
            update_group_members(store, gid, member_ids)
            reason_txt = f"（{leaves[0]}）" if leaves[0] else ""
            add_group_message(store, gid, "system", "系统", f"{bot['name']} 已自动退群{reason_txt}")

    return {
        "ok": True,
        "group": get_group(store, gid),
        "groups": list_groups(store),
        "messages": get_group_messages(store, gid),
    }
