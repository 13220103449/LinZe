"""CJK-aware SQLite FTS5 full-text search (adapted from OpenMausBot `server/cjk-search.ts`).

SQLite's default unicode61 tokenizer treats a whole Chinese run as one token, so substring words
never match. Inserting U+200B zero-width spaces around CJK characters turns each character into an
indexable token; queries split Chinese phrases into overlapping bigrams (minus filler particles).
Falls back gracefully to SQL LIKE if SQLite was built without FTS5.
"""
from __future__ import annotations

import re

SEARCH_MARK = "\u200b"
_CJK_CLASS = r"\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
_CJK_CHAR_RE = re.compile(f"[{_CJK_CLASS}]")
_CJK_BOUNDARY_RE = re.compile(rf"(?<=[{_CJK_CLASS}])(?=[{_CJK_CLASS}\w])|(?<=[\w])(?=[{_CJK_CLASS}])")
_CJK_RUNS_RE = re.compile(rf"[{_CJK_CLASS}]+|[^{_CJK_CLASS}]+")
_FILLER_RE = re.compile(
    r"(我们|你们|他们|这个|那个|一下|一个|可以|时候|现在|知道|告诉|记得|还是|就是|不是|没有|已经|因为|所以|但是|如果|然后|还有|请问|帮我|怎样|这样|那样|哪里|哪个|应该|一些|[的了是吗呢吧啊呀哦嗯么])"
)


def has_cjk(text: str) -> bool:
    return bool(_CJK_CHAR_RE.search(text or ""))


def cjk_search_text(text: str | None) -> str | None:
    if not text or not has_cjk(text):
        return None
    return _CJK_BOUNDARY_RE.sub(SEARCH_MARK, text)


def strip_search_marks(text: str | None) -> str:
    return (text or "").replace(SEARCH_MARK, "")


def _fts_phrase(term: str) -> str:
    cleaned = term.replace('"', "").strip()
    tokenized = _CJK_BOUNDARY_RE.sub(" ", cleaned)
    return f'"{tokenized}"'


def build_fts_query(raw: str) -> str:
    """Build a safe FTS5 MATCH expression supporting mixed Chinese + English queries."""
    q = (raw or "").strip()
    if not q:
        return ""
    parts: list[str] = []
    for tok in re.split(r"\s+", q):
        tok = re.sub(r'["\'()*^:+]', "", tok).strip()
        if not tok:
            continue
        for run in _CJK_RUNS_RE.findall(tok):
            if not has_cjk(run):
                if re.search(r"\w", run):
                    parts.append(f'"{run}"')
                continue
            segs = [s for s in _FILLER_RE.sub(" ", run).split(" ") if s]
            bigrams: list[str] = []
            for seg in segs:
                for i in range(len(seg) - 1):
                    bigrams.append(seg[i:i + 2])
            if bigrams:
                parts.extend(_fts_phrase(bg) for bg in bigrams[:12])
            else:
                for seg in segs:
                    for ch in seg[:4]:
                        parts.append(_fts_phrase(ch))
    # Deduplicate preserving order
    uniq = list(dict.fromkeys(parts))
    return " OR ".join(uniq)


def _fts_available(store) -> bool:
    try:
        store.db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS _fts_probe USING fts5(x)")
        store.db.execute("DROP TABLE IF EXISTS _fts_probe")
        return True
    except Exception:  # noqa: BLE001
        return False


