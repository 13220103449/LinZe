"""OpenClaw-compatible persistent Cron & recurring job scheduler (LinZe v3.20.0).

Pure-stdlib implementation inspired by OpenClaw (`~/.openclaw/cron/jobs.json`) & Hermes cron:
- Standard 5-field cron expressions (`min hour dom mon dow`), including `*`, `*/n`, `a-b`,
  `a-b/n`, comma lists, month/weekday names (`JAN-DEC`, `SUN-SAT`), weekday `0`/`7`=Sunday,
  and shortcuts (`@hourly`, `@daily`, `@midnight`, `@weekly`, `@monthly`).
- Three schedule kinds: `cron`, `every` (interval seconds), `at` (one-shot ISO timestamp).
- Timezone-aware calculation via stdlib `zoneinfo` (default `Asia/Shanghai`).
- Persistent SQLite tables `cron_jobs` & `cron_runs` with misfire handling (`skip`/`run_once`),
  duplicate-fire guard, non-blocking execution, and shell approval boundary enforcement.
- Built-in read-only OpenClaw importer (`import_openclaw_cron_jobs`).
"""
from __future__ import annotations

import json
import re
import secrets
import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]

CRON_SCHEMA = """
CREATE TABLE IF NOT EXISTS cron_jobs (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    enabled INTEGER DEFAULT 1,
    schedule_kind TEXT NOT NULL DEFAULT 'cron',   -- cron | every | at
    expr TEXT DEFAULT '',
    every_seconds INTEGER DEFAULT 0,
    at_iso TEXT DEFAULT '',
    tz TEXT DEFAULT 'Asia/Shanghai',
    payload_kind TEXT NOT NULL DEFAULT 'bot_task', -- bot_task | agent_turn | reminder | shell
    target_bot TEXT DEFAULT '',
    payload_text TEXT NOT NULL DEFAULT '',
    timeout_seconds INTEGER DEFAULT 300,
    max_retries INTEGER DEFAULT 1,
    misfire_policy TEXT DEFAULT 'skip',           -- skip | run_once
    last_run_at TEXT DEFAULT '',
    next_run_at TEXT DEFAULT '',
    last_status TEXT DEFAULT '',
    last_error TEXT DEFAULT '',
    run_count INTEGER DEFAULT 0,
    source TEXT DEFAULT 'local',                  -- local | openclaw_import
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cron_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL,
    status TEXT NOT NULL,                         -- running | done | failed | skipped
    started_at TEXT NOT NULL,
    finished_at TEXT DEFAULT '',
    duration_ms INTEGER DEFAULT 0,
    output_preview TEXT DEFAULT '',
    error TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_cron_jobs_due ON cron_jobs(enabled, next_run_at);
CREATE INDEX IF NOT EXISTS idx_cron_runs_job ON cron_runs(job_id, id DESC);
"""

_SHORTCUTS = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}

_MONTH_NAMES = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_DOW_NAMES = {
    "sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6,
}

_ACTIVE_RUNS: set[str] = set()
_ACTIVE_LOCK = threading.Lock()


def init_cron_schema(store) -> None:
    with store._lock:
        store.db.executescript(CRON_SCHEMA)
        store.db.commit()


def _tz(tz_name: str):
    if ZoneInfo is None or not tz_name:
        return None
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return None


def _now_in_tz(tz_name: str = "Asia/Shanghai", ref: datetime | None = None) -> datetime:
    z = _tz(tz_name)
    if ref is not None:
        if z is not None and ref.tzinfo is not None:
            return ref.astimezone(z).replace(tzinfo=None)
        return ref.replace(tzinfo=None)
    if z is not None:
        return datetime.now(z).replace(tzinfo=None)
    return datetime.now().replace(tzinfo=None)


# ------------------------------------------------------------------ Cron parser
def _parse_val(tok: str, lo: int, hi: int, names: dict[str, int] | None = None, is_dow: bool = False) -> int:
    t = tok.strip().lower()
    if names and t in names:
        return names[t]
    v = int(t)
    if is_dow and v == 7:
        return 0
    if v < lo or v > hi:
        raise ValueError(f"cron 值超出范围 [{lo}-{hi}]: {tok}")
    return v


