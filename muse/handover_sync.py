"""Deep Handover Sync (R19): incremental SHA-256 manifests, SQLite/JSONL metadata, diff preview & rollback."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from .handover import SKIP_NAMES, SKIP_SECRET_PAT, _redact, _summarize_md, init_schema as init_handover_schema
from .journal import add_note

SYNC_SCHEMA = """
CREATE TABLE IF NOT EXISTS handover_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id TEXT NOT NULL,
    manifest_json TEXT NOT NULL,       -- {rel_path: {sha256, kind, size, mtime, title}}
    sessions_json TEXT DEFAULT '{}',   -- read-only counts only (no raw secrets/messages)
    summary_json TEXT DEFAULT '{}',    -- added/modified/removed counts
    rollback_json TEXT DEFAULT '{}',   -- {memory_ids, note_ids, prev_status}
    status TEXT DEFAULT 'applied',     -- preview | applied | rolled_back
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_handover_snap_agent ON handover_snapshots(agent_id, id DESC);
"""


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def init_sync_schema(store) -> None:
    init_handover_schema(store)
    with store._lock:
        store.db.executescript(SYNC_SCHEMA)
        store.db.commit()


def _file_sha256(path: Path, limit_bytes: int = 256 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        h.update(f.read(limit_bytes))
    return h.hexdigest()


def _inspect_history_meta(dirs: list[str]) -> dict[str, Any]:
    """Read-only metadata counts of JSONL / SQLite history files (never reads raw secret values)."""
    jsonl_files = 0
    jsonl_bytes = 0
    sqlite_dbs: list[dict[str, Any]] = []
    for d in dirs:
        root = Path(d).expanduser()
        if not root.is_dir():
            continue
        for p in root.rglob("*"):
            try:
                rel_parts = p.relative_to(root).parts
            except ValueError:
                continue
            if any(part in SKIP_NAMES for part in rel_parts[:-1]) and "sessions" not in rel_parts:
                continue
            if not p.is_file() or SKIP_SECRET_PAT.search(p.name):
                continue
            low = p.name.lower()
            if low.endswith(".jsonl") and "trajectory" not in low:
                jsonl_files += 1
                try:
                    jsonl_bytes += p.stat().st_size
                except OSError:
                    pass
            elif low.endswith((".sqlite", ".sqlite3", ".db")) and len(sqlite_dbs) < 8:
                tables = []
                try:
                    conn = sqlite3.connect(p.as_uri() + "?mode=ro", uri=True, timeout=0.3)
                    try:
                        conn.execute("PRAGMA query_only=ON")
                        tables = [r[0] for r in conn.execute(
                            "SELECT name FROM sqlite_master WHERE type='table' LIMIT 20"
                        ).fetchall()]
                    finally:
                        conn.close()
                except (OSError, sqlite3.Error, ValueError):
                    pass
                sqlite_dbs.append({"name": p.name, "tables": tables})
    return {
        "jsonl_files": jsonl_files,
        "jsonl_kb": round(jsonl_bytes / 1024.0, 1),
        "sqlite_dbs": sqlite_dbs,
    }


def build_agent_manifest(dirs: list[str], *, max_files: int = 200) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Build a secret-safe SHA-256 manifest of skills/docs + session metadata."""
    manifest: dict[str, dict[str, Any]] = {}
    seen = 0
    for d in dirs:
        root = Path(d).expanduser().resolve()
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*.md")):
            if seen >= max_files:
                break
            try:
                rel_parts = p.relative_to(root).parts
            except ValueError:
                continue
            if any(part in SKIP_NAMES for part in rel_parts[:-1]):
                continue
            if not p.is_file() or SKIP_SECRET_PAT.search(p.name):
                continue
            if p.resolve() != p and root not in p.resolve().parents:
                continue
            rel = str(p.relative_to(root))
            key = f"{root.name}/{rel}"
            st = p.stat()
            kind = "skill" if p.name.lower() == "skill.md" else "doc"
            info = _summarize_md(p, rel, 180)
            manifest[key] = {
                "sha256": _file_sha256(p),
                "kind": kind,
                "size": int(st.st_size),
                "mtime": int(st.st_mtime),
                "title": info.get("title") or p.name,
                "summary": info.get("summary") or "",
            }
            seen += 1
    sessions_meta = _inspect_history_meta(dirs)
    return manifest, sessions_meta


