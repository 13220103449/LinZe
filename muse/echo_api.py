"""Echo (回响) reading archive & anti-spoiler integration API."""
from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    author TEXT DEFAULT '',
    status TEXT DEFAULT 'reading',   -- reading | done | want
    progress INTEGER DEFAULT 0,      -- 0..100 percent
    total_pages INTEGER DEFAULT 0,
    source TEXT DEFAULT 'manual',    -- manual | echo | import
    summary TEXT DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS book_highlights (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id INTEGER NOT NULL,
    progress INTEGER DEFAULT 0,
    chapter TEXT DEFAULT '',
    quote TEXT NOT NULL,
    note TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS echo_progress_state (
    book_id INTEGER PRIMARY KEY,
    revision INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS echo_receipts (
    book_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    device_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    outcome INTEGER NOT NULL,
    PRIMARY KEY (book_id, kind, device_id, event_id)
);
"""


def init_schema(store) -> None:
    with store._lock:
        store.db.executescript(SCHEMA)
        store.db.commit()


def add_book(store, title: str, author: str = "", status: str = "reading",
             progress: int = 0, total_pages: int = 0, source: str = "manual", summary: str = "") -> int:
    init_schema(store)
    if status not in ("reading", "done", "want"):
        status = "reading"
    ts = datetime.now().replace(microsecond=0).isoformat()
    cur = store._exec(
        "INSERT INTO books(title, author, status, progress, total_pages, source, summary, updated_at) VALUES (?,?,?,?,?,?,?,?)",
        (title.strip(), (author or "").strip(), status, max(0, min(100, int(progress or 0))),
         max(0, int(total_pages or 0)), source, (summary or "").strip(), ts))
    return cur.lastrowid


def list_books(store) -> list[dict]:
    init_schema(store)
    rows = store._all("SELECT b.*, COALESCE(s.revision, 0) AS revision FROM books b "
                      "LEFT JOIN echo_progress_state s ON s.book_id=b.id "
                      "ORDER BY (status='reading') DESC, updated_at DESC, b.id DESC")
    for r in rows:
        cnt = store._one("SELECT COUNT(*) AS n FROM book_highlights WHERE book_id=?", (r["id"],))
        r["highlight_count"] = cnt["n"] if cnt else 0
    return rows


class EchoConflict(ValueError):
    """The device needs to re-read the current state before sending a new event."""


@contextmanager
def _book_write(store, book_id):
    """Serialize receipt lookup and mutation across connections, including deletes."""
    init_schema(store)
    with store._lock, store.db:
        store.db.execute("BEGIN IMMEDIATE")
        book = store._one("SELECT b.progress, COALESCE(s.revision, 0) AS revision "
                          "FROM books b LEFT JOIN echo_progress_state s ON s.book_id=b.id "
                          "WHERE b.id=?", (book_id,))
        if not book:
            raise LookupError("书籍不存在")
        yield book


def _receipt(store, key, payload, apply):
    """Return the first outcome for this event. Never persist a second copy of note text."""
    device, event = key[2:]
    if not isinstance(device, str) or len(device) > 128 or (device and not device.strip()):
        raise ValueError("device_id 格式错误")
    if event is None:
        return apply()
    if not isinstance(event, str) or not event.strip() or len(event) > 128:
        raise ValueError("event_id 格式错误")
    digest = hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()
    old = store._one("SELECT fingerprint, outcome FROM echo_receipts "
                     "WHERE book_id=? AND kind=? AND device_id=? AND event_id=?", key)
    if old:
        if old["fingerprint"] != digest:
            raise EchoConflict("同一事件编号对应了不同内容")
        return old["outcome"]
    result = apply()
    store.db.execute("INSERT INTO echo_receipts(book_id,kind,device_id,event_id,fingerprint,outcome) "
                     "VALUES (?,?,?,?,?,?)", (*key, digest, result))
    return result


def update_book_progress(store, book_id: int, progress: int, status: str | None = None,
                         *, event_id=None, device_id="", base_revision=None) -> bool:
    """Legacy writes remain absolute. Offline events need a matching revision to rewind."""
    if base_revision is not None and (type(base_revision) is not int or not 0 <= base_revision < 2**63):
        raise ValueError("base_revision 格式错误")
    p = max(0, min(100, int(progress)))
    st = status if status in ("reading", "done", "want") else ("done" if p >= 100 else "reading")
    with _book_write(store, book_id) as book:
        def apply():
            if base_revision is not None and base_revision != book["revision"]:
                raise EchoConflict("阅读进度已变化，请先核对最新版本")
            if event_id is not None and base_revision is None and p < book["progress"]:
                return 0
            ts = datetime.now().replace(microsecond=0).isoformat()
            store.db.execute("UPDATE books SET progress=?, status=?, updated_at=? WHERE id=?",
                             (p, st, ts, book_id))
            store.db.execute("INSERT OR REPLACE INTO echo_progress_state(book_id,revision) VALUES (?,?)",
                             (book_id, book["revision"] + 1))
            return 1

        return bool(_receipt(store, (book_id, "progress", device_id, event_id), (p, st, base_revision), apply))


def delete_book(store, book_id: int) -> bool:
    init_schema(store)
    with store._lock, store.db:
        store.db.execute("DELETE FROM book_highlights WHERE book_id=?", (book_id,))
        store.db.execute("DELETE FROM echo_progress_state WHERE book_id=?", (book_id,))
        store.db.execute("DELETE FROM echo_receipts WHERE book_id=?", (book_id,))
        return store.db.execute("DELETE FROM books WHERE id=?", (book_id,)).rowcount > 0


def add_highlight(store, book_id: int, quote: str, note: str = "", progress: int | None = None,
                  chapter: str = "", *, event_id=None, device_id="") -> int:
    pos = int(progress) if progress is not None else None
    text = ((chapter or "").strip(), quote.strip(), (note or "").strip())
    with _book_write(store, book_id) as book:
        def apply():
            ts = datetime.now().replace(microsecond=0).isoformat()
            return store.db.execute(
                "INSERT INTO book_highlights(book_id, progress, chapter, quote, note, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (book_id, book["progress"] if pos is None else pos, *text, ts)).lastrowid

        return _receipt(store, (book_id, "highlight", device_id, event_id), (pos, *text), apply)


def anti_spoiler_recap(store, book_id: int) -> dict | None:
    """Return ONLY highlights/notes at or before the user's current progress (strict anti-spoiler)."""
    init_schema(store)
    b = store._one("SELECT * FROM books WHERE id=?", (int(book_id),))
    if not b:
        return None
    hls = store._all(
        "SELECT * FROM book_highlights WHERE book_id=? AND progress <= ? ORDER BY progress ASC, id ASC",
        (int(book_id), int(b["progress"])))
    return {
        "book": b,
        "safe_progress": int(b["progress"]),
        "highlights": hls,
        "anti_spoiler_rule": f"严格只讨论到第 {b['progress']}% 进度，禁止剧透后续情节。",
    }