def _parse_field(field: str, lo: int, hi: int, names: dict[str, int] | None = None, is_dow: bool = False) -> set[int]:
    out: set[int] = set()
    for part in field.split(","):
        p = part.strip()
        if not p:
            raise ValueError(f"空 cron 字段: {field}")
        step = 1
        if "/" in p:
            base, step_s = p.split("/", 1)
            step = int(step_s)
            if step <= 0:
                raise ValueError(f"cron 步长必须 > 0: {p}")
            p = base
        if p == "*":
            a, b = lo, hi
        elif "-" in p:
            a_s, b_s = p.split("-", 1)
            a = _parse_val(a_s, lo, hi, names, is_dow=is_dow)
            b = _parse_val(b_s, lo, hi, names, is_dow=is_dow)
            if is_dow and b == 0 and int(b_s) == 7:
                b = 7
            if a > b:
                raise ValueError(f"cron 范围起点大于终点: {part}")
        else:
            val = _parse_val(p, lo, hi, names, is_dow=is_dow)
            out.add(val)
            continue
        for x in range(a, b + 1, step):
            out.add(0 if (is_dow and x == 7) else x)
    if not out:
        raise ValueError(f"无效 cron 字段: {field}")
    return out


def parse_cron(expr: str) -> dict[str, Any]:
    raw = (expr or "").strip()
    if raw.lower() in _SHORTCUTS:
        raw = _SHORTCUTS[raw.lower()]
    parts = raw.split()
    if len(parts) != 5:
        raise ValueError(f"cron 表达式必须是 5 段（分 时 日 月 星期）或 @hourly/@daily/@weekly/@monthly：{expr}")
    mins = _parse_field(parts[0], 0, 59)
    hours = _parse_field(parts[1], 0, 23)
    doms = _parse_field(parts[2], 1, 31)
    mons = _parse_field(parts[3], 1, 12, names=_MONTH_NAMES)
    dows = _parse_field(parts[4], 0, 7, names=_DOW_NAMES, is_dow=True)
    return {
        "expr": raw,
        "mins": mins,
        "hours": hours,
        "doms": doms,
        "mons": mons,
        "dows": dows,
        "dom_any": parts[2] == "*",
        "dow_any": parts[4] == "*",
    }


def _cron_matches(parsed: dict[str, Any], dt: datetime) -> bool:
    if dt.month not in parsed["mons"] or dt.hour not in parsed["hours"] or dt.minute not in parsed["mins"]:
        return False
    # Python weekday(): Mon=0..Sun=6 -> cron dow: Sun=0, Mon=1..Sat=6
    py_cron_dow = (dt.weekday() + 1) % 7
    dom_ok = dt.day in parsed["doms"]
    dow_ok = py_cron_dow in parsed["dows"]
    if parsed["dom_any"] and parsed["dow_any"]:
        return True
    if parsed["dom_any"]:
        return dow_ok
    if parsed["dow_any"]:
        return dom_ok
    # Standard Vixie cron: if both dom and dow restricted, match either
    return dom_ok or dow_ok


def next_cron_time(expr: str, after_dt: datetime) -> datetime:
    parsed = parse_cron(expr)
    cur = after_dt.replace(second=0, microsecond=0) + timedelta(minutes=1)
    limit = cur + timedelta(days=366 * 4)
    while cur <= limit:
        if cur.month not in parsed["mons"]:
            if cur.month == 12:
                cur = cur.replace(year=cur.year + 1, month=1, day=1, hour=0, minute=0)
            else:
                cur = cur.replace(month=cur.month + 1, day=1, hour=0, minute=0)
            continue
        py_dow = (cur.weekday() + 1) % 7
        dom_ok = cur.day in parsed["doms"]
        dow_ok = py_dow in parsed["dows"]
        day_ok = (dom_ok or dow_ok) if (not parsed["dom_any"] and not parsed["dow_any"]) else (
            dom_ok if parsed["dow_any"] else dow_ok
        )
        if not day_ok:
            cur = (cur + timedelta(days=1)).replace(hour=0, minute=0)
            continue
        if cur.hour not in parsed["hours"]:
            cur = (cur + timedelta(hours=1)).replace(minute=0)
            continue
        if cur.minute in parsed["mins"]:
            return cur
        cur += timedelta(minutes=1)
    raise ValueError(f"未来 4 年内未找到匹配时间：{expr}")


