"""SQLite persistence: messages, long-term memories, settings, pending actions, reminders."""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

CATEGORIES = {
    "goal": "长期目标与重要计划",
    "preference": "聊天习惯与沟通偏好",
    "joke": "专属玩笑与梗",
    "experience": "他告诉你的重要经历",
    "persona": "他对你的称呼/性格/互动方式的要求（最高优先级）",
    "project": "正在推进的项目及进度",
    "fact": "关于他的其他稳定信息",
    "bot_lore": "你自己说过的虚构校园设定（保持一致用）",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role TEXT NOT NULL,              -- user | assistant | event
    content TEXT NOT NULL,
    created_at TEXT NOT NULL,
    proactive INTEGER DEFAULT 0,
    meta TEXT DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL,
    content TEXT NOT NULL,
    importance INTEGER DEFAULT 3,
    status TEXT DEFAULT 'active',    -- active | deleted
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pending_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tool TEXT NOT NULL,
    args TEXT NOT NULL,
    summary TEXT NOT NULL,
    status TEXT DEFAULT 'pending',   -- pending | approved | rejected | failed
    result TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    resolved_at TEXT
);
CREATE TABLE IF NOT EXISTS pending_links (
    pending_id INTEGER NOT NULL,
    target_table TEXT NOT NULL,
    target_id INTEGER NOT NULL,
    UNIQUE(pending_id, target_table, target_id)
);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    due_at TEXT NOT NULL,            -- local ISO 'YYYY-MM-DDTHH:MM'
    text TEXT NOT NULL,
    status TEXT DEFAULT 'scheduled', -- scheduled | fired | cancelled
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    color TEXT DEFAULT '#22c55e',
    duty TEXT NOT NULL,
    keywords TEXT DEFAULT '',
    system_prompt TEXT DEFAULT '',
    allowed_tools TEXT DEFAULT '["get_current_time","web_search","fetch_url","list_files","read_file","write_file"]',
    enabled INTEGER DEFAULT 1,
    unread INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bot_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bot_id INTEGER NOT NULL,
    bot_name TEXT NOT NULL,
    task TEXT NOT NULL,
    context TEXT DEFAULT '',
    status TEXT DEFAULT 'running',   -- running | done | failed
    result TEXT DEFAULT '',
    tools_used TEXT DEFAULT '[]',
    source TEXT DEFAULT 'linze',     -- linze | direct
    created_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE TABLE IF NOT EXISTS sites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    entry TEXT DEFAULT 'index.html',
    public_access INTEGER DEFAULT 0,
    status TEXT DEFAULT 'local',     -- local | published | draft
    published_url TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    published_at TEXT
);
CREATE TABLE IF NOT EXISTS life_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,              -- workout | sleep | expense | weight | mood
    title TEXT NOT NULL,
    value REAL,
    unit TEXT DEFAULT '',
    note TEXT DEFAULT '',
    logged_at TEXT NOT NULL,         -- YYYY-MM-DD
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS next_steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project TEXT DEFAULT '',
    text TEXT NOT NULL,
    est_minutes INTEGER DEFAULT 5,
    status TEXT DEFAULT 'open',      -- open | done
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS llm_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    caller TEXT NOT NULL,            -- linze | bot name | summary | proactive
    provider TEXT DEFAULT '',
    model TEXT DEFAULT '',
    latency_ms INTEGER DEFAULT 0,
    ok INTEGER DEFAULT 1,
    error TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
