"""Natural recording (preserving raw text forever), LinZe moments/journal, and nightly reflection."""
from __future__ import annotations

from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,              -- diary | idea | book_draft | decision
    title TEXT NOT NULL,
    summary TEXT DEFAULT '',
    raw_text TEXT NOT NULL,          -- never discarded (20-year horizon)
    tags TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS moments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,              -- moment | journal | memory
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


def init_schema(store) -> None:
    with store._lock:
        store.db.executescript(SCHEMA)
        store.db.commit()


def add_note(store, kind: str, title: str, raw_text: str, summary: str = "", tags: str = "") -> int:
    init_schema(store)
    if kind not in ("diary", "idea", "book_draft", "decision"):
        kind = "idea"
    ts = datetime.now().replace(microsecond=0).isoformat()
    cur = store._exec(
        "INSERT INTO notes(kind, title, summary, raw_text, tags, created_at) VALUES (?,?,?,?,?,?)",
        (kind, (title or "").strip() or "未命名记录", (summary or "").strip(),
         (raw_text or "").strip(), (tags or "").strip(), ts))
    return cur.lastrowid


def list_notes(store, kind: str | None = None, limit: int = 60) -> list[dict]:
    init_schema(store)
    if kind:
        return store._all("SELECT * FROM notes WHERE kind=? ORDER BY id DESC LIMIT ?", (kind, int(limit)))
    return store._all("SELECT * FROM notes ORDER BY id DESC LIMIT ?", (int(limit),))


def delete_note(store, note_id: int) -> bool:
    init_schema(store)
    return store._exec("DELETE FROM notes WHERE id=?", (int(note_id),)).rowcount > 0


def add_moment(store, kind: str, title: str, content: str) -> int:
    init_schema(store)
    if kind not in ("moment", "journal", "memory"):
        kind = "journal"
    ts = datetime.now().replace(microsecond=0).isoformat()
    cur = store._exec(
        "INSERT INTO moments(kind, title, content, created_at) VALUES (?,?,?,?)",
        (kind, (title or "").strip() or "随记", (content or "").strip(), ts))
    return cur.lastrowid


def list_moments(store, kind: str | None = None, limit: int = 40) -> list[dict]:
    init_schema(store)
    if kind:
        return store._all("SELECT * FROM moments WHERE kind=? ORDER BY id DESC LIMIT ?", (kind, int(limit)))
    return store._all("SELECT * FROM moments ORDER BY id DESC LIMIT ?", (int(limit),))


def generate_nightly_reflection(store, date_str: str | None = None) -> dict:
    """Deterministic zero-hallucination daily reflection written to 林泽的手记."""
    init_schema(store)
    day = date_str or datetime.now().strftime("%Y-%m-%d")
    msgs = store._all("SELECT role, content FROM messages WHERE substr(created_at,1,10)=? AND role IN ('user','assistant')", (day,))
    user_cnt = sum(1 for m in msgs if m["role"] == "user")
    life = store.life_summary(1)
    tasks = [t for t in store.list_bot_tasks(limit=30) if t["created_at"].startswith(day)]
    notes = [n for n in list_notes(store, limit=30) if n["created_at"].startswith(day)]
    goals = store.list_memories("goal")

    lines = [f"日期：{day}", f"- 今天一共聊了 {user_cnt} 轮。"]
    if tasks:
        done = sum(1 for t in tasks if t["status"] == "done")
        lines.append(f"- 员工 Bot 派单：{len(tasks)} 次（完成 {done} 次）。")
    if life["workout_count"] or life["expense_count"] or life["sleep_avg"] is not None:
        parts = []
        if life["workout_count"]:
            parts.append(f"运动 {life['workout_count']} 次")
        if life["sleep_avg"] is not None:
            parts.append(f"睡眠 {life['sleep_avg']}h")
        if life["expense_count"]:
            parts.append(f"开销 ¥{life['expense_total']:g}")
        lines.append("- 生活记录：" + "、".join(parts) + "。")
    if notes:
        lines.append(f"- 自然记录沉淀：{len(notes)} 条（" + "、".join(n["title"] for n in notes[:4]) + "）。")
    if goals:
        lines.append(f"- 仍在推进的长期目标：{len(goals)} 项。")
    if len(lines) == 2 and user_cnt == 0:
        lines.append("- 今天很安静，没怎么聊天，早点休息。")

    content = "\n".join(lines)
    mid = add_moment(store, "journal", f"{day} 夜间复盘", content)
    return {"id": mid, "title": f"{day} 夜间复盘", "content": content}