def compute_next_run(
    schedule_kind: str,
    expr: str = "",
    every_seconds: int = 0,
    at_iso: str = "",
    after_dt: datetime | None = None,
    tz: str = "Asia/Shanghai",
) -> str:
    base = _now_in_tz(tz, after_dt)
    kind = (schedule_kind or "cron").strip().lower()
    if kind == "cron":
        return next_cron_time(expr, base).strftime("%Y-%m-%dT%H:%M")
    if kind == "every":
        sec = max(60, int(every_seconds or 0))
        return (base.replace(second=0, microsecond=0) + timedelta(seconds=sec)).strftime("%Y-%m-%dT%H:%M")
    if kind == "at":
        raw = (at_iso or "").strip().replace(" ", "T")
        dt = datetime.fromisoformat(raw)
        return dt.strftime("%Y-%m-%dT%H:%M")
    raise ValueError(f"不支持的 schedule_kind：{schedule_kind}")


# ------------------------------------------------------------------ CRUD
def create_cron_job(
    store,
    name: str,
    payload_text: str,
    *,
    schedule_kind: str = "cron",
    expr: str = "",
    every_seconds: int = 0,
    at_iso: str = "",
    tz: str = "Asia/Shanghai",
    payload_kind: str = "bot_task",
    target_bot: str = "",
    enabled: bool = True,
    timeout_seconds: int = 300,
    max_retries: int = 1,
    misfire_policy: str = "skip",
    source: str = "local",
    now: datetime | None = None,
) -> dict[str, Any]:
    init_cron_schema(store)
    nm = (name or "").strip()
    if not nm:
        return {"ok": False, "error": "任务名称不能为空"}
    sk = (schedule_kind or "cron").strip().lower()
    if sk not in ("cron", "every", "at"):
        return {"ok": False, "error": f"无效 schedule_kind: {schedule_kind}"}
    pk = (payload_kind or "bot_task").strip().lower()
    if pk not in ("bot_task", "agent_turn", "reminder", "shell"):
        return {"ok": False, "error": f"无效 payload_kind: {payload_kind}"}
    if sk == "cron":
        try:
            expr = parse_cron(expr)["expr"]
        except ValueError as e:
            return {"ok": False, "error": str(e)}
    elif sk == "every":
        if int(every_seconds or 0) < 60:
            return {"ok": False, "error": "every_seconds 最少 60 秒"}
        every_seconds = int(every_seconds)
    elif sk == "at":
        if not at_iso:
            return {"ok": False, "error": "at 定时必须提供 at_iso"}

    try:
        nxt = compute_next_run(sk, expr=expr, every_seconds=every_seconds, at_iso=at_iso, after_dt=now, tz=tz)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"无法计算下次执行时间：{e}"}

    jid = "cron_" + secrets.token_hex(5)
    ts = _now_in_tz(tz, now).replace(microsecond=0).isoformat()
    store._exec(
        "INSERT INTO cron_jobs("
        "id, name, enabled, schedule_kind, expr, every_seconds, at_iso, tz, "
        "payload_kind, target_bot, payload_text, timeout_seconds, max_retries, "
        "misfire_policy, next_run_at, source, created_at, updated_at"
        ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            jid, nm[:120], int(bool(enabled)), sk, expr, int(every_seconds or 0), at_iso, tz or "Asia/Shanghai",
            pk, (target_bot or "").strip()[:80], (payload_text or "").strip()[:4000],
            max(10, min(3600, int(timeout_seconds or 300))), max(0, min(5, int(max_retries or 1))),
            misfire_policy if misfire_policy in ("skip", "run_once") else "skip",
            nxt, source, ts, ts,
        ),
    )
    return {"ok": True, "job": get_cron_job(store, jid)}


def get_cron_job(store, job_id: str) -> dict | None:
    init_cron_schema(store)
    r = store._one("SELECT * FROM cron_jobs WHERE id=?", (str(job_id),))
    if r:
        r["enabled"] = bool(r.get("enabled"))
    return r


def list_cron_jobs(store, *, enabled_only: bool = False) -> list[dict]:
    init_cron_schema(store)
    where = "WHERE enabled=1" if enabled_only else ""
    rows = store._all(f"SELECT * FROM cron_jobs {where} ORDER BY enabled DESC, next_run_at ASC, name ASC")
    for r in rows:
        r["enabled"] = bool(r.get("enabled"))
    return rows


