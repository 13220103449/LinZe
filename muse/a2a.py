"""Lightweight A2A (Agent-to-Agent) task handoff & acceptance verification protocol."""
from __future__ import annotations

import json
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS a2a_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_agent TEXT NOT NULL,
    objective TEXT NOT NULL,
    constraints TEXT NOT NULL DEFAULT '',
    acceptance_criteria TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'dispatched', -- dispatched | submitted | accepted | rejected
    artifacts_json TEXT NOT NULL DEFAULT '[]',
    result_summary TEXT NOT NULL DEFAULT '',
    verification_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def init_schema(store) -> None:
    with store._lock:
        store.db.executescript(SCHEMA)
        store.db.commit()


def _hydrate(row: dict | None) -> dict | None:
    if not row:
        return None
    d = dict(row)
    try:
        d["artifacts"] = json.loads(d.get("artifacts_json") or "[]")
    except (TypeError, json.JSONDecodeError):
        d["artifacts"] = []
    return d


def create_task(store, target_agent: str, objective: str,
                constraints: str = "", acceptance_criteria: str = "") -> dict:
    init_schema(store)
    ts = _now()
    cur = store._exec(
        """INSERT INTO a2a_tasks(target_agent, objective, constraints, acceptance_criteria, status, created_at, updated_at)
           VALUES (?,?,?,?,'dispatched',?,?)""",
        (str(target_agent).strip()[:64], str(objective).strip()[:1000],
         str(constraints or "").strip()[:1000], str(acceptance_criteria or "").strip()[:1000], ts, ts),
    )
    return _hydrate(store._one("SELECT * FROM a2a_tasks WHERE id=?", (cur.lastrowid,)))


def submit_result(store, task_id: int, result_summary: str, artifacts: list[str] | None = None) -> dict:
    init_schema(store)
    cur = store._exec(
        "UPDATE a2a_tasks SET status='submitted', result_summary=?, artifacts_json=?, updated_at=? WHERE id=?",
        (str(result_summary or "")[:4000], json.dumps(artifacts or [], ensure_ascii=False), _now(), int(task_id)),
    )
    if cur.rowcount == 0:
        return {"ok": False, "error": "任务不存在"}
    return {"ok": True, "task": _hydrate(store._one("SELECT * FROM a2a_tasks WHERE id=?", (int(task_id),)))}


def verify_task(store, task_id: int, accepted: bool, verification_note: str = "") -> dict:
    init_schema(store)
    st = "accepted" if accepted else "rejected"
    cur = store._exec(
        "UPDATE a2a_tasks SET status=?, verification_note=?, updated_at=? WHERE id=?",
        (st, str(verification_note or "")[:1000], _now(), int(task_id)),
    )
    if cur.rowcount == 0:
        return {"ok": False, "error": "任务不存在"}
    return {"ok": True, "task": _hydrate(store._one("SELECT * FROM a2a_tasks WHERE id=?", (int(task_id),)))}


def list_tasks(store, status: str = "", limit: int = 30) -> list[dict]:
    init_schema(store)
    st = (status or "").strip().lower()
    if st in ("dispatched", "submitted", "accepted", "rejected"):
        rows = store._all("SELECT * FROM a2a_tasks WHERE status=? ORDER BY id DESC LIMIT ?", (st, limit))
    else:
        rows = store._all("SELECT * FROM a2a_tasks ORDER BY id DESC LIMIT ?", (limit,))
    return [_hydrate(r) for r in rows]
