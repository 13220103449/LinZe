"""Mesh HA, Multi-Gateway Registry, Controller Election Lease & Idle-Compute Queue (R20).

Pure-stdlib building blocks:
- `gateways`: multiple gateway endpoints with active probe & priority-ordered failover list returned to workers.
- `controller_leases`: monotonic-epoch leader lease so standby controllers can take over cleanly if leader stalls.
- `idle_jobs`: low-priority background work dispatched ONLY to nodes that are genuinely idle (low CPU, 0 active tasks,
  enough free RAM, and charging if battery-powered).
"""
from __future__ import annotations

import json
import secrets
import time
import urllib.request
from datetime import datetime, timedelta
from typing import Any

from .node_mesh import dispatch_and_wait, init_mesh_schema, list_mesh_nodes

HA_SCHEMA = """
CREATE TABLE IF NOT EXISTS gateways (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    url TEXT NOT NULL UNIQUE,
    region TEXT DEFAULT 'auto',
    role TEXT DEFAULT 'relay',        -- primary | relay | standby
    priority INTEGER DEFAULT 10,
    enabled INTEGER DEFAULT 1,
    healthy INTEGER DEFAULT 1,
    latency_ms INTEGER,
    last_checked TEXT DEFAULT '',
    last_error TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS controller_leases (
    lease_name TEXT PRIMARY KEY,
    holder_id TEXT NOT NULL,
    epoch INTEGER NOT NULL DEFAULT 1,
    priority INTEGER NOT NULL DEFAULT 10,
    lease_until TEXT NOT NULL,
    heartbeat_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS idle_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL UNIQUE,
    action TEXT NOT NULL,
    payload_json TEXT DEFAULT '{}',
    required_caps TEXT DEFAULT '[]',
    max_cpu_pct REAL DEFAULT 35.0,
    min_mem_mb INTEGER DEFAULT 512,
    require_charging INTEGER DEFAULT 1,
    status TEXT DEFAULT 'queued',     -- queued | dispatched | completed | failed | cancelled
    assigned_node_id INTEGER,
    assigned_node_name TEXT DEFAULT '',
    result_json TEXT DEFAULT '{}',
    error TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def _now_dt() -> datetime:
    return datetime.now().replace(microsecond=0)


def _now() -> str:
    return _now_dt().isoformat()


def init_ha_schema(store, default_gateway_url: str = "") -> None:
    init_mesh_schema(store)
    with store._lock:
        store.db.executescript(HA_SCHEMA)
        if default_gateway_url and store._one("SELECT COUNT(*) AS n FROM gateways")["n"] == 0:
            clean = default_gateway_url.strip().rstrip("/")
            store.db.execute(
                "INSERT OR IGNORE INTO gateways(name, url, region, role, priority, enabled, healthy, created_at) "
                "VALUES ('主控默认入口', ?, 'auto', 'primary', 100, 1, 1, ?)",
                (clean, _now()),
            )
        store.db.commit()


# ------------------------------------------------------------------ Multi-Gateway Registry
def add_gateway(store, name: str, url: str, *, region: str = "auto", role: str = "relay", priority: int = 10) -> dict:
    init_ha_schema(store)
    u = (url or "").strip().rstrip("/")
    if not u.startswith(("http://", "https://")):
        return {"ok": False, "error": "Gateway 地址需以 http:// 或 https:// 开头"}
    r = role if role in ("primary", "relay", "standby") else "relay"
    cur = store._exec(
        "INSERT OR REPLACE INTO gateways(name, url, region, role, priority, enabled, healthy, created_at) "
        "VALUES (?,?,?,?,?,1,1,?)",
        ((name or u).strip()[:60], u, (region or "auto")[:20], r, int(priority or 10), _now()),
    )
    return {"ok": True, "id": cur.lastrowid, "gateways": list_gateways(store)}


def delete_gateway(store, gateway_id: int) -> bool:
    init_ha_schema(store)
    return store._exec("DELETE FROM gateways WHERE id=?", (int(gateway_id),)).rowcount > 0


def list_gateways(store) -> list[dict]:
    init_ha_schema(store)
    rows = store._all("SELECT * FROM gateways ORDER BY healthy DESC, priority DESC, id ASC")
    for r in rows:
        r["enabled"] = bool(r.get("enabled"))
        r["healthy"] = bool(r.get("healthy"))
    return rows


def ordered_gateway_urls(store, primary_url: str = "") -> list[str]:
    rows = [g for g in list_gateways(store) if g["enabled"]]
    urls = [g["url"] for g in rows if g["healthy"]] + [g["url"] for g in rows if not g["healthy"]]
    if primary_url:
        p = primary_url.strip().rstrip("/")
        if p and p not in urls:
            urls.insert(0, p)
    return list(dict.fromkeys(urls))


def probe_gateways(store, timeout: float = 3.0) -> list[dict]:
    init_ha_schema(store)
    for g in list_gateways(store):
        target = g["url"].rstrip("/") + "/api/ping"
        t0 = time.monotonic()
        ok, lat, err = False, None, ""
        try:
            with urllib.request.urlopen(urllib.request.Request(target, method="GET"), timeout=timeout) as resp:
                if 200 <= resp.status < 400:
                    ok = True
                    lat = int(round((time.monotonic() - t0) * 1000))
                else:
                    err = f"HTTP {resp.status}"
        except Exception as exc:  # noqa: BLE001
            err = f"{type(exc).__name__}: {str(exc)[:100]}"
        store._exec(
            "UPDATE gateways SET healthy=?, latency_ms=?, last_checked=?, last_error=? WHERE id=?",
            (int(ok), lat, _now(), err, int(g["id"])),
        )
    return list_gateways(store)


# ------------------------------------------------------------------ Controller Lease & Failover Election
def try_acquire_leader(
    store,
    holder_id: str,
    *,
    lease_name: str = "controller_primary",
    priority: int = 10,
    ttl_s: int = 30,
) -> dict[str, Any]:
    """Atomic lease-based leader election with monotonic epoch fencing."""
    init_ha_schema(store)
    hid = (holder_id or "").strip()
    if not hid:
        return {"ok": False, "error": "holder_id 不能为空"}
    now_dt = _now_dt()
    now_s = now_dt.isoformat()
    until_s = (now_dt + timedelta(seconds=max(5, int(ttl_s)))).isoformat()

    with store._lock:
        cur = store._one("SELECT * FROM controller_leases WHERE lease_name=?", (lease_name,))
        if not cur:
            store.db.execute(
                "INSERT INTO controller_leases(lease_name, holder_id, epoch, priority, lease_until, heartbeat_at) "
                "VALUES (?,?,1,?,?,?)",
                (lease_name, hid, int(priority), until_s, now_s),
            )
            store.db.commit()
            return {"ok": True, "is_leader": True, "holder_id": hid, "epoch": 1, "lease_until": until_s, "took_over": False}
        if cur["holder_id"] == hid:
            store.db.execute(
                "UPDATE controller_leases SET priority=?, lease_until=?, heartbeat_at=? WHERE lease_name=? AND holder_id=?",
                (int(priority), until_s, now_s, lease_name, hid),
            )
            store.db.commit()
            return {"ok": True, "is_leader": True, "holder_id": hid, "epoch": int(cur["epoch"]), "lease_until": until_s, "renewed": True}
        expired = (cur.get("lease_until") or "") < now_s
        if expired:
            new_epoch = int(cur["epoch"]) + 1
            store.db.execute(
                "UPDATE controller_leases SET holder_id=?, epoch=?, priority=?, lease_until=?, heartbeat_at=? "
                "WHERE lease_name=?",
                (hid, new_epoch, int(priority), until_s, now_s, lease_name),
            )
            store.db.commit()
            return {
                "ok": True, "is_leader": True, "holder_id": hid, "epoch": new_epoch,
                "lease_until": until_s, "took_over": True, "previous_holder": cur["holder_id"],
            }
        return {
            "ok": True, "is_leader": False, "holder_id": cur["holder_id"],
            "epoch": int(cur["epoch"]), "lease_until": cur["lease_until"], "took_over": False,
        }


def release_leader(store, holder_id: str, lease_name: str = "controller_primary") -> bool:
    init_ha_schema(store)
    return store._exec(
        "DELETE FROM controller_leases WHERE lease_name=? AND holder_id=?",
        (lease_name, holder_id),
    ).rowcount > 0


def current_leader(store, lease_name: str = "controller_primary") -> dict | None:
    init_ha_schema(store)
    row = store._one("SELECT * FROM controller_leases WHERE lease_name=?", (lease_name,))
    if not row:
        return None
    row["expired"] = (row.get("lease_until") or "") < _now()
    return row


# ------------------------------------------------------------------ Idle-Compute Scheduler
def enqueue_idle_job(
    store,
    action: str,
    payload: dict[str, Any] | None = None,
    *,
    required_caps: list[str] | None = None,
    max_cpu_pct: float = 35.0,
    min_mem_mb: int = 512,
    require_charging: bool = True,
) -> dict[str, Any]:
    init_ha_schema(store)
    jid = "idle_" + secrets.token_hex(6)
    ts = _now()
    store._exec(
        "INSERT INTO idle_jobs(job_id, action, payload_json, required_caps, max_cpu_pct, min_mem_mb, "
        "require_charging, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,'queued',?,?)",
        (
            jid, action, json.dumps(payload or {}, ensure_ascii=False),
            json.dumps([str(c).lower() for c in (required_caps or [])], ensure_ascii=False),
            float(max_cpu_pct), int(min_mem_mb), int(bool(require_charging)), ts, ts,
        ),
    )
    return {"ok": True, "job_id": jid, "status": "queued"}


def find_idle_node(
    store,
    *,
    required_caps: list[str] | None = None,
    max_cpu_pct: float = 35.0,
    min_mem_mb: int = 512,
    require_charging: bool = True,
) -> dict | None:
    """Select an online, unpaused node that is genuinely idle (0 running tasks, low CPU, enough RAM, charging if battery)."""
    req = {str(c).lower() for c in (required_caps or []) if str(c).strip()}
    cands = []
    for n in list_mesh_nodes(store):
        if not n["enabled"] or n["paused"] or not n["online"]:
            continue
        if int(n.get("running_tasks") or 0) > 0:
            continue
        cpu = float(n.get("cpu_pct") or 0.0)
        if cpu > max_cpu_pct:
            continue
        if int(n.get("mem_avail_mb") or 0) < int(min_mem_mb):
            continue
        # Respect battery constraint on phones/laptops reporting battery_pct
        if require_charging and n.get("battery_pct") is not None and not n.get("charging"):
            continue
        caps = {str(c).lower() for c in (n.get("verified_caps") or n.get("capabilities") or [])}
        if req and not req.issubset(caps):
            continue
        cands.append((cpu, -int(n.get("mem_avail_mb") or 0), n))
    if not cands:
        return None
    cands.sort(key=lambda x: (x[0], x[1]))
    return cands[0][2]


def run_idle_tick(store, *, max_jobs: int = 3, timeout_s: float = 20.0) -> dict[str, Any]:
    init_ha_schema(store)
    queued = store._all("SELECT * FROM idle_jobs WHERE status='queued' ORDER BY id ASC LIMIT ?", (int(max_jobs),))
    dispatched = []
    skipped = 0
    for j in queued:
        caps = json.loads(j.get("required_caps") or "[]")
        node = find_idle_node(
            store,
            required_caps=caps,
            max_cpu_pct=float(j.get("max_cpu_pct") or 35.0),
            min_mem_mb=int(j.get("min_mem_mb") or 512),
            require_charging=bool(j.get("require_charging")),
        )
        if not node:
            skipped += 1
            continue
        store._exec(
            "UPDATE idle_jobs SET status='dispatched', assigned_node_id=?, assigned_node_name=?, updated_at=? WHERE job_id=?",
            (int(node["id"]), node["name"], _now(), j["job_id"]),
        )
        res = dispatch_and_wait(
            store, j["action"], json.loads(j.get("payload_json") or "{}"),
            require_node_id=int(node["id"]), timeout_s=timeout_s,
        )
        st = "completed" if res.get("ok") else "failed"
        store._exec(
            "UPDATE idle_jobs SET status=?, result_json=?, error=?, updated_at=? WHERE job_id=?",
            (st, json.dumps(res.get("result") or {}, ensure_ascii=False), str(res.get("error") or "")[:300], _now(), j["job_id"]),
        )
        dispatched.append({"job_id": j["job_id"], "node": node["name"], "status": st})
    return {"ok": True, "dispatched": dispatched, "skipped_busy": skipped}


def list_idle_jobs(store, limit: int = 30) -> list[dict]:
    init_ha_schema(store)
    return store._all("SELECT * FROM idle_jobs ORDER BY id DESC LIMIT ?", (int(limit),))


def ha_status(store) -> dict[str, Any]:
    init_ha_schema(store)
    return {
        "ok": True,
        "gateways": list_gateways(store),
        "leader": current_leader(store),
        "idle_jobs": list_idle_jobs(store, 20),
    }
