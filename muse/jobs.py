"""Persistent SQLite-backed background task queue for LinZe.

Enables long-running bot tasks and agent handovers to execute asynchronously without
blocking main chat (`agent.lock`), while surviving restarts with crash recovery,
cancel, retry, and completion notifications into the originating conversation.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,              -- bot_task | handover
    title TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'queued',  -- queued | running | done | failed | cancelled
    result TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    conversation_id INTEGER NOT NULL DEFAULT 1,
    bot_id INTEGER,
    bot_name TEXT NOT NULL DEFAULT '',
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 2,
    created_at TEXT NOT NULL,
    started_at TEXT NOT NULL DEFAULT '',
    finished_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_status_id ON jobs(status, id);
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
        d["payload"] = json.loads(d.get("payload_json") or "{}")
    except (TypeError, json.JSONDecodeError):
        d["payload"] = {}
    return d


def enqueue(
    store,
    kind: str,
    title: str,
    payload: dict[str, Any] | None = None,
    conversation_id: int = 1,
    bot_id: int | None = None,
    bot_name: str = "",
    max_attempts: int = 2,
) -> dict:
    init_schema(store)
    ts = _now()
    cur = store._exec(
        """INSERT INTO jobs(kind, title, payload_json, status, conversation_id, bot_id, bot_name,
                            attempts, max_attempts, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,0,?,?,?)""",
        (
            str(kind or "bot_task").strip(),
            str(title or "后台任务").strip()[:160],
            json.dumps(payload or {}, ensure_ascii=False),
            "queued",
            int(conversation_id or 1),
            int(bot_id) if bot_id is not None else None,
            str(bot_name or "")[:60],
            max(1, min(5, int(max_attempts or 2))),
            ts,
            ts,
        ),
    )
    return get_job(store, cur.lastrowid)


def get_job(store, job_id: int) -> dict | None:
    init_schema(store)
    return _hydrate(store._one("SELECT * FROM jobs WHERE id=?", (int(job_id),)))


def list_jobs(store, status: str = "", limit: int = 40) -> list[dict]:
    init_schema(store)
    st = (status or "").strip().lower()
    if st in ("queued", "running", "awaiting_approval", "needs_review", "done", "failed", "cancelled"):
        rows = store._all(
            "SELECT * FROM jobs WHERE status=? ORDER BY id DESC LIMIT ?",
            (st, max(1, min(200, int(limit or 40)))),
        )
    else:
        rows = store._all(
            "SELECT * FROM jobs ORDER BY id DESC LIMIT ?",
            (max(1, min(200, int(limit or 40))),),
        )
    return [_hydrate(r) for r in rows]


def queue_stats(store) -> dict:
    init_schema(store)
    out = {"queued": 0, "running": 0, "awaiting_approval": 0, "needs_review": 0, "done": 0, "failed": 0, "cancelled": 0}
    for r in store._all("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status"):
        if r["status"] in out:
            out[r["status"]] = int(r["n"])
    return out


def cancel_job(store, job_id: int) -> dict:
    init_schema(store)
    cur = store._exec(
        "UPDATE jobs SET status='cancelled', finished_at=?, updated_at=? WHERE id=? AND status='queued'",
        (_now(), _now(), int(job_id)),
    )
    if cur.rowcount == 0:
        job = get_job(store, job_id)
        if not job:
            return {"ok": False, "error": "任务不存在"}
        return {"ok": False, "error": f"当前状态为「{job['status']}」，只能取消排队中的任务"}
    return {"ok": True, "job": get_job(store, job_id)}


def retry_job(store, job_id: int) -> dict:
    init_schema(store)
    cur = store._exec(
        """UPDATE jobs SET status='queued', error='', result='', started_at='', finished_at='',
           attempts=0, updated_at=? WHERE id=? AND status IN ('failed','cancelled','needs_review')""",
        (_now(), int(job_id)),
    )
    if cur.rowcount == 0:
        job = get_job(store, job_id)
        if not job:
            return {"ok": False, "error": "任务不存在"}
        return {"ok": False, "error": f"当前状态为「{job['status']}」，只能重试失败/待质检或已取消的任务"}
    return {"ok": True, "job": get_job(store, job_id)}


def steer_job(store, job_id: int, note: str) -> dict:
    """Append extra steering context to a queued job without cancelling and recreating it."""
    init_schema(store)
    clean_note = (note or "").strip()[:1000]
    if not clean_note:
        return {"ok": False, "error": "补充指令不能为空"}
    job = get_job(store, job_id)
    if not job:
        return {"ok": False, "error": "任务不存在"}
    if job["status"] != "queued":
        return {"ok": False, "error": f"当前状态为「{job['status']}」，只能给排队中的任务补充指令"}
    payload = dict(job.get("payload") or {})
    prev_ctx = str(payload.get("context") or "").strip()
    payload["context"] = (prev_ctx + "\n\n" if prev_ctx else "") + f"[补充指令 {_now()}] {clean_note}"
    store._exec(
        "UPDATE jobs SET payload_json=?, updated_at=? WHERE id=? AND status='queued'",
        (json.dumps(payload, ensure_ascii=False), _now(), int(job_id)),
    )
    return {"ok": True, "job": get_job(store, job_id)}


def recover_interrupted(store) -> dict:
    """Safely handle jobs left in 'running' state after a restart.

    To avoid duplicate side-effect writes, interrupted running jobs are marked 'failed'
    for explicit human review/retry instead of blindly re-executing on startup!
    """
    init_schema(store)
    ts = _now()
    rows = store._all("SELECT id FROM jobs WHERE status='running'")
    for r in rows:
        store._exec(
            "UPDATE jobs SET status='failed', error='服务重启时任务中断（为防止重复写入未自动重跑，请确认后手动重试）', finished_at=?, updated_at=? WHERE id=?",
            (ts, ts, r["id"]),
        )
    return {"requeued": 0, "failed": len(rows)}


def _claim_next(store) -> dict | None:
    """Atomically claim the oldest runnable queued job.

    OpenMausBot v0.1.219 pattern: if a `bot_task` targets a paused bot
    (`enabled == 0`), keep it queued until the bot resumes instead of dropping it.
    """
    with store._lock:
        offset = 0
        batch = 50
        while True:
            rows = store._all(
                "SELECT * FROM jobs WHERE status='queued' ORDER BY id ASC LIMIT ? OFFSET ?",
                (batch, offset),
            )
            if not rows:
                return None
            for row in rows:
                if row.get("kind") == "bot_task":
                    bid = row.get("bot_id")
                    b = store.get_bot(int(bid)) if bid is not None else None
                    if b is None:
                        try:
                            pl = json.loads(row.get("payload_json") or "{}")
                            bname = str(pl.get("bot_name") or row.get("bot_name") or "")
                            if bname:
                                b = store.get_bot_by_name(bname)
                        except Exception:  # noqa: BLE001
                            b = None
                    if b is not None and not b.get("enabled", True):
                        continue  # Wait quietly for bot to resume without blocking later jobs (LZ-08)
                ts = _now()
                cur = store.db.execute(
                    "UPDATE jobs SET status='running', attempts=attempts+1, started_at=?, updated_at=? WHERE id=? AND status='queued'",
                    (ts, ts, row["id"]),
                )
                store.db.commit()
                if cur.rowcount > 0:
                    return get_job(store, row["id"])
            if len(rows) < batch:
                return None
            offset += batch


class JobWorker:
    """Background daemon executing queued jobs without blocking main chat lock."""

    def __init__(self, agent, poll_interval: float = 1.0, notify_chat: bool = True):
        from .keepawake import KeepAwakeGuard
        self.agent = agent
        self.store = agent.store
        self.poll_interval = float(poll_interval)
        self.notify_chat = bool(notify_chat)
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        keep_cfg = bool(((getattr(agent, "cfg", None) or {}).get("server") or {}).get("keep_awake", True))
        self._awake = KeepAwakeGuard(enabled=keep_cfg, linger_sec=60.0)
        init_schema(self.store)

    def start(self) -> dict:
        rec = recover_interrupted(self.store)
        if self._thread and self._thread.is_alive():
            return rec
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="linze-job-worker", daemon=True)
        self._thread.start()
        return rec

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        self._awake.stop()

    def wake(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            job = _claim_next(self.store)
            if not job:
                self._wake.wait(self.poll_interval)
                self._wake.clear()
                continue
            self._awake.acquire()
            try:
                self._execute(job)
            finally:
                self._awake.release()

    def _execute(self, job: dict) -> None:
        jid = int(job["id"])
        kind = job["kind"]
        payload = job.get("payload") or {}
        cid = int(job.get("conversation_id") or 1)
        ok = False
        final_status = "failed"
        result_text = ""
        err_text = ""
        try:
            if kind == "bot_task":
                ref = job["bot_id"] if job.get("bot_id") is not None else (payload.get("bot_name") or job.get("bot_name"))
                task = str(payload.get("task") or job["title"]).strip()
                ctx = str(payload.get("context") or "")
                # Run worker bot WITHOUT holding agent.lock so main chat stays non-blocking!
                wr = self.agent.run_worker_bot(ref, task, context=ctx, source="job",
                                               conversation_id=cid, job_id=jid)
                ok = bool(wr.get("ok"))
                if ok:
                    if wr.get("private_local"):
                        result_text = "[隐私保护] 私密模式 Bot 的原始结果仅在本机查看。"
                    else:
                        result_text = str(wr.get("result") or "")
                    qa = wr.get("qa_status", "passed")
                    if qa == "awaiting_approval":
                        final_status = "awaiting_approval"
                        err_text = str(wr.get("qa_note") or "等待人工批准")
                    elif qa == "needs_review":
                        final_status = "needs_review"
                        err_text = str(wr.get("qa_note") or "未通过主管质检")
                    else:
                        final_status = "done"
                else:
                    err_text = str(wr.get("error") or "执行失败")
            elif kind == "handover":
                from .handover import auto_assign_handover, run_handover_digest, scan_and_register
                aid = str(payload.get("agent_id") or "").strip().lower()
                scan_and_register(self.store)
                dig = run_handover_digest(self.store, aid)
                if not dig.get("ok"):
                    err_text = str(dig.get("error") or "交接摘要失败")
                else:
                    asg = auto_assign_handover(self.store, aid)
                    ok = bool(asg.get("ok"))
                    if ok:
                        final_status = "done"
                        result_text = (
                            f"已完成「{aid}」后台交接：{dig['skills_count']} 份技能、"
                            f"{dig['docs_count']} 份文档，已自动分配给「{asg['bot_name']}」。"
                        )
                    else:
                        err_text = str(asg.get("error") or "自动分配失败")
            else:
                err_text = f"未知任务类型：{kind}"
        except Exception as e:  # noqa: BLE001
            ok = False
            final_status = "failed"
            err_text = f"{type(e).__name__}: {e}"

        ts = _now()
        self.store._exec(
            "UPDATE jobs SET status=?, result=?, error=?, finished_at=?, updated_at=? WHERE id=?",
            (final_status, result_text[:20000], err_text[:4000], ts, ts, jid),
        )
        if final_status == "awaiting_approval":
            # An approval can finish while this job is still running. Reconcile the
            # durable receipt and suppress the stale waiting notification in that case.
            self.store.settle_worker_approvals(wr["task_id"])
            if get_job(self.store, jid)["status"] != "awaiting_approval":
                return
        if self.notify_chat:
            who = job.get("bot_name") or kind
            preview = result_text.strip()
            if len(preview) > 1200:
                preview = preview[:1200] + "\n…（完整结果可在后台任务 #{} 查看）".format(jid)
            if final_status == "done":
                msg = f"✅ 后台任务 #{jid}（{who} · {job['title']}）已完成：\n\n{preview}"
            elif final_status == "awaiting_approval":
                msg = f"⏸ 后台任务 #{jid}（{who} · {job['title']}）等待人工批准：{err_text}\n\n{preview}"
            elif final_status == "needs_review":
                msg = f"⚠️ 后台任务 #{jid}（{who} · {job['title']}）未通过质检（{err_text}）：\n\n{preview}"
            else:
                msg = f"⚠️ 后台任务 #{jid}（{who} · {job['title']}）失败：{err_text[:400]}"
            self.store.add_message(
                "assistant", msg,
                meta={"job_id": jid, "job_status": final_status},
                conversation_id=cid,
            )