def _diff_manifests(prev: dict[str, dict], curr: dict[str, dict]) -> dict[str, list[str]]:
    prev_keys, curr_keys = set(prev), set(curr)
    added = sorted(curr_keys - prev_keys)
    removed = sorted(prev_keys - curr_keys)
    modified = sorted(k for k in (prev_keys & curr_keys) if prev[k].get("sha256") != curr[k].get("sha256"))
    unchanged = sorted(k for k in (prev_keys & curr_keys) if prev[k].get("sha256") == curr[k].get("sha256"))
    return {"added": added, "modified": modified, "removed": removed, "unchanged": unchanged}


def list_handover_snapshots(store, agent_id: str = "", limit: int = 20) -> list[dict]:
    init_sync_schema(store)
    if agent_id:
        rows = store._all(
            "SELECT id, agent_id, sessions_json, summary_json, status, created_at "
            "FROM handover_snapshots WHERE agent_id=? ORDER BY id DESC LIMIT ?",
            (agent_id, int(limit)),
        )
    else:
        rows = store._all(
            "SELECT id, agent_id, sessions_json, summary_json, status, created_at "
            "FROM handover_snapshots ORDER BY id DESC LIMIT ?",
            (int(limit),),
        )
    for r in rows:
        try:
            r["sessions"] = json.loads(r.pop("sessions_json") or "{}")
        except json.JSONDecodeError:
            r["sessions"] = {}
        try:
            r["summary"] = json.loads(r.pop("summary_json") or "{}")
        except json.JSONDecodeError:
            r["summary"] = {}
    return rows


def preview_handover_diff(store, agent_id: str) -> dict[str, Any]:
    """Compute incremental diff against the last applied snapshot without mutating memories/notes."""
    init_sync_schema(store)
    row = store._one("SELECT * FROM handovers WHERE agent_id=?", (agent_id,))
    if not row:
        return {"ok": False, "error": "未找到该 Agent 的探测记录"}
    dirs = json.loads(row.get("found_dirs") or "[]")
    curr, sess = build_agent_manifest(dirs)
    last = store._one(
        "SELECT manifest_json FROM handover_snapshots WHERE agent_id=? AND status='applied' ORDER BY id DESC LIMIT 1",
        (agent_id,),
    )
    prev = json.loads(last["manifest_json"]) if last else {}
    diff = _diff_manifests(prev, curr)
    return {
        "ok": True,
        "agent_id": agent_id,
        "total_items": len(curr),
        "diff": {k: len(v) for k, v in diff.items()},
        "diff_paths": {k: v[:25] for k, v in diff.items()},
        "sessions": sess,
    }


def apply_handover_snapshot(store, agent_id: str, *, dry_run: bool = False) -> dict[str, Any]:
    """Incrementally import only added/modified items and record full rollback metadata."""
    from .memory_v2 import upsert_temporal_fact

    init_sync_schema(store)
    row = store._one("SELECT * FROM handovers WHERE agent_id=?", (agent_id,))
    if not row:
        return {"ok": False, "error": "未找到该 Agent 的探测记录"}
    dirs = json.loads(row.get("found_dirs") or "[]")
    curr, sess = build_agent_manifest(dirs)
    last = store._one(
        "SELECT manifest_json FROM handover_snapshots WHERE agent_id=? AND status='applied' ORDER BY id DESC LIMIT 1",
        (agent_id,),
    )
    prev = json.loads(last["manifest_json"]) if last else {}
    diff = _diff_manifests(prev, curr)
    changed_keys = diff["added"] + diff["modified"]
    summary = {k: len(v) for k, v in diff.items()}

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "agent_id": agent_id,
            "summary": summary,
            "diff_paths": {k: v[:25] for k, v in diff.items()},
            "sessions": sess,
        }

    created_mem_ids: list[int] = []
    created_note_ids: list[int] = []
    if changed_keys:
        lines = [f"# {row['agent_name']} 增量交接快照（已脱敏）", ""]
        lines.append(f"- 新增：{len(diff['added'])} 项，变更：{len(diff['modified'])} 项，移除：{len(diff['removed'])} 项")
        for k in changed_keys[:25]:
            it = curr[k]
            lines.append(f"- **[{it['kind']}] {it['title']}** (`{k}`): {_redact(it['summary'])[:140]}")
        nid = add_note(
            store, "diary", f"[增量交接] {row['agent_name']} (+{len(diff['added'])}/~{len(diff['modified'])})",
            "\n".join(lines)[:4000], summary=f"增量交接快照，{len(changed_keys)} 项变化",
            tags=f"handover_sync,{agent_id}",
        )
        if nid:
            created_note_ids.append(int(nid))
        skill_titles = [curr[k]["title"] for k in changed_keys if curr[k]["kind"] == "skill"][:10]
        fact_txt = (
            f"交接来源「{row['agent_name']}」增量同步：共 {len(curr)} 份文档/技能，"
            f"本次新增 {len(diff['added'])} / 更新 {len(diff['modified'])}，JSONL {sess['jsonl_files']} 个，SQLite {len(sess['sqlite_dbs'])} 个。"
            + (f"涉及技能：{'、'.join(skill_titles)}" if skill_titles else "")
        )
        mres = upsert_temporal_fact(
            store, f"handover:{agent_id}", fact_txt,
            category="fact", scope="global", importance=3,
            source="handover_sync", source_ref=f"handover:{agent_id}",
        )
        if mres.get("ok") and not mres.get("unchanged"):
            created_mem_ids.append(int(mres["id"]))

    rollback_meta = {
        "created_memory_ids": created_mem_ids,
        "created_note_ids": created_note_ids,
        "prev_status": row.get("status") or "detected",
        "prev_note": row.get("handover_note") or "",
    }
    cur = store._exec(
        "INSERT INTO handover_snapshots(agent_id, manifest_json, sessions_json, summary_json, rollback_json, status, created_at) "
        "VALUES (?,?,?,?,?,'applied',?)",
        (
            agent_id, json.dumps(curr, ensure_ascii=False), json.dumps(sess, ensure_ascii=False),
            json.dumps(summary, ensure_ascii=False), json.dumps(rollback_meta, ensure_ascii=False), _now(),
        ),
    )
    snap_id = cur.lastrowid
    return {
        "ok": True,
        "snapshot_id": snap_id,
        "agent_id": agent_id,
        "summary": summary,
        "sessions": sess,
        "created_memory_ids": created_mem_ids,
        "created_note_ids": created_note_ids,
    }