def update_cron_job(store, job_id: str, **fields) -> dict[str, Any]:
    job = get_cron_job(store, job_id)
    if not job:
        return {"ok": False, "error": "定时任务不存在"}
    allowed = {"name", "enabled", "schedule_kind", "expr", "every_seconds", "at_iso", "tz",
               "payload_kind", "target_bot", "payload_text", "timeout_seconds", "misfire_policy"}
    sets = []
    vals: list[Any] = []
    for k, v in fields.items():
        if k not in allowed or v is None:
            continue
        if k == "enabled":
            v = int(bool(v))
        if k == "expr" and v:
            try:
                v = parse_cron(str(v))["expr"]
            except ValueError as e:
                return {"ok": False, "error": str(e)}
        sets.append(f"{k}=?")
        vals.append(v)
    if not sets:
        return {"ok": True, "job": job}
    merged = {**job, **{k: fields[k] for k in fields if k in allowed and fields[k] is not None}}
    if any(k in fields for k in ("enabled", "schedule_kind", "expr", "every_seconds", "at_iso", "tz")):
        try:
            nxt = compute_next_run(
                str(merged["schedule_kind"]),
                expr=str(merged.get("expr") or ""),
                every_seconds=int(merged.get("every_seconds") or 0),
                at_iso=str(merged.get("at_iso") or ""),
                tz=str(merged.get("tz") or "Asia/Shanghai"),
            )
            sets.append("next_run_at=?")
            vals.append(nxt)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"调度规则无效：{e}"}
    sets.append("updated_at=?")
    vals.append(_now_in_tz(str(merged.get("tz") or "Asia/Shanghai")).replace(microsecond=0).isoformat())
    vals.append(job_id)
    store._exec(f"UPDATE cron_jobs SET {', '.join(sets)} WHERE id=?", tuple(vals))
    return {"ok": True, "job": get_cron_job(store, job_id)}


def delete_cron_job(store, job_id: str) -> bool:
    init_cron_schema(store)
    store._exec("DELETE FROM cron_runs WHERE job_id=?", (str(job_id),))
    return store._exec("DELETE FROM cron_jobs WHERE id=?", (str(job_id),)).rowcount > 0


def list_cron_runs(store, job_id: str = "", limit: int = 40) -> list[dict]:
    init_cron_schema(store)
    if job_id:
        return store._all("SELECT * FROM cron_runs WHERE job_id=? ORDER BY id DESC LIMIT ?", (job_id, int(limit)))
    return store._all("SELECT * FROM cron_runs ORDER BY id DESC LIMIT ?", (int(limit),))


