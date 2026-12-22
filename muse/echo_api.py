"""Echo (回响) reading archive & anti-spoiler integration API."""
from __future__ import annotations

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
    rows = store._all("SELECT * FROM books ORDER BY (status='reading') DESC, updated_at DESC, id DESC")
    for r in rows:
        cnt = store._one("SELECT COUNT(*) AS n FROM book_highlights WHERE book_id=?", (r["id"],))
        r["highlight_count"] = cnt["n"] if cnt else 0
    return rows


def update_book_progress(store, book_id: int, progress: int, status: str | None = None) -> bool:
    init_schema(store)
    p = max(0, min(100, int(progress)))
    st = status if status in ("reading", "done", "want") else ("done" if p >= 100 else "reading")
    ts = datetime.now().replace(microsecond=0).isoformat()
    return store._exec("UPDATE books SET progress=?, status=?, updated_at=? WHERE id=?",
                       (p, st, ts, int(book_id))).rowcount > 0


def delete_book(store, book_id: int) -> bool:
    init_schema(store)
    store._exec("DELETE FROM book_highlights WHERE book_id=?", (int(book_id),))
    return store._exec("DELETE FROM books WHERE id=?", (int(book_id),)).rowcount > 0


def add_highlight(store, book_id: int, quote: str, note: str = "", progress: int | None = None,
                  chapter: str = "") -> int:
    init_schema(store)
    b = store._one("SELECT progress FROM books WHERE id=?", (int(book_id),))
    prog = int(progress) if progress is not None else (b["progress"] if b else 0)
    ts = datetime.now().replace(microsecond=0).isoformat()
    cur = store._exec(
        "INSERT INTO book_highlights(book_id, progress, chapter, quote, note, created_at) VALUES (?,?,?,?,?,?)",
        (int(book_id), prog, (chapter or "").strip(), quote.strip(), (note or "").strip(), ts))
    return cur.lastrowid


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