def rollback_handover_snapshot(store, snapshot_id: int) -> dict[str, Any]:
    """Undo a previously applied handover snapshot (soft-deletes created memories/notes & restores prior facts)."""
    init_sync_schema(store)
    snap = store._one("SELECT * FROM handover_snapshots WHERE id=?", (int(snapshot_id),))
    if not snap:
        return {"ok": False, "error": "快照不存在"}
    if snap["status"] == "rolled_back":
        return {"ok": False, "error": "该快照已回滚"}
    rb = json.loads(snap.get("rollback_json") or "{}")
    ts = _now()
    reverted_mems = 0
    touched_keys: set[tuple[str, str]] = set()
    for mid in rb.get("created_memory_ids") or []:
        row = store._one("SELECT supersedes_id, scope, entity_key FROM memories WHERE id=?", (int(mid),))
        store._exec("UPDATE memories SET status='deleted', updated_at=? WHERE id=?", (ts, int(mid)))
        if row and row.get("entity_key"):
            touched_keys.add((str(row.get("scope") or "global"), str(row.get("entity_key") or "")))
        if row and row.get("supersedes_id"):
            store._exec(
                "UPDATE memories SET status='active', valid_until='', updated_at=? WHERE id=? AND status!='deleted'",
                (ts, int(row["supersedes_id"])),
            )
        reverted_mems += 1
    # LZ-10: Guarantee at most ONE active version per (scope, entity_key) even when rolling back a middle snapshot!
    for sc, ek in touched_keys:
        if not ek:
            continue
        actives = store._all(
            "SELECT id, valid_from FROM memories WHERE scope=? AND entity_key=? AND status='active' ORDER BY id DESC",
            (sc, ek),
        )
        now_actives = [r for r in actives if not r.get("valid_from") or str(r["valid_from"]) <= ts]
        if len(now_actives) > 1:
            for dup in now_actives[1:]:
                store._exec(
                    "UPDATE memories SET status='superseded', valid_until=?, updated_at=? WHERE id=?",
                    (ts, ts, int(dup["id"])),
                )
    reverted_notes = 0
    for nid in rb.get("created_note_ids") or []:
        try:
            cur = store._exec("DELETE FROM notes WHERE id=?", (int(nid),))
            reverted_notes += cur.rowcount
        except sqlite3.Error:
            pass
    store._exec("UPDATE handover_snapshots SET status='rolled_back' WHERE id=?", (int(snapshot_id),))
    if rb.get("prev_note"):
        store._exec(
            "UPDATE handovers SET status=?, handover_note=?, updated_at=? WHERE agent_id=?",
            (rb.get("prev_status") or "detected", rb["prev_note"], ts, snap["agent_id"]),
        )
    return {
        "ok": True,
        "snapshot_id": int(snapshot_id),
        "reverted_memories": reverted_mems,
        "reverted_notes": reverted_notes,
    }