# ------------------------------------------------------------------ Execution
def _execute_job(store, agent, job: dict, *, trigger: str = "cron") -> dict[str, Any]:
    jid = job["id"]
    tz = str(job.get("tz") or "Asia/Shanghai")
    started_dt = _now_in_tz(tz)
    t0 = time.monotonic()
    cur = store._exec(
        "INSERT INTO cron_runs(job_id, status, started_at) VALUES (?,?,?)",
        (jid, "running", started_dt.replace(microsecond=0).isoformat()),
    )
    run_id = cur.lastrowid
    pk = job.get("payload_kind") or "bot_task"
    text = str(job.get("payload_text") or "")
    ok = False
    out = ""
    err = ""
    try:
        if pk == "reminder":
            msg = f"哥，定时任务「{job['name']}」：{text}"
            mid = store.add_message("assistant", msg, proactive=True, meta={"kind": "cron", "job_id": jid})
            ok, out = True, f"message_id={mid}"
        elif pk == "bot_task":
            tb_name = str(job.get("target_bot") or "").strip()
            if not tb_name:
                res = agent.proactive("cron", f"[定时任务·{job['name']}]\n{text}")
                ok = res is not None
                out = (res or {}).get("reply", "") if ok else "agent.proactive 返回空"
            else:
                res = agent.run_worker_bot(tb_name, text, source=trigger)
                ok = bool(res.get("ok")) and res.get("qa_status", "passed") == "passed"
                out = str(res.get("result") or res.get("error") or "")
                if not ok:
                    err = str(res.get("error") or res.get("qa_note") or "bot 执行失败")
        elif pk == "agent_turn":
            res = agent.proactive("cron", f"[定时任务·{job['name']}]\n{text}")
            ok = res is not None
            out = (res or {}).get("reply", "") if ok else "agent.proactive 返回空"
        elif pk == "shell":
            if not agent.cfg.get("allow_shell"):
                err = "allow_shell 未开启，已拒绝执行"
            else:
                from .approval import evaluate
                allowed, risk, reason = evaluate(store, agent.tools.workspace, "run_shell", {"command": text})
                if not allowed:
                    err = f"审批拦截（{risk}）：{reason}"
                else:
                    r = subprocess.run(
                        text, shell=True, cwd=agent.tools.workspace,
                        capture_output=True, text=True,
                        timeout=max(10, min(600, int(job.get("timeout_seconds") or 120))),
                    )
                    out = ((r.stdout or "") + ("\n" + r.stderr if r.stderr else "")).strip()
                    ok = (r.returncode == 0)
                    if not ok:
                        err = f"exit={r.returncode}"
    except Exception as exc:  # noqa: BLE001
        err = f"{type(exc).__name__}: {str(exc)[:300]}"
    dur_ms = int((time.monotonic() - t0) * 1000)
    fin = _now_in_tz(tz).replace(microsecond=0).isoformat()
    status = "done" if ok else "failed"
    store._exec(
        "UPDATE cron_runs SET status=?, finished_at=?, duration_ms=?, output_preview=?, error=? WHERE id=?",
        (status, fin, dur_ms, out[:1200], err[:500], run_id),
    )
    # Keep latest 50 runs per job
    store._exec(
        "DELETE FROM cron_runs WHERE job_id=? AND id NOT IN (SELECT id FROM cron_runs WHERE job_id=? ORDER BY id DESC LIMIT 50)",
        (jid, jid),
    )
    store._exec(
        "UPDATE cron_jobs SET last_run_at=?, last_status=?, last_error=?, run_count=run_count+1, updated_at=? WHERE id=?",
        (fin, status, err[:400], fin, jid),
    )
    return {"ok": ok, "run_id": run_id, "status": status, "duration_ms": dur_ms, "output": out[:1200], "error": err}


def run_cron_job_now(store, agent, job_id: str, *, async_run: bool = False) -> dict[str, Any]:
    job = get_cron_job(store, job_id)
    if not job:
        return {"ok": False, "error": "定时任务不存在"}
    if async_run:
        def _bg():
            try:
                _execute_job(store, agent, job, trigger="manual")
            finally:
                with _ACTIVE_LOCK:
                    _ACTIVE_RUNS.discard(job["id"])
        with _ACTIVE_LOCK:
            if job["id"] in _ACTIVE_RUNS:
                return {"ok": False, "error": "该任务正在执行中"}
            _ACTIVE_RUNS.add(job["id"])
        threading.Thread(target=_bg, daemon=True, name=f"cron-{job['id']}").start()
        return {"ok": True, "queued": True, "job_id": job["id"]}
    return _execute_job(store, agent, job, trigger="manual")


