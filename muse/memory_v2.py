"""Memory v2 (pure stdlib SQLite): temporal fact versioning, scopes, entity edges & hybrid RRF recall.

Adopts proven patterns evaluated in `docs/memory-architecture-eval.md`:
- Graphiti: temporal validity (`valid_from`/`valid_until`) + `supersedes_id` history chain.
- Hindsight: multi-strategy hybrid recall merged with Reciprocal Rank Fusion (RRF).
- Mem0 / OpenViking: scoped banks (`global`, `user`, `bot:<id>`, `workspace`) + `source_ref`.
- Honcho: lightweight local `peer_profile_summary()` without sending data to SaaS.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from .search import search_fts

_MIGRATE_MEM_COLS = (
    ("entity_key", "TEXT DEFAULT ''"),
    ("scope", "TEXT DEFAULT 'global'"),
    ("source", "TEXT DEFAULT 'user'"),
    ("source_ref", "TEXT DEFAULT ''"),
    ("confidence", "REAL DEFAULT 0.9"),
    ("valid_from", "TEXT DEFAULT ''"),
    ("valid_until", "TEXT DEFAULT ''"),
    ("supersedes_id", "INTEGER"),
)

_EDGE_SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_edges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    src_id INTEGER NOT NULL,
    dst_id INTEGER NOT NULL,
    relation TEXT DEFAULT 'related',
    weight REAL DEFAULT 1.0,
    created_at TEXT NOT NULL,
    UNIQUE(src_id, dst_id, relation)
);
CREATE INDEX IF NOT EXISTS idx_memories_entity_scope ON memories(scope, entity_key, status);
CREATE INDEX IF NOT EXISTS idx_memory_edges_src ON memory_edges(src_id);
CREATE INDEX IF NOT EXISTS idx_memory_edges_dst ON memory_edges(dst_id);
"""


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def init_memory_v2_schema(store) -> None:
    """Non-destructive migration on existing `memories` table + `memory_edges`."""
    with store._lock:
        cols = {r["name"] for r in store._all("PRAGMA table_info(memories)")}
        for col, ddl in _MIGRATE_MEM_COLS:
            if col not in cols:
                store.db.execute(f"ALTER TABLE memories ADD COLUMN {col} {ddl}")
        store.db.executescript(_EDGE_SCHEMA)
        store.db.commit()


def normalize_entity_key(raw: str) -> str:
    txt = re.sub(r"\s+", " ", (raw or "").strip().lower())
    txt = re.sub(r"[:：=＝]+$", "", txt).strip()
    return txt[:80]


def link_memories(store, src_id: int, dst_id: int, relation: str = "related", weight: float = 1.0) -> bool:
    init_memory_v2_schema(store)
    if int(src_id) == int(dst_id):
        return False
    store._exec(
        "INSERT OR REPLACE INTO memory_edges(src_id, dst_id, relation, weight, created_at) VALUES (?,?,?,?,?)",
        (int(src_id), int(dst_id), (relation or "related")[:40], max(0.1, float(weight or 1.0)), _now()),
    )
    return True