def ensure_fts_indexes(store) -> bool:
    """Lazily create/sync CJK-tokenized FTS5 tables for messages and memories."""
    if getattr(store, "_fts_ready", None) is not None:
        return bool(store._fts_ready)
    with store._lock:
        if not _fts_available(store):
            store._fts_ready = False
            return False
        store.db.executescript("""
            CREATE TABLE IF NOT EXISTS fts_meta (
                kind TEXT NOT NULL,
                ref_id INTEGER NOT NULL,
                body TEXT NOT NULL,
                PRIMARY KEY(kind, ref_id)
            );
            CREATE VIRTUAL TABLE IF NOT EXISTS fts_idx USING fts5(
                kind UNINDEXED, ref_id UNINDEXED, text, tokenize='unicode61'
            );
        """)
        # Incremental sync for new messages & active memories
        last_msg = store._one("SELECT COALESCE(MAX(ref_id), 0) AS m FROM fts_meta WHERE kind='msg'")["m"]
        new_msgs = store._all(
            "SELECT id, content FROM messages WHERE id > ? AND role != 'event' ORDER BY id", (last_msg,)
        )
        for r in new_msgs:
            indexed = cjk_search_text(r["content"]) or r["content"]
            store.db.execute("INSERT OR REPLACE INTO fts_meta(kind, ref_id, body) VALUES ('msg', ?, ?)",
                             (r["id"], r["content"]))
            store.db.execute("DELETE FROM fts_idx WHERE kind='msg' AND ref_id=?", (r["id"],))
            store.db.execute("INSERT INTO fts_idx(kind, ref_id, text) VALUES ('msg', ?, ?)",
                             (r["id"], indexed))
        # Sync active memories when missing or modified
        mems = store._all("SELECT id, content FROM memories WHERE status='active'")
        active_ids = {int(m["id"]) for m in mems}
        existing_mem = {
            int(r["ref_id"]): r["body"]
            for r in store._all("SELECT ref_id, body FROM fts_meta WHERE kind='mem'")
        }
        for mid in set(existing_mem) - active_ids:
            store.db.execute("DELETE FROM fts_meta WHERE kind='mem' AND ref_id=?", (mid,))
            store.db.execute("DELETE FROM fts_idx WHERE kind='mem' AND ref_id=?", (mid,))
        for m in mems:
            mid = int(m["id"])
            if existing_mem.get(mid) != m["content"]:
                indexed = cjk_search_text(m["content"]) or m["content"]
                store.db.execute("INSERT OR REPLACE INTO fts_meta(kind, ref_id, body) VALUES ('mem', ?, ?)",
                                 (mid, m["content"]))
                store.db.execute("DELETE FROM fts_idx WHERE kind='mem' AND ref_id=?", (mid,))
                store.db.execute("INSERT INTO fts_idx(kind, ref_id, text) VALUES ('mem', ?, ?)",
                                 (mid, indexed))
        store.db.commit()
        store._fts_ready = True
        return True


def sync_fts_indexes(store) -> bool:
    """Force an incremental refresh of FTS5 indexes (cheap O(new rows))."""
    store._fts_ready = None
    return ensure_fts_indexes(store)


def search_fts(store, query: str, limit: int = 15) -> dict:
    """Search memories and messages with CJK-aware FTS5 ranking; falls back to LIKE if unavailable."""
    q = (query or "").strip()
    if not q:
        return {"query": "", "memories": store.list_memories()[:8], "messages": [], "engine": "empty"}
    if sync_fts_indexes(store):
        expr = build_fts_query(q)
        if expr:
            try:
                mem_hits = store._all(
                    """SELECT m.*, bm25(fts_idx) AS score
                       FROM fts_idx JOIN memories m ON fts_idx.kind='mem' AND fts_idx.ref_id = m.id
                       WHERE fts_idx MATCH ? AND m.status='active'
                       ORDER BY score ASC, m.importance DESC LIMIT ?""",
                    (expr, int(limit)),
                )
                msg_hits = store._all(
                    """SELECT msg.id, msg.role, msg.content, msg.created_at, msg.conversation_id,
                              bm25(fts_idx) AS score
                       FROM fts_idx JOIN messages msg ON fts_idx.kind='msg' AND fts_idx.ref_id = msg.id
                       WHERE fts_idx MATCH ? AND msg.role != 'event'
                       ORDER BY score ASC, msg.id DESC LIMIT ?""",
                    (expr, int(limit)),
                )
                for h in msg_hits:
                    h["content"] = strip_search_marks(h["content"])
                return {"query": q, "memories": mem_hits, "messages": msg_hits, "engine": "fts5-cjk"}
            except Exception:  # noqa: BLE001
                pass
    # Safe fallback
    mems = store.search_memories(q, limit)
    msgs = store._all(
        "SELECT id, role, content, created_at, conversation_id FROM messages "
        "WHERE role != 'event' AND content LIKE ? ORDER BY id DESC LIMIT ?",
        (f"%{q}%", int(limit)),
    )
    return {"query": q, "memories": mems, "messages": msgs, "engine": "like"}