def tick_cron_jobs(store, agent, now: datetime | None = None, *, async_exec: bool = True) -> list[dict]:
    """Check and fire due cron jobs (safe against double-firing within the same slot)."""
    init_cron_schema(store)
    fired: list[dict] = []
    for job in list_cron_jobs(store, enabled_only=True):
        tz = str(job.get("tz") or "Asia/Shanghai")
        local_now = _now_in_tz(tz, now)
        now_key = local_now.strftime("%Y-%m-%dT%H:%M")
        nxt = str(job.get("next_run_at") or "")
        if not nxt or nxt > now_key:
            continue
        # Advance next_run_at BEFORE executing so overlapping ticks never double-fire
        if job["schedule_kind"] == "at":
            store._exec("UPDATE cron_jobs SET enabled=0, next_run_at='', updated_at=? WHERE id=?",
                        (local_now.replace(microsecond=0).isoformat(), job["id"]))
        else:
            try:
                new_nxt = compute_next_run(
                    job["schedule_kind"],
                    expr=str(job.get("expr") or ""),
                    every_seconds=int(job.get("every_seconds") or 0),
                    after_dt=local_now,
                    tz=tz,
                )
            except Exception as exc:  # noqa: BLE001
                store._exec("UPDATE cron_jobs SET last_status='failed', last_error=? WHERE id=?", (str(exc)[:200], job["id"]))
                continue
            store._exec("UPDATE cron_jobs SET next_run_at=?, updated_at=? WHERE id=?",
                        (new_nxt, local_now.replace(microsecond=0).isoformat(), job["id"]))
        # Check misfire skip (> 2h late when misfire_policy=='skip')
        try:
            due_dt = datetime.fromisoformat(nxt)
            if job.get("misfire_policy") == "skip" and (local_now - due_dt) > timedelta(hours=2):
                store._exec(
                    "INSERT INTO cron_runs(job_id, status, started_at, finished_at, error) VALUES (?,?,?,?,?)",
                    (job["id"], "skipped", now_key, now_key, f"错过触发窗口 >2h（原定 {nxt}）"),
                )
                continue
        except ValueError:
            pass

        if async_exec:
            with _ACTIVE_LOCK:
                if job["id"] in _ACTIVE_RUNS:
                    continue
                _ACTIVE_RUNS.add(job["id"])

            def _runner(j=job):
                try:
                    _execute_job(store, agent, j, trigger="cron")
                finally:
                    with _ACTIVE_LOCK:
                        _ACTIVE_RUNS.discard(j["id"])

            threading.Thread(target=_runner, daemon=True, name=f"cron-{job['id']}").start()
            fired.append({"job_id": job["id"], "name": job["name"], "async": True})
        else:
            res = _execute_job(store, agent, job, trigger="cron")
            fired.append({"job_id": job["id"], "name": job["name"], **res})
    return fired


# ------------------------------------------------------------------ OpenClaw Importer
def import_openclaw_cron_jobs(store, path: str | Path | None = None, *, enable_imported: bool = False) -> dict[str, Any]:
    """Read-only importer for OpenClaw `~/.openclaw/cron/jobs.json` (or `.migrated`)."""
    init_cron_schema(store)
    candidates = (
        [Path(path).expanduser()]
        if path else
        [
            Path.home() / ".openclaw/cron/jobs.json",
            Path.home() / ".openclaw/cron/jobs.json.migrated",
        ]
    )
    src = next((p for p in candidates if p.is_file()), None)
    if not src:
        return {"ok": False, "error": "未找到 OpenClaw cron 配置文件（~/.openclaw/cron/jobs.json）"}
    try:
        raw = json.loads(src.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"解析 OpenClaw cron JSON 失败：{exc}"}

    items = raw.get("jobs", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    existing = {(j["name"], j["schedule_kind"], j["expr"], int(j["every_seconds"] or 0)) for j in list_cron_jobs(store)}
    imported, skipped = [], []
    for it in items:
        nm = str(it.get("name") or "").strip()
        pl = it.get("payload") or {}
        msg = str(pl.get("message") or pl.get("text") or "").strip()
        if not nm or msg.startswith("__openclaw_"):
            skipped.append(nm or "(internal)")
            continue
        sch = it.get("schedule") or {}
        kind = str(sch.get("kind") or "cron").lower()
        expr = str(sch.get("expr") or "")
        every_s = max(60, int((sch.get("everyMs") or 0) / 1000)) if kind == "every" else 0
        tz = str(sch.get("tz") or "Asia/Shanghai")
        key = (nm, kind, expr, every_s)
        if key in existing:
            skipped.append(f"{nm} (已存在)")
            continue
        res = create_cron_job(
            store, nm, msg,
            schedule_kind=kind if kind in ("cron", "every", "at") else "cron",
            expr=expr, every_seconds=every_s, tz=tz,
            payload_kind="bot_task",
            target_bot="星巴克" if ("星巴克" in nm or "starbucks" in str(it.get("agentId") or "").lower()) else "",
            enabled=bool(enable_imported and it.get("enabled")),
            timeout_seconds=int(pl.get("timeoutSeconds") or 300),
            source="openclaw_import",
        )
        if res.get("ok"):
            imported.append(nm)
            existing.add(key)
        else:
            skipped.append(f"{nm} ({res.get('error')})")
    return {"ok": True, "source": str(src), "imported": imported, "skipped": skipped}