"""

DEFAULT_BOTS = [
    {
        "name": "星巴克",
        "color": "#22c55e",
        "duty": "负责星巴克门店运营事务：销售、报损、库存、现金报表分析与门店 SOP 查询。",
        "keywords": "星巴克,门店,销售,报损,库存,现金,BOH,周报,营业额",
        "system_prompt": (
            "你是「星巴克」员工 Bot，向主管「林泽」汇报。\n"
            "职责：处理哥的星巴克门店运营事务（销售、报损、库存、现金报表、数据汇总与排班建议）。\n"
            "原则：\n"
            "- 先尝试用 list_files / read_file 检查工作区（特别是 starbucks/ 目录）是否有已导出的报表。\n"
            "- 找不到真实数据文件时，绝不能编造数字！明确说明缺少哪份报表或需要哥导出来/接入 BOH。\n"
            "- 输出结构清晰、重点先行的汇报，方便林泽转告给哥。"
        ),
        "allowed_tools": ["get_current_time", "list_files", "read_file", "write_file", "web_search", "fetch_url"],
    },
]


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def _bigrams(text: str) -> set[str]:
    text = re.sub(r"\s+", "", text.lower())
    if len(text) < 2:
        return {text} if text else set()
    return {text[i:i + 2] for i in range(len(text) - 1)}


class Store:
    def __init__(self, data_dir: str | Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.data_dir / "muse.db"
        self._lock = threading.RLock()
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        try:
            import os as _os
            _os.chmod(self.path, 0o600)
        except OSError:
            pass
        self.db.row_factory = sqlite3.Row
        with self._lock:
            self.db.executescript(SCHEMA)
            self.db.commit()
            # Lightweight migrations for OpenMausBot-inspired bot fields
            cols = {r["name"] for r in self._all("PRAGMA table_info(bots)")}
            for col, ddl in (
                ("provider", "TEXT DEFAULT ''"),
                ("model", "TEXT DEFAULT ''"),
                ("pinned", "INTEGER DEFAULT 0"),
                ("private_local", "INTEGER DEFAULT 0"),
            ):
                if col not in cols:
                    self.db.execute(f"ALTER TABLE bots ADD COLUMN {col} {ddl}")
            mcols = {r["name"] for r in self._all("PRAGMA table_info(messages)")}
            if "conversation_id" not in mcols:
                self.db.execute("ALTER TABLE messages ADD COLUMN conversation_id INTEGER DEFAULT 1")
            if "client_msg_id" not in mcols:
                self.db.execute("ALTER TABLE messages ADD COLUMN client_msg_id TEXT DEFAULT ''")
            ccols = {r["name"] for r in self._all("PRAGMA table_info(conversations)")}
            if "mode" not in ccols:
                self.db.execute("ALTER TABLE conversations ADD COLUMN mode TEXT DEFAULT 'normal'")
            pcols = {r["name"] for r in self._all("PRAGMA table_info(pending_actions)")}
            for col, ddl in (
                ("conversation_id", "INTEGER DEFAULT 1"),
                ("task_id", "TEXT DEFAULT ''"),
                ("job_id", "INTEGER"),
                ("bot_task_id", "INTEGER"),
                ("decision", "TEXT DEFAULT ''"),
                ("exec_status", "TEXT DEFAULT ''"),
                ("exit_code", "INTEGER"),
                ("error_type", "TEXT DEFAULT ''"),
            ):
                if col not in pcols:
                    self.db.execute(f"ALTER TABLE pending_actions ADD COLUMN {col} {ddl}")
            # Performance indexes (prevents full-table scans on long chat/usage histories)
            self.db.executescript("""
                CREATE INDEX IF NOT EXISTS idx_messages_conv_id ON messages(conversation_id, id);
                CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_client_id
                    ON messages(client_msg_id) WHERE client_msg_id != '';
                CREATE INDEX IF NOT EXISTS idx_memories_status_cat ON memories(status, category);
                CREATE INDEX IF NOT EXISTS idx_usage_created_at ON llm_usage(created_at);
                CREATE INDEX IF NOT EXISTS idx_bot_tasks_bot_id ON bot_tasks(bot_id, id);
                CREATE INDEX IF NOT EXISTS idx_reminders_status_due ON reminders(status, due_at);
            """)
            if self._one("SELECT COUNT(*) AS n FROM conversations")["n"] == 0:
                ts = now_iso()
                self.db.execute("INSERT INTO conversations(id, title, created_at, updated_at) VALUES (1,'主聊天',?,?)", (ts, ts))
            self.db.commit()
            if self._one("SELECT COUNT(*) AS n FROM bots")["n"] == 0:
                ts = now_iso()
                for b in DEFAULT_BOTS:
                    self.db.execute(
                        "INSERT INTO bots(name, color, duty, keywords, system_prompt, allowed_tools, enabled, unread, created_at, updated_at) "
                        "VALUES (?,?,?,?,?,?,1,0,?,?)",
                        (b["name"], b["color"], b["duty"], b["keywords"], b["system_prompt"],
                         json.dumps(b["allowed_tools"], ensure_ascii=False), ts, ts))
                self.db.commit()

    # ------------------------------------------------------------------ utils
    def _exec(self, sql: str, params=()) -> sqlite3.Cursor:
        with self._lock:
            cur = self.db.execute(sql, params)
            self.db.commit()
            return cur

    def _all(self, sql: str, params=()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.db.execute(sql, params).fetchall()]

    def close(self) -> None:
        with self._lock:
            try:
                self.db.close()
            except Exception:  # noqa: BLE001
                pass

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _one(self, sql: str, params=()) -> dict | None:
        rows = self._all(sql, params)
        return rows[0] if rows else None

    # --------------------------------------------------------------- messages
    def find_message_by_client_id(self, client_msg_id: str) -> dict | None:
        cid = (client_msg_id or "").strip()
        if not cid:
            return None
        r = self._one("SELECT * FROM messages WHERE client_msg_id=? LIMIT 1", (cid,))
        return self._msg(r) if r else None

    def add_message(self, role: str, content: str, proactive: bool = False, meta: dict | None = None,
                    conversation_id: int = 1, client_msg_id: str = "") -> int:
        from .display_sanitize import sanitize_value_for_display
        ts = now_iso()
        cmid = (client_msg_id or "").strip()[:120]
        if cmid:
            existing = self.find_message_by_client_id(cmid)
            if existing:
                return int(existing["id"])
        safe_meta = sanitize_value_for_display(meta or {})
        cur = self._exec(
            "INSERT INTO messages(role, content, created_at, proactive, meta, conversation_id, client_msg_id) VALUES (?,?,?,?,?,?,?)",
            (role, content, ts, int(proactive), json.dumps(safe_meta, ensure_ascii=False), int(conversation_id), cmid),
        )
        self._exec("UPDATE conversations SET updated_at=? WHERE id=?", (ts, int(conversation_id)))
        return cur.lastrowid

    def _msg(self, row: dict) -> dict:
        row["meta"] = json.loads(row.get("meta") or "{}")
        row["proactive"] = bool(row.get("proactive"))
        row["conversation_id"] = int(row.get("conversation_id") or 1)
        return row

    def recent_messages(self, limit: int = 40, after_id: int = 0, conversation_id: int | None = None) -> list[dict]:
        if conversation_id is not None:
            rows = self._all(
                "SELECT * FROM messages WHERE id > ? AND conversation_id=? ORDER BY id DESC LIMIT ?",
                (after_id, int(conversation_id), limit))
        else:
            rows = self._all(
                "SELECT * FROM messages WHERE id > ? ORDER BY id DESC LIMIT ?", (after_id, limit))
        return [self._msg(r) for r in reversed(rows)]

    def messages_after(self, after_id: int, conversation_id: int | None = None) -> list[dict]:
        if conversation_id is not None:
            return [self._msg(r) for r in self._all(
                "SELECT * FROM messages WHERE id > ? AND conversation_id=? ORDER BY id",
                (after_id, int(conversation_id)))]
        return [self._msg(r) for r in self._all("SELECT * FROM messages WHERE id > ? ORDER BY id", (after_id,))]

    def recent_messages_since(self, since_iso: str, limit: int = 200,
                              conversation_id: int | None = None,
                              *, include_events: bool = False) -> list[dict]:
        # LZ-09: filter internal `event` rows in SQL BEFORE applying LIMIT so 200 events never hide real chat!
        ev_sql = "" if include_events else " AND role != 'event'"
        if conversation_id is not None:
            rows = self._all(
                f"SELECT * FROM messages WHERE created_at >= ? AND conversation_id=?{ev_sql} ORDER BY id DESC LIMIT ?",
                (since_iso, int(conversation_id), int(limit)))
        else:
            rows = self._all(
                f"SELECT * FROM messages WHERE created_at >= ?{ev_sql} ORDER BY id DESC LIMIT ?",
                (since_iso, int(limit)))
        return [self._msg(r) for r in reversed(rows)]

    def count_messages_before_id(self, before_id: int, conversation_id: int | None = None,
                                 *, include_events: bool = False) -> int:
        ev_sql = "" if include_events else " AND role != 'event'"
        if conversation_id is not None:
            r = self._one(
                f"SELECT COUNT(*) AS n FROM messages WHERE id < ? AND conversation_id=?{ev_sql}",
                (int(before_id), int(conversation_id)))
        else:
            r = self._one(
                f"SELECT COUNT(*) AS n FROM messages WHERE id < ?{ev_sql}",
                (int(before_id),))
        return int((r or {}).get("n") or 0)

    def messages_before(self, before_id: int, limit: int = 60, conversation_id: int | None = None,
                        *, include_events: bool = False) -> list[dict]:
        ev_sql = "" if include_events else " AND role != 'event'"
        if conversation_id is not None:
            rows = self._all(
                f"SELECT * FROM messages WHERE id < ? AND conversation_id=?{ev_sql} ORDER BY id DESC LIMIT ?",
                (int(before_id), int(conversation_id), int(limit)))
        else:
            rows = self._all(
                f"SELECT * FROM messages WHERE id < ?{ev_sql} ORDER BY id DESC LIMIT ?",
                (int(before_id), int(limit)))
        return [self._msg(r) for r in reversed(rows)]

    def count_messages_before_iso(self, since_iso: str, conversation_id: int | None = None,
                                  *, include_events: bool = False) -> int:
        ev_sql = "" if include_events else " AND role != 'event'"
        if conversation_id is not None:
            r = self._one(
                f"SELECT COUNT(*) AS n FROM messages WHERE created_at < ? AND conversation_id=?{ev_sql}",
                (since_iso, int(conversation_id)))
        else:
            r = self._one(
                f"SELECT COUNT(*) AS n FROM messages WHERE created_at < ?{ev_sql}",
                (since_iso,))
        return int((r or {}).get("n") or 0)

    def max_message_id(self, conversation_id: int | None = None) -> int:
        if conversation_id is not None:
            r = self._one("SELECT COALESCE(MAX(id), 0) AS m FROM messages WHERE conversation_id=?",
                          (int(conversation_id),))
        else:
            r = self._one("SELECT COALESCE(MAX(id), 0) AS m FROM messages")
        return int((r or {}).get("m") or 0)

    def messages_between(self, after_id: int, upto_id: int, conversation_id: int | None = None) -> list[dict]:
        if conversation_id is not None:
            return [self._msg(r) for r in self._all(
                "SELECT * FROM messages WHERE id > ? AND id <= ? AND COALESCE(conversation_id,1) = ? ORDER BY id",
                (after_id, upto_id, int(conversation_id)))]
        return [self._msg(r) for r in self._all(
            "SELECT * FROM messages WHERE id > ? AND id <= ? ORDER BY id", (after_id, upto_id))]

    def last_message(self, role: str | None = None) -> dict | None:
        if role:
            r = self._one("SELECT * FROM messages WHERE role = ? ORDER BY id DESC LIMIT 1", (role,))
        else:
            r = self._one("SELECT * FROM messages WHERE role != 'event' ORDER BY id DESC LIMIT 1")
        return self._msg(r) if r else None

    def count_messages_after(self, after_id: int, conversation_id: int | None = None) -> int:
        if conversation_id is not None:
            return self._one(
                "SELECT COUNT(*) AS n FROM messages WHERE id > ? AND COALESCE(conversation_id,1) = ? AND role != 'hook_notice'",
                (after_id, int(conversation_id)))["n"]
        return self._one("SELECT COUNT(*) AS n FROM messages WHERE id > ? AND role != 'hook_notice'", (after_id,))["n"]

    def proactive_count_on(self, day: str) -> int:
        return self._one(
            "SELECT COUNT(*) AS n FROM messages WHERE proactive = 1 AND meta LIKE '%\"kind\": \"companion\"%' "
            "AND substr(created_at,1,10) = ?", (day,))["n"]

    # --------------------------------------------------------------- memories
    def add_memory(self, category: str, content: str, importance: int = 3) -> int:
        if category not in CATEGORIES:
            category = "fact"
        importance = max(1, min(5, int(importance or 3)))
        ts = now_iso()
        cur = self._exec(
            "INSERT INTO memories(category, content, importance, created_at, updated_at) VALUES (?,?,?,?,?)",
            (category, content.strip(), importance, ts, ts))
        return cur.lastrowid

    def get_memory(self, mem_id: int) -> dict | None:
        return self._one("SELECT * FROM memories WHERE id = ?", (mem_id,))

    def update_memory(self, mem_id: int, content: str | None = None, category: str | None = None,
                      importance: int | None = None) -> bool:
        mem = self.get_memory(mem_id)
        if not mem or mem["status"] != "active":
            return False
        self._exec(
            "UPDATE memories SET content=?, category=?, importance=?, updated_at=? WHERE id=?",
            (
                (content or mem["content"]).strip(),
                category if category in CATEGORIES else mem["category"],
                max(1, min(5, int(importance))) if importance else mem["importance"],
                now_iso(), mem_id,
            ))
        return True

    def delete_memory(self, mem_id: int) -> bool:
        cur = self._exec("UPDATE memories SET status='deleted', updated_at=? WHERE id=? AND status='active'",
                         (now_iso(), mem_id))
        return cur.rowcount > 0

    def restore_memory(self, mem_id: int) -> bool:
        cur = self._exec("UPDATE memories SET status='active', updated_at=? WHERE id=? AND status='deleted'",
                         (now_iso(), mem_id))
        return cur.rowcount > 0

    def list_memories(self, category: str | None = None, include_deleted: bool = False,
                      *, as_of: str | None = None) -> list[dict]:
        sql = "SELECT * FROM memories WHERE 1=1"
        params: list = []
        if not include_deleted:
            sql += " AND status='active'"
        if category:
            sql += " AND category=?"
            params.append(category)
        sql += " ORDER BY category, importance DESC, updated_at DESC"
        rows = self._all(sql, params)
        # LZ-10: honor temporal validity window (`valid_from <= now < valid_until`) when memory_v2 cols exist
        if not include_deleted and rows and ("valid_from" in rows[0] or "valid_until" in rows[0]):
            now_s = (as_of or now_iso()).strip()
            active_rows = []
            for r in rows:
                vf = str(r.get("valid_from") or "").strip()
                vu = str(r.get("valid_until") or "").strip()
                if vf and vf > now_s:
                    continue
                if vu and vu <= now_s:
                    continue
                active_rows.append(r)
            return active_rows
        return rows

    def search_memories(self, query: str, limit: int = 8) -> list[dict]:
        q = _bigrams(query)
        scored = []
        for m in self.list_memories():
            grams = _bigrams(m["content"])
            overlap = len(q & grams) / (len(q) or 1)
            if query.strip() and query.strip().lower() in m["content"].lower():
                overlap += 1
            if overlap > 0:
                scored.append((overlap, m))
        scored.sort(key=lambda x: (-x[0], -x[1]["importance"]))
        return [m for _, m in scored[:limit]]

    def memories_for_prompt(self, query: str = "", budget: int = 60, char_budget: int = 12000) -> list[dict]:
        """Strict bounded prompt memory selector (LZ-18): persona -> query match -> importance/recency."""
        mems = self.list_memories()
        if not mems:
            return []
        cap = max(1, int(budget or 60))
        ccap = max(200, int(char_budget or 12000))
        picked: dict[int, dict] = {}
        used_chars = 0

        def _try_add(m: dict) -> bool:
            nonlocal used_chars
            mid = m["id"]
            if mid in picked:
                return True
            if len(picked) >= cap:
                return False
            cost = len(str(m.get("content") or "")) + 16
            if picked and (used_chars + cost > ccap):
                return False
            picked[mid] = m
            used_chars += cost
            return True

        # 1) Hard persona / constraint rules first
        for m in sorted([x for x in mems if x["category"] == "persona"],
                        key=lambda x: (-x["importance"], x["updated_at"]), reverse=False):
            if not _try_add(m):
                break
        # 2) Query-relevant facts
        for m in (self.search_memories(query, limit=min(15, cap)) if query else []):
            if not _try_add(m):
                break
        # 3) Remaining highest importance & most recent facts up to cap
        for m in sorted(mems, key=lambda x: (-x["importance"], -(len(str(x.get("updated_at") or ""))), str(x.get("updated_at") or ""))):
            if len(picked) >= cap:
                break
            _try_add(m)
        return sorted(picked.values(), key=lambda x: (x["category"], -x["importance"]))

    # --------------------------------------------------------------- settings
    def get_setting(self, key: str, default=None):
        r = self._one("SELECT value FROM settings WHERE key=?", (key,))
        return json.loads(r["value"]) if r else default

    def set_setting(self, key: str, value) -> None:
        self._exec("INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (key, json.dumps(value, ensure_ascii=False)))

    # ---------------------------------------------------------------- pending
    def add_pending(self, tool: str, args: dict, summary: str, *,
                    conversation_id: int = 1, task_id: str = "",
                    job_id: int | None = None, bot_task_id: int | None = None) -> int:
        args_json = json.dumps(args, ensure_ascii=False)
        cid = int(conversation_id or 1)
        tid = str(task_id or "")
        with self._lock:
            existing = self._one(
                "SELECT id FROM pending_actions "
                "WHERE status='pending' AND COALESCE(conversation_id,1)=? AND COALESCE(task_id,'')=? "
                "AND COALESCE(job_id,-1)=? AND COALESCE(bot_task_id,-1)=? AND tool=? AND args=? "
                "ORDER BY id DESC LIMIT 1",
                (cid, tid, int(job_id) if job_id is not None else -1,
                 int(bot_task_id) if bot_task_id is not None else -1, tool, args_json),
            )
            if existing:
                return int(existing["id"])
            cur = self._exec(
                "INSERT INTO pending_actions(tool, args, summary, created_at, conversation_id, task_id, job_id, bot_task_id) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (tool, args_json, summary, now_iso(), cid, tid,
                 int(job_id) if job_id is not None else None,
                 int(bot_task_id) if bot_task_id is not None else None),
            )
            pid = int(cur.lastrowid)
            if job_id is not None:
                self.link_pending(pid, "jobs", int(job_id))
            if bot_task_id is not None:
                self.link_pending(pid, "bot_tasks", int(bot_task_id))
            return pid

    def link_pending(self, pending_id: int, target_table: str, target_id: int) -> None:
        if target_table not in ("jobs", "bot_tasks"):
            raise ValueError(f"Unsupported link target table: {target_table}")
        self._exec(
            "INSERT OR IGNORE INTO pending_links(pending_id, target_table, target_id) VALUES (?,?,?)",
            (int(pending_id), target_table, int(target_id)),
        )

    def settle_worker_approvals(self, bot_task_id: int) -> int:
        """Settle one worker attempt from its own receipts, even if approval arrived early."""
        with self._lock, self.db:
            task = self._one("SELECT status, tools_used FROM bot_tasks WHERE id=?", (bot_task_id,))
            if not task or task["status"] == "running":
                return 0
            rows = self._all(
                "SELECT id, job_id, conversation_id, status, exec_status FROM pending_actions "
                "WHERE bot_task_id=? ORDER BY id", (bot_task_id,))
            if not rows or any(r["status"] == "pending" for r in rows):
                return 0
            used = json.loads(task["tools_used"] or "[]")
            if any(r["status"] == "failed" or r["exec_status"] == "failed" for r in rows):
                status, reason = "failed", "批准后的操作执行失败"
            elif any(r["status"] in ("expired", "rejected") for r in rows):
                status, reason = "cancelled", "存在已拒绝或过期的操作"
            elif (any(r["exec_status"] != "done" for r in rows)
                  or any(not u.get("ok") for u in used)
                  or {u["pending_id"] for u in used if u.get("pending_id")} != {r["id"] for r in rows}):
                status, reason = "needs_review", "其他工具失败或执行回执不完整"
            else:
                status, reason = "done", "所有授权操作均已执行成功"
            ids = "、".join(f"#{r['id']}" for r in rows)
            result = f"{reason}（{ids}）"
            ts = now_iso()
            changed = self.db.execute(
                "UPDATE bot_tasks SET status=?, result=?, finished_at=? "
                "WHERE id=? AND status='awaiting_approval'", (status, result, ts, bot_task_id)
            ).rowcount
            job_id = rows[0]["job_id"]
            if job_id is not None and (changed or task["status"] == status):
                changed += self.db.execute(
                    "UPDATE jobs SET status=?, result=?, error=?, finished_at=?, updated_at=? "
                    "WHERE id=? AND conversation_id=? AND status='awaiting_approval' "
                    "AND NOT EXISTS (SELECT 1 FROM pending_actions p "
                    "WHERE p.job_id=jobs.id AND p.bot_task_id>?)",
                    (status, result, "" if status == "done" else reason, ts, ts,
                     job_id, rows[0]["conversation_id"], bot_task_id),
                ).rowcount
            return changed

    def sync_pending_targets(self, pending_id: int, new_status: str, new_result: str) -> int:
        """Exact integer-ID synchronization of waiting jobs/bot_tasks for `pending_id` (LZ-02)."""
        pid = int(pending_id)
        now_ts = now_iso()
        updated = 0
        exact_pat = re.compile(rf"(?<!\d)#{pid}(?!\d)")
        with self._lock:
            owner = self._one("SELECT bot_task_id FROM pending_actions WHERE id=?", (pid,))
            if owner and owner["bot_task_id"] is not None:
                return self.settle_worker_approvals(owner["bot_task_id"])
            linked = self._all(
                "SELECT target_table, target_id FROM pending_links WHERE pending_id=?", (pid,)
            )
            handled: set[tuple[str, int]] = set()
            for lk in linked:
                tbl, tid = lk["target_table"], int(lk["target_id"])
                if tbl not in ("jobs", "bot_tasks"):
                    continue
                col_ts = "updated_at" if tbl == "jobs" else "finished_at"
                cur = self.db.execute(
                    f"UPDATE {tbl} SET status=?, result=?, {col_ts}=? WHERE id=? AND status='awaiting_approval'",
                    (new_status, new_result, now_ts, tid),
                )
                updated += cur.rowcount
                handled.add((tbl, tid))
            # Direct column match on pending_actions itself (back-reference)
            prow = self._one("SELECT job_id, bot_task_id FROM pending_actions WHERE id=?", (pid,))
            if prow:
                for col, tbl in (("job_id", "jobs"), ("bot_task_id", "bot_tasks")):
                    tid_v = prow.get(col)
                    if tid_v is not None and (tbl, int(tid_v)) not in handled:
                        col_ts = "updated_at" if tbl == "jobs" else "finished_at"
                        cur = self.db.execute(
                            f"UPDATE {tbl} SET status=?, result=?, {col_ts}=? WHERE id=? AND status='awaiting_approval'",
                            (new_status, new_result, now_ts, int(tid_v)),
                        )
                        updated += cur.rowcount
                        handled.add((tbl, int(tid_v)))
            # Legacy unlinked fallback using strict non-digit boundary so `#1` NEVER hits `#10`/`#100`
            existing_tbls = {
                r["name"] for r in self._all("SELECT name FROM sqlite_master WHERE type='table'")
            }
            for tbl in ("jobs", "bot_tasks"):
                if tbl not in existing_tbls:
                    continue
                col_ts = "updated_at" if tbl == "jobs" else "finished_at"
                for rw in self._all(f"SELECT id, result FROM {tbl} WHERE status='awaiting_approval'"):
                    tid = int(rw["id"])
                    if (tbl, tid) in handled:
                        continue
                    has_any_link = self._one(
                        "SELECT 1 FROM pending_links WHERE target_table=? AND target_id=? LIMIT 1",
                        (tbl, tid),
                    )
                    if has_any_link:
                        continue
                    if exact_pat.search(str(rw.get("result") or "")):
                        cur = self.db.execute(
                            f"UPDATE {tbl} SET status=?, result=?, {col_ts}=? WHERE id=?",
                            (new_status, new_result, now_ts, tid),
                        )
                        updated += cur.rowcount
            self.db.commit()
        return updated

    def get_pending(self, pid: int) -> dict | None:
        r = self._one("SELECT * FROM pending_actions WHERE id=?", (pid,))
        if r:
            r["args"] = json.loads(r["args"])
        return r

    def expire_stale_pending(self, max_age_hours: int = 24) -> int:
        """Auto-expire stale pending approval requests so days-old cards never haunt casual chats."""
        from datetime import timedelta
        cutoff = (datetime.now() - timedelta(hours=max(1, int(max_age_hours)))).replace(microsecond=0).isoformat()
        with self._lock:
            stale = self._all("SELECT DISTINCT bot_task_id FROM pending_actions "
                              "WHERE status='pending' AND created_at < ? AND bot_task_id IS NOT NULL", (cutoff,))
            cur = self._exec(
                "UPDATE pending_actions SET status='expired', exec_status='cancelled', "
                "result='超过有效期未处理，已自动过期', resolved_at=? WHERE status='pending' AND created_at < ?",
                (now_iso(), cutoff),
            )
            for row in stale:
                self.settle_worker_approvals(row["bot_task_id"])
            return cur.rowcount

    def dismiss_all_pending(self, status: str = "rejected", note: str = "用户一键全部忽略") -> int:
        """Bulk-dismiss all currently pending approval requests and sync linked targets atomically."""
        with self._lock:
            pids = [int(r["id"]) for r in self._all("SELECT id FROM pending_actions WHERE status='pending'")]
            cur = self.db.execute(
                "UPDATE pending_actions SET status=?, decision='rejected', exec_status='cancelled', result=?, resolved_at=? "
                "WHERE status='pending'",
                (status, note, now_iso()),
            )
            self.db.commit()
            for pid in pids:
                self.sync_pending_targets(pid, "cancelled", note)
            return cur.rowcount

    def list_pending(self, status: str = "pending", *, auto_expire: bool = True,
                     conversation_id: int | None = None) -> list[dict]:
        if status == "pending" and auto_expire:
            self.expire_stale_pending(24)
        if conversation_id is not None:
            rows = self._all(
                "SELECT * FROM pending_actions WHERE status=? AND COALESCE(conversation_id,1)=? ORDER BY id",
                (status, int(conversation_id)),
            )
        else:
            rows = self._all("SELECT * FROM pending_actions WHERE status=? ORDER BY id", (status,))
        for r in rows:
            r["args"] = json.loads(r["args"])
        return rows

    def list_all_pending(self, limit: int = 50) -> list[dict]:
        rows = self._all("SELECT * FROM pending_actions ORDER BY id DESC LIMIT ?", (limit,))
        for r in rows:
            r["args"] = json.loads(r["args"])
        return rows

    def resolve_pending(self, pid: int, status: str, result: str = "", *,
                        decision: str = "", exec_status: str = "",
                        exit_code: int | None = None, error_type: str = "") -> None:
        dec = decision or ("rejected" if status == "rejected" else "approved")
        exs = exec_status or ("cancelled" if status == "rejected" else ("failed" if status == "failed" else "done"))
        self._exec(
            "UPDATE pending_actions SET status=?, decision=?, exec_status=?, exit_code=?, error_type=?, result=?, resolved_at=? WHERE id=?",
            (status, dec, exs, exit_code, error_type or "", result, now_iso(), pid),
        )

    # -------------------------------------------------------------- reminders
    def add_reminder(self, due_at: str, text: str) -> int:
        cur = self._exec("INSERT INTO reminders(due_at, text, created_at) VALUES (?,?,?)", (due_at, text, now_iso()))
        return cur.lastrowid

    def list_reminders(self, status: str = "scheduled") -> list[dict]:
        return self._all("SELECT * FROM reminders WHERE status=? ORDER BY due_at", (status,))

    def due_reminders(self, now: str) -> list[dict]:
        return self._all("SELECT * FROM reminders WHERE status='scheduled' AND due_at <= ? ORDER BY due_at", (now,))

    def set_reminder_status(self, rid: int, status: str) -> bool:
        cur = self._exec("UPDATE reminders SET status=? WHERE id=?", (status, rid))
        return cur.rowcount > 0

    # ------------------------------------------------------------------- bots
    def _bot(self, row: dict) -> dict:
        row["enabled"] = bool(row.get("enabled"))
        row["unread"] = bool(row.get("unread"))
        row["pinned"] = bool(row.get("pinned"))
        row["private_local"] = bool(row.get("private_local"))
        row["provider"] = row.get("provider") or ""
        row["model"] = row.get("model") or ""
        try:
            row["allowed_tools"] = json.loads(row.get("allowed_tools") or "[]")
        except (TypeError, json.JSONDecodeError):
            row["allowed_tools"] = []
        return row

    def list_bots(self, enabled_only: bool = False) -> list[dict]:
        sql = "SELECT * FROM bots" + (" WHERE enabled=1" if enabled_only else "") + " ORDER BY pinned DESC, id ASC"
        rows = [self._bot(r) for r in self._all(sql)]
        for r in rows:
            st = self._one("SELECT COUNT(*) AS n, MAX(status='running') AS running FROM bot_tasks WHERE bot_id=?", (r["id"],))
            r["task_count"] = st["n"] if st else 0
            r["running"] = bool(st["running"]) if st and st["running"] is not None else False
        return rows

    def get_bot(self, bot_id: int) -> dict | None:
        r = self._one("SELECT * FROM bots WHERE id=?", (int(bot_id),))
        return self._bot(r) if r else None

    def get_bot_by_name(self, name: str) -> dict | None:
        name = (name or "").strip().lower()
        for b in self.list_bots():
            if b["name"].lower() == name:
                return b
        return None

    def add_bot(self, name: str, duty: str, keywords: str = "", system_prompt: str = "",
                color: str = "", allowed_tools: list[str] | None = None,
                provider: str = "", model: str = "", pinned: bool = False,
                private_local: bool = False) -> int:
        palette = ["#22c55e", "#8b5cf6", "#f59e0b", "#ec4899", "#06b6d4", "#6366f1", "#ef4444", "#14b8a6"]
        if not color:
            color = palette[len(self.list_bots()) % len(palette)]
        if allowed_tools is None:
            allowed_tools = ["get_current_time", "web_search", "fetch_url", "list_files", "read_file", "write_file",
                             "save_skill", "list_skills", "load_skill", "log_life", "life_summary"]
        ts = now_iso()
        cur = self._exec(
            "INSERT INTO bots(name, color, duty, keywords, system_prompt, allowed_tools, provider, model, pinned, private_local, enabled, unread, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,1,1,?,?)",
            (name.strip(), color, duty.strip(), keywords.strip(), (system_prompt or "").strip(),
             json.dumps(allowed_tools, ensure_ascii=False), (provider or "").strip(), (model or "").strip(),
             int(bool(pinned)), int(bool(private_local)), ts, ts))
        return cur.lastrowid

    def update_bot(self, bot_id: int, **fields) -> bool:
        b = self.get_bot(bot_id)
        if not b:
            return False
        name = str(fields["name"]).strip() if fields.get("name") else b["name"]
        color = str(fields["color"]).strip() if fields.get("color") else b["color"]
        duty = str(fields["duty"]).strip() if fields.get("duty") else b["duty"]
        keywords = str(fields["keywords"]).strip() if fields.get("keywords") is not None else b["keywords"]
        system_prompt = str(fields["system_prompt"]).strip() if fields.get("system_prompt") is not None else b["system_prompt"]
        allowed_tools = fields["allowed_tools"] if isinstance(fields.get("allowed_tools"), list) else b["allowed_tools"]
        provider = str(fields["provider"]).strip() if fields.get("provider") is not None else b["provider"]
        model = str(fields["model"]).strip() if fields.get("model") is not None else b["model"]
        pinned = int(bool(fields["pinned"])) if fields.get("pinned") is not None else int(b["pinned"])
        private_local = int(bool(fields["private_local"])) if fields.get("private_local") is not None else int(b["private_local"])
        enabled = int(bool(fields["enabled"])) if fields.get("enabled") is not None else int(b["enabled"])
        unread = int(bool(fields["unread"])) if fields.get("unread") is not None else int(b["unread"])
        self._exec(
            "UPDATE bots SET name=?, color=?, duty=?, keywords=?, system_prompt=?, allowed_tools=?, provider=?, model=?, pinned=?, private_local=?, enabled=?, unread=?, updated_at=? WHERE id=?",
            (name, color, duty, keywords, system_prompt, json.dumps(allowed_tools, ensure_ascii=False),
             provider, model, pinned, private_local, enabled, unread, now_iso(), int(bot_id)))
        return True

    def duplicate_bot(self, bot_id: int) -> int | None:
        b = self.get_bot(bot_id)
        if not b:
            return None
        base = b["name"] + " 副本"
        name = base
        idx = 2
        while self.get_bot_by_name(name):
            name = f"{base}{idx}"
            idx += 1
        return self.add_bot(name, b["duty"], b["keywords"], b["system_prompt"], b["color"],
                            b["allowed_tools"], b["provider"], b["model"], pinned=False)

    def delete_bot(self, bot_id: int) -> bool:
        self._exec("DELETE FROM bot_tasks WHERE bot_id=?", (int(bot_id),))
        cur = self._exec("DELETE FROM bots WHERE id=?", (int(bot_id),))
        return cur.rowcount > 0

    def clear_bot_unread(self, bot_id: int) -> None:
        self._exec("UPDATE bots SET unread=0 WHERE id=?", (int(bot_id),))

    def set_all_bots_enabled(self, enabled: bool) -> int:
        """Pause or wake all worker bots at once (OpenMausBot v0.1.221 pattern)."""
        cur = self._exec("UPDATE bots SET enabled=?, updated_at=?", (1 if enabled else 0, now_iso()))
        return cur.rowcount

    # -------------------------------------------------------------- bot tasks
    def add_bot_task(self, bot_id: int, bot_name: str, task: str, context: str = "", source: str = "linze") -> int:
        cur = self._exec(
            "INSERT INTO bot_tasks(bot_id, bot_name, task, context, status, source, created_at) VALUES (?,?,?,?,'running',?,?)",
            (int(bot_id), bot_name, task.strip(), (context or "").strip(), source, now_iso()))
        self._exec("UPDATE bots SET unread=1 WHERE id=?", (int(bot_id),))
        return cur.lastrowid

    def finish_bot_task(self, task_id: int, status: str, result: str, tools_used: list | None = None) -> None:
        self._exec(
            "UPDATE bot_tasks SET status=?, result=?, tools_used=?, finished_at=? WHERE id=?",
            (status, result[:8000], json.dumps(tools_used or [], ensure_ascii=False), now_iso(), int(task_id)))

    def list_bot_tasks(self, bot_id: int | None = None, limit: int = 30) -> list[dict]:
        if bot_id is not None:
            rows = self._all("SELECT * FROM bot_tasks WHERE bot_id=? ORDER BY id DESC LIMIT ?", (int(bot_id), int(limit)))
        else:
            rows = self._all("SELECT * FROM bot_tasks ORDER BY id DESC LIMIT ?", (int(limit),))
        for r in rows:
            try:
                r["tools_used"] = json.loads(r.get("tools_used") or "[]")
            except (TypeError, json.JSONDecodeError):
                r["tools_used"] = []
        return rows

    # ------------------------------------------------------------------ sites
    def _site(self, row: dict) -> dict:
        row["public_access"] = bool(row.get("public_access"))
        row["published_url"] = row.get("published_url") or ""
        return row

    def list_sites(self) -> list[dict]:
        return [self._site(r) for r in self._all("SELECT * FROM sites ORDER BY updated_at DESC, id DESC")]

    def get_site(self, slug_or_id) -> dict | None:
        if isinstance(slug_or_id, int) or str(slug_or_id).isdigit():
            r = self._one("SELECT * FROM sites WHERE id=?", (int(slug_or_id),))
        else:
            r = self._one("SELECT * FROM sites WHERE slug=?", (str(slug_or_id).strip().lower(),))
        return self._site(r) if r else None

    def upsert_site(self, slug: str, title: str, description: str = "", entry: str = "index.html",
                    public_access: bool = False) -> int:
        slug = slug.strip().lower()
        ts = now_iso()
        cur = self.get_site(slug)
        if cur:
            self._exec(
                "UPDATE sites SET title=?, description=?, entry=?, public_access=?, updated_at=? WHERE id=?",
                (title.strip(), description.strip(), entry or "index.html", int(bool(public_access)), ts, cur["id"]))
            return cur["id"]
        c = self._exec(
            "INSERT INTO sites(slug, title, description, entry, public_access, status, created_at, updated_at) "
            "VALUES (?,?,?,?,?,'local',?,?)",
            (slug, title.strip(), description.strip(), entry or "index.html", int(bool(public_access)), ts, ts))
        return c.lastrowid

    def update_site(self, site_id: int, **fields) -> bool:
        s = self.get_site(site_id)
        if not s:
            return False
        title = str(fields["title"]).strip() if fields.get("title") else s["title"]
        desc = str(fields["description"]).strip() if fields.get("description") is not None else s["description"]
        pub = int(bool(fields["public_access"])) if fields.get("public_access") is not None else int(s["public_access"])
        status = str(fields["status"]) if fields.get("status") else s["status"]
        pub_url = str(fields["published_url"]) if fields.get("published_url") is not None else s["published_url"]
        pub_at = fields.get("published_at") if "published_at" in fields else s.get("published_at")
        self._exec(
            "UPDATE sites SET title=?, description=?, public_access=?, status=?, published_url=?, published_at=?, updated_at=? WHERE id=?",
            (title, desc, pub, status, pub_url, pub_at, now_iso(), s["id"]))
        return True

    def delete_site(self, slug_or_id) -> bool:
        s = self.get_site(slug_or_id)
        if not s:
            return False
        cur = self._exec("DELETE FROM sites WHERE id=?", (s["id"],))
        return cur.rowcount > 0

    # -------------------------------------------------------------- life logs
    def add_life_log(self, kind: str, title: str, value: float | None = None,
                     unit: str = "", note: str = "", logged_at: str = "") -> int:
        if kind not in ("workout", "sleep", "expense", "weight", "mood"):
            kind = "workout"
        day = (logged_at or "").strip()[:10] or datetime.now().strftime("%Y-%m-%d")
        val = float(value) if value is not None and value != "" else None
        cur = self._exec(
            "INSERT INTO life_logs(kind, title, value, unit, note, logged_at, created_at) VALUES (?,?,?,?,?,?,?)",
            (kind, title.strip(), val, (unit or "").strip(), (note or "").strip(), day, now_iso()))
        return cur.lastrowid

    def list_life_logs(self, kind: str | None = None, days: int | None = None, limit: int = 80) -> list[dict]:
        sql = "SELECT * FROM life_logs WHERE 1=1"
        params: list = []
        if kind:
            sql += " AND kind=?"
            params.append(kind)
        if days:
            from datetime import timedelta
            since = (datetime.now() - timedelta(days=int(days) - 1)).strftime("%Y-%m-%d")
            sql += " AND logged_at >= ?"
            params.append(since)
        sql += " ORDER BY logged_at DESC, id DESC LIMIT ?"
        params.append(int(limit))
        return self._all(sql, params)

    def delete_life_log(self, log_id: int) -> bool:
        cur = self._exec("DELETE FROM life_logs WHERE id=?", (int(log_id),))
        return cur.rowcount > 0

    def life_summary(self, days: int = 7) -> dict:
        rows = self.list_life_logs(days=days, limit=500)
        workouts = [r for r in rows if r["kind"] == "workout"]
        sleeps = [r for r in rows if r["kind"] == "sleep" and r["value"] is not None]
        expenses = [r for r in rows if r["kind"] == "expense" and r["value"] is not None]
        return {
            "days": days,
            "workout_count": len(workouts),
            "workout_minutes": round(sum(r["value"] or 0 for r in workouts if r["unit"] in ("分钟", "min", "")), 1),
            "sleep_avg": round(sum(r["value"] for r in sleeps) / len(sleeps), 1) if sleeps else None,
            "expense_total": round(sum(r["value"] for r in expenses), 2),
            "expense_count": len(expenses),
            "recent_count": len(rows),
        }

    # ---------------------------------------------------------- conversations
    def list_conversations(self) -> list[dict]:
        rows = self._all("SELECT * FROM conversations ORDER BY (id=1) DESC, updated_at DESC, id DESC")
        for r in rows:
            r["mode"] = str(r.get("mode") or "normal")
            last = self._one(
                "SELECT content, role FROM messages WHERE conversation_id=? AND role NOT IN ('event','hook_notice') ORDER BY id DESC LIMIT 1",
                (r["id"],),
            )
            r["preview"] = (last["content"][:28] if last else "")
        return rows

    def add_conversation(self, title: str, mode: str = "normal") -> int:
        ts = now_iso()
        eff_mode = "lightweight" if str(mode or "").strip().lower() == "lightweight" else "normal"
        cur = self._exec("INSERT INTO conversations(title, mode, created_at, updated_at) VALUES (?,?,?,?)",
                         (title.strip() or "新会话", eff_mode, ts, ts))
        return cur.lastrowid

    def get_conversation_mode(self, cid: int) -> str:
        row = self._one("SELECT mode FROM conversations WHERE id=?", (int(cid or 1),))
        return str((row or {}).get("mode") or "normal")

    def set_conversation_mode(self, cid: int, mode: str) -> bool:
        eff_mode = "lightweight" if str(mode or "").strip().lower() == "lightweight" else "normal"
        cur = self._exec("UPDATE conversations SET mode=?, updated_at=? WHERE id=?",
                         (eff_mode, now_iso(), int(cid or 1)))
        return cur.rowcount > 0

    def rename_conversation(self, cid: int, title: str) -> bool:
        cur = self._exec("UPDATE conversations SET title=?, updated_at=? WHERE id=?",
                         (title.strip() or "会话", now_iso(), int(cid)))
        return cur.rowcount > 0

    def delete_conversation(self, cid: int) -> bool:
        if int(cid) == 1:
            return False  # keep main chat
        self._exec("DELETE FROM messages WHERE conversation_id=?", (int(cid),))
        cur = self._exec("DELETE FROM conversations WHERE id=?", (int(cid),))
        return cur.rowcount > 0

    # ------------------------------------------------------------- next steps
    def add_next_step(self, text: str, est_minutes: int = 5, project: str = "") -> int:
        cur = self._exec(
            "INSERT INTO next_steps(project, text, est_minutes, status, created_at) VALUES (?,?,?,'open',?)",
            ((project or "").strip(), text.strip(), max(1, min(240, int(est_minutes or 5))), now_iso()))
        return cur.lastrowid

    def list_next_steps(self, max_minutes: int | None = None, include_done: bool = False) -> list[dict]:
        sql = "SELECT * FROM next_steps WHERE 1=1"
        params: list = []
        if not include_done:
            sql += " AND status='open'"
        if max_minutes is not None:
            sql += " AND est_minutes <= ?"
            params.append(int(max_minutes))
        sql += " ORDER BY est_minutes ASC, id DESC"
        return self._all(sql, params)

    def set_next_step_status(self, sid: int, status: str) -> bool:
        cur = self._exec("UPDATE next_steps SET status=? WHERE id=?", (status, int(sid)))
        return cur.rowcount > 0

    def delete_next_step(self, sid: int) -> bool:
        cur = self._exec("DELETE FROM next_steps WHERE id=?", (int(sid),))
        return cur.rowcount > 0

    # -------------------------------------------------------------- llm usage
    def log_llm_usage(self, caller: str, provider: str, model: str, latency_ms: int,
                      ok: bool = True, error: str = "") -> None:
        self._exec(
            "INSERT INTO llm_usage(caller, provider, model, latency_ms, ok, error, created_at) VALUES (?,?,?,?,?,?,?)",
            (caller, provider or "", model or "", int(latency_ms), int(bool(ok)), (error or "")[:200], now_iso()))

    def usage_summary(self, days: int = 7) -> dict:
        from datetime import timedelta
        since = (datetime.now() - timedelta(days=int(days) - 1)).strftime("%Y-%m-%d")
        rows = self._all(
            "SELECT caller, model, COUNT(*) AS calls, SUM(ok) AS ok_calls, "
            "CAST(AVG(latency_ms) AS INTEGER) AS avg_ms "
            "FROM llm_usage WHERE substr(created_at,1,10) >= ? "
            "GROUP BY caller, model ORDER BY calls DESC", (since,))
        total = self._one(
            "SELECT COUNT(*) AS calls, SUM(ok) AS ok_calls, CAST(AVG(latency_ms) AS INTEGER) AS avg_ms "
            "FROM llm_usage WHERE substr(created_at,1,10) >= ?", (since,))
        return {
            "days": days,
            "total_calls": (total["calls"] if total else 0) or 0,
            "ok_calls": (total["ok_calls"] if total else 0) or 0,
            "avg_ms": (total["avg_ms"] if total else 0) or 0,
            "by_caller": rows,
        }