def upsert_temporal_fact(
    store,
    entity_key: str,
    content: str,
    *,
    category: str = "fact",
    scope: str = "global",
    importance: int = 4,
    confidence: float = 0.9,
    source: str = "user",
    source_ref: str = "",
    valid_from: str = "",
) -> dict[str, Any]:
    """Insert a fact version for `(scope, entity_key)`, superseding previous active facts cleanly."""
    init_memory_v2_schema(store)
    ek = normalize_entity_key(entity_key)
    sc = (scope or "global").strip().lower()[:40] or "global"
    body = (content or "").strip()
    if not body:
        return {"ok": False, "error": "记忆内容不能为空"}
    ts = _now()
    vf = (valid_from or ts).strip()
    is_future = bool(vf and vf > ts)

    superseded_ids: list[int] = []
    prev_id = None
    if ek:
        old_rows = store._all(
            "SELECT id, content, valid_from FROM memories WHERE scope=? AND entity_key=? AND status='active' ORDER BY id DESC",
            (sc, ek),
        )
        # Deduplicate exact unchanged active fact
        if old_rows and old_rows[0]["content"].strip() == body and str(old_rows[0].get("valid_from") or "") == vf:
            return {"ok": True, "id": int(old_rows[0]["id"]), "unchanged": True, "superseded_ids": []}
        if is_future:
            # LZ-10: Future fact takes effect AT `valid_from`; keep current fact valid until then!
            for r in old_rows:
                rvf = str(r.get("valid_from") or "").strip()
                if not rvf or rvf <= ts:
                    store._exec(
                        "UPDATE memories SET valid_until=?, updated_at=? WHERE id=?",
                        (vf, ts, int(r["id"])),
                    )
                    if prev_id is None:
                        prev_id = int(r["id"])
        else:
            for r in old_rows:
                rvf = str(r.get("valid_from") or "").strip()
                if rvf and rvf > ts:
                    continue  # Don't erase an already-scheduled future transition
                superseded_ids.append(int(r["id"]))
                store._exec(
                    "UPDATE memories SET status='superseded', valid_until=?, updated_at=? WHERE id=?",
                    (ts, ts, int(r["id"])),
                )
            prev_id = superseded_ids[0] if superseded_ids else None
    cur = store._exec(
        "INSERT INTO memories(category, content, importance, status, created_at, updated_at, "
        "entity_key, scope, source, source_ref, confidence, valid_from, valid_until, supersedes_id) "
        "VALUES (?,?,?,'active',?,?,?,?,?,?,?,?,?,?)",
        (
            category, body, max(1, min(5, int(importance or 3))), ts, ts,
            ek, sc, (source or "user")[:40], (source_ref or "")[:200],
            max(0.0, min(1.0, float(confidence))), vf, "", prev_id,
        ),
    )
    new_id = cur.lastrowid
    if prev_id:
        link_memories(store, new_id, prev_id, relation="supersedes", weight=1.0)
    return {
        "ok": True,
        "id": int(new_id),
        "entity_key": ek,
        "scope": sc,
        "superseded_ids": superseded_ids,
        "valid_from": vf,
    }


def memory_history(store, entity_key: str, scope: str = "global", limit: int = 30) -> list[dict]:
    """Return full chronological version timeline for `(scope, entity_key)`."""
    init_memory_v2_schema(store)
    ek = normalize_entity_key(entity_key)
    sc = (scope or "global").strip().lower()
    if ek:
        return store._all(
            "SELECT * FROM memories WHERE scope=? AND entity_key=? ORDER BY id DESC LIMIT ?",
            (sc, ek, int(limit)),
        )
    return store._all(
        "SELECT * FROM memories WHERE scope=? ORDER BY id DESC LIMIT ?",
        (sc, int(limit)),
    )


def _is_currently_valid(row: dict, now_s: str, include_history: bool) -> bool:
    if include_history:
        return True
    if row.get("status") != "active":
        return False
    # LZ-10: Respect BOTH valid_from (future facts stay dormant!) and valid_until
    vf = (row.get("valid_from") or "").strip()
    if vf and vf > now_s:
        return False
    vu = (row.get("valid_until") or "").strip()
    if vu and vu <= now_s:
        return False
    return True


def hybrid_recall(
    store,
    query: str,
    *,
    scope: str = "",
    limit: int = 10,
    include_history: bool = False,
    rrf_k: int = 60,
) -> dict[str, Any]:
    """4-way Reciprocal Rank Fusion recall (FTS5 BM25 + entity exact + recency/validity + graph edge boost)."""
    init_memory_v2_schema(store)
    q = (query or "").strip()
    q_low = normalize_entity_key(q)
    now_s = _now()
    want_scope = (scope or "").strip().lower()

    def _scope_ok(r: dict) -> bool:
        if not want_scope:
            return True
        rs = (r.get("scope") or "global").lower()
        return rs == want_scope or rs == "global"

    scores: dict[int, float] = {}
    records: dict[int, dict] = {}
    reasons: dict[int, list[str]] = {}

    def _add(row: dict, rank: int, tag: str, weight: float = 1.0) -> None:
        mid = int(row["id"])
        if not _is_currently_valid(row, now_s, include_history) or not _scope_ok(row):
            return
        records[mid] = row
        scores[mid] = scores.get(mid, 0.0) + weight * (1.0 / (rrf_k + rank + 1))
        reasons.setdefault(mid, [])
        if tag not in reasons[mid]:
            reasons[mid].append(tag)

    # Path 1: CJK-aware FTS5 BM25 hits
    fts_res = search_fts(store, q, limit=max(limit * 2, 16))
    for i, m in enumerate(fts_res.get("memories") or []):
        _add(m, i, "fts5_bm25", weight=1.3)

    # Path 2: Entity key exact / substring match (works across active & history when requested)
    if q_low:
        status_sql = "" if include_history else "AND status='active'"
        all_ent = store._all(
            f"SELECT * FROM memories WHERE entity_key!='' {status_sql} ORDER BY id DESC LIMIT 200"
        )
        ent_rank = 0
        for m in all_ent:
            ek = normalize_entity_key(m.get("entity_key") or "")
            if ek and (ek == q_low or ek in q_low or q_low in ek):
                _add(m, ent_rank, "entity_match", weight=1.6 if ek == q_low else 1.2)
                ent_rank += 1

    # Path 3: Recency & importance ranking among matching or top memories
    where_sql = "WHERE 1=1" if include_history else "WHERE status='active'"
    rec_rows = store._all(
        f"SELECT * FROM memories {where_sql} ORDER BY updated_at DESC, importance DESC LIMIT 60"
    )
    tokens = [tok for tok in re.split(r"[\s,，、。；;:/|]+", q_low) if len(tok) >= 2]
    rec_rank = 0
    for m in rec_rows:
        txt = (m.get("content") or "").lower()
        if not q_low or any(t in txt for t in tokens):
            imp_w = 0.6 + 0.1 * max(1, min(5, int(m.get("importance") or 3)))
            conf_w = 0.7 + 0.3 * float(m.get("confidence") if m.get("confidence") is not None else 0.9)
            _add(m, rec_rank, "temporal_recency", weight=imp_w * conf_w * 0.65)
            rec_rank += 1

    # Path 4: 1-hop graph neighbor expansion via `memory_edges`
    seed_ids = sorted(scores, key=lambda k: scores[k], reverse=True)[:5]
    for s_idx, sid in enumerate(seed_ids):
        edges = store._all(
            "SELECT dst_id, relation, weight FROM memory_edges WHERE src_id=? "
            "UNION ALL SELECT src_id AS dst_id, relation, weight FROM memory_edges WHERE dst_id=?",
            (sid, sid),
        )
        for e in edges[:6]:
            if e["relation"] == "supersedes" and not include_history:
                continue
            nb = store._one("SELECT * FROM memories WHERE id=?", (int(e["dst_id"]),))
            if nb:
                _add(nb, s_idx, f"graph:{e['relation']}", weight=0.45 * float(e.get("weight") or 1.0))

    ordered = sorted(records.values(), key=lambda r: scores[int(r["id"])], reverse=True)[:limit]
    items = []
    for r in ordered:
        mid = int(r["id"])
        items.append({
            **r,
            "rrf_score": round(scores[mid], 5),
            "recall_paths": reasons.get(mid, []),
        })
    return {
        "ok": True,
        "query": q,
        "scope": want_scope or "all",
        "include_history": include_history,
        "engine": f"hybrid-rrf+{fts_res.get('engine', 'like')}",
        "memories": items,
    }


def peer_profile_summary(store, scope: str = "global", max_items: int = 12) -> dict[str, Any]:
    """Build a compact local user-peer profile summary (Honcho-inspired, zero external SaaS)."""
    init_memory_v2_schema(store)
    sc = (scope or "global").strip().lower()
    rows = store._all(
        "SELECT id, category, entity_key, content, importance, confidence, updated_at "
        "FROM memories WHERE status='active' AND (scope=? OR scope='global') "
        "ORDER BY importance DESC, updated_at DESC LIMIT ?",
        (sc, int(max_items * 2)),
    )
    grouped: dict[str, list[dict]] = {}
    for r in rows[:max_items]:
        grouped.setdefault(r["category"], []).append(r)
    return {"ok": True, "scope": sc, "total_facts": len(rows[:max_items]), "by_category": grouped}
