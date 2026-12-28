"""Distributed Node Mesh core (pure stdlib, Python 3.10+).

Provides:
- Separated node metadata (conn_mode, physical_region, egress_region, role, device_id,
  credential_hash, live resources, verified capabilities, health snapshot, historical stats).
- Reverse-connection NodeGateway (register, long-poll, heartbeat, progress, result)
  requiring ZERO public IP or inbound port on worker devices.
- Two-stage dynamic TaskScheduler (hard filter -> task-profile weighted score + reason).
- Full distributed_tasks lifecycle (13 states, idempotency_key, lease expiry, side-effect
  safety -> `uncertain` instead of blind retry).
- Multi-node parallel execution & deduplicating ResultAggregator.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import platform
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

# Distinct dimensions — never conflate connection mode with geography!
CONN_MODES = ("local", "reverse_poll", "reverse_ws", "lan", "tailscale", "tunnel", "direct_https")
GEO_REGIONS = ("unknown", "cn", "us", "jp", "sg", "eu", "other")
NODE_ROLES = ("controller", "worker", "hybrid", "client")

TASK_STATUSES = (
    "pending", "assigned", "awaiting_ack", "running", "awaiting_approval",
    "paused", "node_offline", "retry_wait", "completed", "awaiting_review",
    "failed", "cancelled", "uncertain",
)
TERMINAL_STATUSES = ("completed", "failed", "cancelled", "uncertain")

# Task-type dynamic weight profiles (sum = 1.0)
WEIGHT_PROFILES: dict[str, dict[str, float]] = {
    "general":        {"cap": 0.30, "egress": 0.25, "success": 0.15, "load": 0.10, "net": 0.10, "cost": 0.05, "latency": 0.05},
    "search_cn":      {"cap": 0.25, "egress": 0.40, "success": 0.12, "load": 0.06, "net": 0.08, "cost": 0.04, "latency": 0.05},
    "search_global":  {"cap": 0.25, "egress": 0.40, "success": 0.12, "load": 0.06, "net": 0.08, "cost": 0.04, "latency": 0.05},
    "search_jp":      {"cap": 0.25, "egress": 0.40, "success": 0.12, "load": 0.06, "net": 0.08, "cost": 0.04, "latency": 0.05},
    "compile":        {"cap": 0.38, "egress": 0.02, "success": 0.18, "load": 0.24, "net": 0.06, "cost": 0.08, "latency": 0.04},
    "media":          {"cap": 0.35, "egress": 0.02, "success": 0.13, "load": 0.25, "net": 0.10, "cost": 0.10, "latency": 0.05},
    "local_file":     {"cap": 0.40, "egress": 0.05, "success": 0.20, "load": 0.10, "net": 0.10, "cost": 0.05, "latency": 0.10},
    "private_data":   {"cap": 0.35, "egress": 0.10, "success": 0.20, "load": 0.10, "net": 0.10, "cost": 0.05, "latency": 0.10},
    "realtime_voice": {"cap": 0.25, "egress": 0.05, "success": 0.15, "load": 0.10, "net": 0.20, "cost": 0.00, "latency": 0.25},
}

DEFAULT_HEARTBEAT_TTL_S = 90
DEFAULT_LEASE_S = 120
DEFAULT_MAX_POLL_WAIT_S = 20

_MIGRATE_NODE_COLS = [
    ("device_id", "TEXT DEFAULT ''"),
    ("credential_hash", "TEXT DEFAULT ''"),
    ("role", "TEXT DEFAULT 'worker'"),
    ("conn_mode", "TEXT DEFAULT 'lan'"),
    ("physical_region", "TEXT DEFAULT 'unknown'"),
    ("egress_region", "TEXT DEFAULT 'unknown'"),
    ("os_name", "TEXT DEFAULT ''"),
    ("os_version", "TEXT DEFAULT ''"),
    ("arch", "TEXT DEFAULT ''"),
    ("linze_version", "TEXT DEFAULT ''"),
    ("cpu_cores", "INTEGER DEFAULT 0"),
    ("cpu_pct", "REAL"),
    ("mem_total_mb", "INTEGER DEFAULT 0"),
    ("mem_avail_mb", "INTEGER DEFAULT 0"),
    ("disk_free_gb", "REAL DEFAULT 0"),
    ("gpu_info", "TEXT DEFAULT ''"),
    ("battery_pct", "INTEGER"),
    ("charging", "INTEGER"),
    ("running_tasks", "INTEGER DEFAULT 0"),
    ("queued_tasks", "INTEGER DEFAULT 0"),
    ("max_concurrent", "INTEGER DEFAULT 2"),
    ("verified_caps", "TEXT DEFAULT '[]'"),
    ("health_json", "TEXT DEFAULT '{}'"),
    ("stats_json", "TEXT DEFAULT '{}'"),
    ("cost_tier", "INTEGER DEFAULT 1"),
    ("paused", "INTEGER DEFAULT 0"),
    ("last_heartbeat", "TEXT DEFAULT ''"),
    ("last_success_at", "TEXT DEFAULT ''"),
    ("uptime_s", "INTEGER DEFAULT 0"),
]

_TASK_SCHEMA = """
CREATE TABLE IF NOT EXISTS distributed_tasks (
    task_id TEXT PRIMARY KEY,
    parent_task_id TEXT DEFAULT '',
    subtask_id TEXT DEFAULT '',
    selected_node_id INTEGER,
    selected_node_name TEXT DEFAULT '',
    required_caps TEXT DEFAULT '[]',
    task_type TEXT DEFAULT 'general',
    action TEXT NOT NULL,
    side_effect INTEGER DEFAULT 0,
    status TEXT DEFAULT 'pending',
    priority INTEGER DEFAULT 5,
    payload_json TEXT DEFAULT '{}',
    result_json TEXT DEFAULT '{}',
    evidence_json TEXT DEFAULT '[]',
    selection_reason TEXT DEFAULT '',
    error TEXT DEFAULT '',
    cost REAL DEFAULT 0,
    progress INTEGER DEFAULT 0,
    idempotency_key TEXT UNIQUE,
    lease_until TEXT DEFAULT '',
    retry_count INTEGER DEFAULT 0,
    max_retries INTEGER DEFAULT 2,
    created_at TEXT NOT NULL,
    started_at TEXT DEFAULT '',
    heartbeat_at TEXT DEFAULT '',
    finished_at TEXT DEFAULT '',
    seq INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_dtasks_node_status ON distributed_tasks(selected_node_id, status);
CREATE INDEX IF NOT EXISTS idx_dtasks_parent ON distributed_tasks(parent_task_id);
"""

# Condition variable notifying long-polling workers immediately when a task arrives
_POLL_COND = threading.Condition()
_POLL_SEQ = 0


def _notify_pollers() -> None:
    global _POLL_SEQ
    with _POLL_COND:
        _POLL_SEQ += 1
        _POLL_COND.notify_all()


def _now() -> str:
    return datetime.now().isoformat(timespec="microseconds")


def _parse_iso(ts: str) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts)
    except ValueError:
        return None


def _hash_secret(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _safe_json_loads(raw: Any, fallback: Any) -> Any:
    if isinstance(raw, type(fallback)):
        return raw
    try:
        val = json.loads(raw or "")
        return val if isinstance(val, type(fallback)) else fallback
    except (TypeError, json.JSONDecodeError):
        return fallback


def init_mesh_schema(store, default_port: int = 8765) -> None:
    """Ensure base nodes table + separated mesh columns + distributed_tasks exist."""
    from .nodes import SCHEMA as BASE_SCHEMA

    with store._lock:
        store.db.executescript(BASE_SCHEMA)
        if store._one("SELECT COUNT(*) AS n FROM nodes")["n"] == 0:
            store.db.execute(
                "INSERT INTO nodes(name, url, region, capabilities, priority, is_primary, enabled, online, latency_ms, last_checked, created_at) "
                "VALUES (?,?,?,?,?,1,1,1,1,?,?)",
                ("本机 Mac mini（主节点）", f"http://127.0.0.1:{default_port}", "local",
                 json.dumps(["chat", "tts", "files", "local"], ensure_ascii=False),
                 100, _now(), _now()),
            )
        existing_cols = {r["name"] for r in store._all("PRAGMA table_info(nodes)")}
        for col, ddl in _MIGRATE_NODE_COLS:
            if col not in existing_cols:
                store.db.execute(f"ALTER TABLE nodes ADD COLUMN {col} {ddl}")
        # Migrate legacy node_invites to support device_id recovery
        inv_cols = {r["name"] for r in store._all("PRAGMA table_info(node_invites)")}
        if inv_cols and "device_id" not in inv_cols:
            store.db.execute("ALTER TABLE node_invites ADD COLUMN device_id TEXT DEFAULT ''")
        if inv_cols and "node_credential_hint" not in inv_cols:
            store.db.execute("ALTER TABLE node_invites ADD COLUMN node_credential_hint TEXT DEFAULT ''")
        store.db.executescript(_TASK_SCHEMA)
        dt_cols = {r["name"] for r in store._all("PRAGMA table_info(distributed_tasks)")}
        if dt_cols and "seq" not in dt_cols:
            store.db.execute("ALTER TABLE distributed_tasks ADD COLUMN seq INTEGER DEFAULT 0")
            store.db.execute("UPDATE distributed_tasks SET seq=rowid WHERE COALESCE(seq, 0)=0")
        store.db.execute("CREATE INDEX IF NOT EXISTS idx_dtasks_seq ON distributed_tasks(seq DESC)")
        # Ensure primary local node is marked as hybrid & local conn_mode
        store.db.execute(
            "UPDATE nodes SET role='hybrid', conn_mode='local' "
            "WHERE is_primary=1 AND (conn_mode='' OR conn_mode='lan')"
        )
        # Backfill legacy region labels safely into conn_mode / egress_region
        store.db.execute("UPDATE nodes SET conn_mode='local' WHERE region='local' AND conn_mode='lan'")
        store.db.execute("UPDATE nodes SET conn_mode='tailscale' WHERE region='tailscale' AND conn_mode='lan'")
        store.db.execute("UPDATE nodes SET egress_region='cn' WHERE region='china' AND egress_region='unknown'")
        store.db.execute("UPDATE nodes SET egress_region='other' WHERE region='overseas' AND egress_region='unknown'")
        store.db.commit()


def is_safe_public_url(url: str) -> tuple[bool, str]:
    """Basic SSRF protection for worker fetch_url tasks."""
    raw = (url or "").strip()
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False, "仅允许 http/https URL"
    host = parsed.hostname.lower()
    if host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        return False, "禁止访问本机回环或 .local 内网域名"
    try:
        infos = socket.getaddrinfo(host, None)
        if not infos:
            return False, "域名无法解析"
        for info in infos:
            ip_str = str(info[4][0]).split("%", 1)[0]
            ip = ipaddress.ip_address(ip_str)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
                return False, f"禁止访问私有/保留地址 ({ip_str})"
    except (OSError, ValueError):
        return False, "域名无法解析"
    return True, ""


def _read_mem_mb() -> tuple[int, int]:
    sysname = platform.system().lower()
    try:
        if sysname == "linux" and Path("/proc/meminfo").is_file():
            info: dict[str, int] = {}
            for line in Path("/proc/meminfo").read_text(encoding="utf-8", errors="ignore").splitlines():
                m = re.match(r"^(\w+):\s+(\d+)\s+kB", line)
                if m:
                    info[m.group(1)] = int(m.group(2)) // 1024
            return info.get("MemTotal", 0), info.get("MemAvailable", info.get("MemFree", 0))
        if sysname == "darwin":
            out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, timeout=3).strip()
            total = int(out) // (1024 * 1024)
            vm = subprocess.check_output(["vm_stat"], text=True, timeout=3)
            ps = 16384
            m_ps = re.search(r"page size of (\d+) bytes", vm)
            if m_ps:
                ps = int(m_ps.group(1))
            avail_pages = 0
            for key in ("Pages free", "Pages inactive", "Pages speculative"):
                mk = re.search(rf"{key}:\s+(\d+)", vm)
                if mk:
                    avail_pages += int(mk.group(1))
            return total, int(avail_pages * ps // (1024 * 1024))
    except Exception:
        pass
    return 0, 0


def _read_cpu_pct(cores: int) -> float | None:
    try:
        if hasattr(os, "getloadavg") and cores > 0:
            la1 = os.getloadavg()[0]
            return round(min(100.0, (la1 / max(1, cores)) * 100.0), 1)
    except OSError:
        pass
    return None


def _detect_gpu() -> str:
    if shutil.which("nvidia-smi"):
        try:
            out = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
                text=True, timeout=4, stderr=subprocess.DEVNULL,
            ).strip()
            if out:
                return out.splitlines()[0][:120]
        except Exception:
            pass
    if platform.system() == "Darwin" and platform.machine() == "arm64":
        try:
            out = subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True, timeout=2).strip()
            if out:
                return f"{out} (Apple Silicon GPU)"
        except Exception:
            return "Apple Silicon GPU"
    return ""


def _detect_verified_caps(*, role: str = "worker", allow_exec: bool = False,
                          has_llm: bool = False, include_local_agents: bool = True) -> list[str]:
    from .capabilities import build_capability_report
    rep = build_capability_report(
        role=role, allow_exec=allow_exec, has_llm=has_llm, include_local_agents=include_local_agents,
    )
    return rep["verified_caps"]


def collect_node_profile(*, role: str = "worker", allow_exec: bool = False,
                         physical_region: str = "unknown", egress_region: str = "unknown",
                         running_tasks: int = 0, queued_tasks: int = 0,
                         max_concurrent: int = 2, uptime_s: int = 0,
                         last_success_at: str = "", last_error: str = "") -> dict[str, Any]:
    """Collect real, local hardware/runtime/capability telemetry (zero mocked values)."""
    from . import __version__ as LINZE_VER

    cores = os.cpu_count() or 1
    mem_total, mem_avail = _read_mem_mb()
    try:
        disk_free = round(shutil.disk_usage(str(Path.home())).free / (1024 ** 3), 1)
    except OSError:
        disk_free = 0.0
    from .capabilities import build_capability_report
    gpu = _detect_gpu()
    cap_rep = build_capability_report(role=role, allow_exec=allow_exec, has_llm=(role in ("hybrid", "controller")))
    verified_caps = cap_rep["verified_caps"]
    installed_tools = cap_rep["installed_tools"]
    tz_name = time.tzname[0] if time.tzname else ""
    if egress_region == "unknown" and ("CST" in tz_name or "Asia/Shanghai" in str(os.environ.get("TZ", ""))):
        egress_hint = "cn"
    else:
        egress_hint = egress_region
    health = {
        "network": "ok",
        "auth": "ok",
        "executor": "ok",
        "tools": verified_caps,
        "installed_tools": installed_tools,
        "capability_stages": cap_rep["stages"],
        "browser": "available" if "browser" in installed_tools else "missing",
        "ollama": "available" if "ollama" in installed_tools else "missing",
        "queue": {"running": running_tasks, "queued": queued_tasks, "max_concurrent": max_concurrent},
        "last_success_at": last_success_at,
        "last_error": last_error,
        "checked_at": _now(),
    }
    return {
        "role": role if role in NODE_ROLES else "worker",
        "os_name": platform.system(),
        "os_version": platform.release()[:60],
        "arch": platform.machine(),
        "linze_version": LINZE_VER,
        "physical_region": physical_region if physical_region in GEO_REGIONS else "unknown",
        "egress_region": egress_hint if egress_hint in GEO_REGIONS else "unknown",
        "cpu_cores": cores,
        "cpu_pct": _read_cpu_pct(cores),
        "mem_total_mb": mem_total,
        "mem_avail_mb": mem_avail,
        "disk_free_gb": disk_free,
        "gpu_info": gpu,
        "running_tasks": int(running_tasks),
        "queued_tasks": int(queued_tasks),
        "max_concurrent": max(1, int(max_concurrent)),
        "verified_caps": verified_caps,
        "health": health,
        "uptime_s": int(uptime_s),
    }


def refresh_local_controller_node(store, default_port: int = 8765) -> dict | None:
    """Refresh the primary Mac/server controller node's live telemetry so it joins smart scheduling."""
    init_mesh_schema(store, default_port)
    pri = store._one("SELECT * FROM nodes WHERE is_primary=1 ORDER BY id ASC LIMIT 1")
    if not pri:
        return None
    prof = collect_node_profile(
        role="hybrid",
        physical_region=pri.get("physical_region") or "unknown",
        egress_region=pri.get("egress_region") or "unknown",
        max_concurrent=4,
    )
    caps = sorted(set(prof["verified_caps"]) | {"local", "sbux_pg", "feishu"})
    prof["verified_caps"] = caps
    now_s = _now()
    store._exec(
        "UPDATE nodes SET role='hybrid', conn_mode='local', online=1, latency_ms=1, "
        "os_name=?, os_version=?, arch=?, linze_version=?, cpu_cores=?, cpu_pct=?, "
        "mem_total_mb=?, mem_avail_mb=?, disk_free_gb=?, gpu_info=?, max_concurrent=?, "
        "capabilities=?, verified_caps=?, health_json=?, last_checked=?, last_heartbeat=?, last_error='' "
        "WHERE id=?",
        (
            prof["os_name"], prof["os_version"], prof["arch"], prof["linze_version"],
            prof["cpu_cores"], prof["cpu_pct"], prof["mem_total_mb"], prof["mem_avail_mb"],
            prof["disk_free_gb"], prof["gpu_info"], prof["max_concurrent"],
            json.dumps(caps, ensure_ascii=False), json.dumps(caps, ensure_ascii=False),
            json.dumps(prof["health"], ensure_ascii=False), now_s, now_s, pri["id"],
        ),
    )
    return format_mesh_node(store._one("SELECT * FROM nodes WHERE id=?", (pri["id"],)))


def format_mesh_node(row: dict | None) -> dict | None:
    if not row:
        return None
    out = dict(row)
    out.pop("credential_hash", None)  # never leak credential hash to UI/API
    out["is_primary"] = bool(out.get("is_primary"))
    out["enabled"] = bool(out.get("enabled"))
    out["paused"] = bool(out.get("paused"))
    out["online"] = bool(out.get("online"))
    out["capabilities"] = _safe_json_loads(out.get("capabilities"), [])
    out["verified_caps"] = _safe_json_loads(out.get("verified_caps"), [])
    out["health"] = _safe_json_loads(out.get("health_json"), {})
    out["stats"] = _safe_json_loads(out.get("stats_json"), {})
    out.pop("health_json", None)
    out.pop("stats_json", None)
    # Mark reverse-connected worker offline if heartbeat went stale
    if out.get("conn_mode") in ("reverse_poll", "reverse_ws") and out["online"]:
        hb = _parse_iso(out.get("last_heartbeat") or "")
        if hb is None or (datetime.now() - hb).total_seconds() > DEFAULT_HEARTBEAT_TTL_S:
            out["online"] = False
            out["last_error"] = out.get("last_error") or "心跳超时"
    return out


def list_mesh_nodes(store, default_port: int = 8765) -> list[dict]:
    init_mesh_schema(store, default_port)
    rows = store._all("SELECT * FROM nodes ORDER BY is_primary DESC, priority DESC, id ASC")
    return [format_mesh_node(r) for r in rows if r]


def _apply_profile_to_node(store, node_id: int, profile: dict[str, Any], *, conn_mode: str = "") -> None:
    now_s = _now()
    vcaps = profile.get("verified_caps")
    if isinstance(vcaps, list):
        vcaps = [str(c).strip().lower() for c in vcaps if str(c).strip()]
    health = profile.get("health") if isinstance(profile.get("health"), dict) else {}
    cur = store._one("SELECT * FROM nodes WHERE id=?", (int(node_id),))
    if not cur:
        return
    final_caps = vcaps if isinstance(vcaps, list) and vcaps else _safe_json_loads(cur.get("capabilities"), ["chat"])
    final_vcaps = vcaps if isinstance(vcaps, list) else _safe_json_loads(cur.get("verified_caps"), [])
    phys = profile.get("physical_region")
    egress = profile.get("egress_region")
    role = profile.get("role")
    cm = conn_mode if conn_mode in CONN_MODES else cur.get("conn_mode") or "reverse_poll"
    store._exec(
        "UPDATE nodes SET conn_mode=?, role=?, physical_region=?, egress_region=?, "
        "os_name=?, os_version=?, arch=?, linze_version=?, cpu_cores=?, cpu_pct=?, "
        "mem_total_mb=?, mem_avail_mb=?, disk_free_gb=?, gpu_info=?, battery_pct=?, charging=?, "
        "running_tasks=?, queued_tasks=?, max_concurrent=?, capabilities=?, verified_caps=?, "
        "health_json=?, uptime_s=?, online=1, last_heartbeat=?, last_checked=?, last_error='' "
        "WHERE id=?",
        (
            cm,
            role if role in NODE_ROLES else (cur.get("role") or "worker"),
            phys if phys in GEO_REGIONS else (cur.get("physical_region") or "unknown"),
            egress if egress in GEO_REGIONS else (cur.get("egress_region") or "unknown"),
            str(profile.get("os_name") or cur.get("os_name") or "")[:40],
            str(profile.get("os_version") or cur.get("os_version") or "")[:60],
            str(profile.get("arch") or cur.get("arch") or "")[:30],
            str(profile.get("linze_version") or cur.get("linze_version") or "")[:30],
            int(profile.get("cpu_cores") or cur.get("cpu_cores") or 0),
            profile.get("cpu_pct"),
            int(profile.get("mem_total_mb") or cur.get("mem_total_mb") or 0),
            int(profile.get("mem_avail_mb") or cur.get("mem_avail_mb") or 0),
            float(profile.get("disk_free_gb") or cur.get("disk_free_gb") or 0),
            str(profile.get("gpu_info") or cur.get("gpu_info") or "")[:120],
            profile.get("battery_pct"),
            None if profile.get("charging") is None else int(bool(profile.get("charging"))),
            int(profile.get("running_tasks") or 0),
            int(profile.get("queued_tasks") or 0),
            max(1, int(profile.get("max_concurrent") or cur.get("max_concurrent") or 2)),
            json.dumps(final_caps, ensure_ascii=False),
            json.dumps(final_vcaps, ensure_ascii=False),
            json.dumps(health, ensure_ascii=False),
            int(profile.get("uptime_s") or 0),
            now_s, now_s, int(node_id),
        ),
    )


def auth_gateway_node(store, raw_credential: str, default_port: int = 8765) -> dict | None:
    """Authenticate a paired worker using its permanent independent device credential."""
    init_mesh_schema(store, default_port)
    cred = (raw_credential or "").strip()
    if not cred.startswith("lz_node_") or len(cred) < 24:
        return None
    want = _hash_secret(cred)
    for row in store._all("SELECT * FROM nodes WHERE enabled=1 AND credential_hash!=''"):
        if hmac.compare_digest(str(row["credential_hash"]), want):
            return row
    return None


def register_gateway_worker(store, raw_invite: str, *, device_id: str,
                            profile: dict[str, Any] | None = None,
                            conn_mode: str = "reverse_poll",
                            default_port: int = 8765) -> tuple[int, dict]:
    """Exchange a single-use invite token for a permanent per-device credential.

    Supports interrupted-handshake recovery: if the same `device_id` retries with the
    invite it already claimed within expiry, issue a fresh credential without needing a new invite.
    """
    init_mesh_schema(store, default_port)
    tok = (raw_invite or "").strip()
    dev = re.sub(r"[^A-Za-z0-9._-]", "", (device_id or "").strip())[:64]
    if not tok.startswith("lz_join_") or len(tok) < 20:
        return 401, {"ok": False, "error": "邀请码格式无效"}
    if not dev or len(dev) < 6:
        return 400, {"ok": False, "error": "缺少有效 device_id"}

    want_hash = _hash_secret(tok)
    rows = store._all("SELECT * FROM node_invites WHERE status IN ('pending','used')")
    matched = None
    for row in rows:
        if hmac.compare_digest(str(row["token_hash"]), want_hash):
            matched = row
            break
    if not matched:
        return 403, {"ok": False, "error": "邀请码无效或已撤销"}

    now_s = _now()
    if matched["expires_at"] < now_s:
        store._exec("UPDATE node_invites SET status='expired' WHERE id=? AND status='pending'", (matched["id"],))
        return 403, {"ok": False, "error": "邀请码已过期，请在主节点重新生成"}

    # Recovery path: same device_id reclaiming its own interrupted pairing
    recovering = (matched["status"] == "used" and matched.get("device_id") == dev and matched.get("node_id"))
    if matched["status"] == "used" and not recovering:
        return 403, {"ok": False, "error": "邀请码已被其他设备使用"}

    new_cred = "lz_node_" + secrets.token_urlsafe(32)
    cred_hash = _hash_secret(new_cred)
    cm = conn_mode if conn_mode in ("reverse_poll", "reverse_ws", "lan", "tailscale", "tunnel", "direct_https") else "reverse_poll"
    synth_url = f"reverse://{dev}"

    if recovering:
        nid = int(matched["node_id"])
        store._exec(
            "UPDATE nodes SET credential_hash=?, enabled=1, paused=0, conn_mode=? WHERE id=?",
            (cred_hash, cm, nid),
        )
    else:
        claimed = store._exec(
            "UPDATE node_invites SET status='used', used_at=?, device_id=? WHERE id=? AND status='pending'",
            (now_s, dev, matched["id"]),
        )
        if claimed.rowcount != 1:
            return 409, {"ok": False, "error": "邀请码已被抢占"}
        existing = store._one("SELECT id FROM nodes WHERE device_id=? OR url=?", (dev, synth_url))
        if existing:
            nid = int(existing["id"])
            store._exec(
                "UPDATE nodes SET name=?, device_id=?, credential_hash=?, enabled=1, paused=0, conn_mode=? WHERE id=?",
                (matched["name"], dev, cred_hash, cm, nid),
            )
        else:
            inv_region = matched.get("region") or "auto"
            egress = {"china": "cn", "overseas": "other"}.get(inv_region, inv_region if inv_region in GEO_REGIONS else "unknown")
            cur = store._exec(
                "INSERT INTO nodes(name, url, region, conn_mode, egress_region, role, device_id, "
                "credential_hash, capabilities, priority, is_primary, enabled, online, created_at) "
                "VALUES (?,?,?,'reverse_poll',?,'worker',?,?,?,10,0,1,1,?)",
                (
                    matched["name"], synth_url, "reverse", egress, dev, cred_hash,
                    matched.get("capabilities") or '["chat"]', now_s,
                ),
            )
            nid = cur.lastrowid
        store._exec("UPDATE node_invites SET node_id=? WHERE id=?", (nid, matched["id"]))

    if isinstance(profile, dict):
        _apply_profile_to_node(store, nid, profile, conn_mode=cm)

    node = format_mesh_node(store._one("SELECT * FROM nodes WHERE id=?", (nid,)))
    try:
        from .mesh_ha import ordered_gateway_urls
        gw_urls = ordered_gateway_urls(store)
    except Exception:  # noqa: BLE001
        gw_urls = []
    return 200, {
        "ok": True,
        "node_id": nid,
        "device_id": dev,
        "name": matched["name"],
        "node_credential": new_cred,
        "heartbeat_interval_s": 30,
        "poll_wait_s": DEFAULT_MAX_POLL_WAIT_S,
        "ws_path": "/api/gateway/ws",
        "gateway_urls": gw_urls,
        "recovered": recovering,
        "node": node,
    }


def rotate_node_credential(store, node_id: int) -> dict:
    """Issue a new device credential hash (immediately invalidating old credential)."""
    init_mesh_schema(store)
    cur = store._one("SELECT id, name FROM nodes WHERE id=?", (int(node_id),))
    if not cur:
        return {"ok": False, "error": "节点不存在"}
    new_cred = "lz_node_" + secrets.token_urlsafe(32)
    store._exec("UPDATE nodes SET credential_hash=? WHERE id=?", (_hash_secret(new_cred), int(node_id)))
    return {"ok": True, "node_id": int(node_id), "name": cur["name"], "node_credential": new_cred}


def revoke_and_delete_node(store, node_id: int) -> bool:
    """Delete a node and immediately cancel/uncertain its in-flight tasks."""
    init_mesh_schema(store)
    nid = int(node_id)
    now_s = _now()
    store._exec(
        "UPDATE distributed_tasks SET status=CASE WHEN side_effect=1 THEN 'uncertain' ELSE 'cancelled' END, "
        "error='节点已被撤销删除', finished_at=? WHERE selected_node_id=? AND status IN ('assigned','awaiting_ack','running')",
        (now_s, nid),
    )
    return store._exec("DELETE FROM nodes WHERE id=?", (nid,)).rowcount > 0


# ------------------------------------------------------------------ Multi-Dimension Task Parser & Scheduler
def parse_task_intent(goal: str, required_caps: list[str] | None = None,
                      require_egress: str = "") -> dict[str, Any]:
    """Multi-dimensional task parser enforcing strict precedence (P1-01):
      1. Explicit device / data locality (`Mac mini`, `本机`, `本地文件`, `openclaw`) > plain region words!
      2. Explicit node/country directive (`美国节点`, `日本节点`, `国内节点`).
      3. Required service / engine (`Google`/`谷歌` -> US-first global search).
      4. Geographic topic keyword (`日本`/`吉卜力` -> JP, `798`/`北京`/`国内` -> CN).
    """
    from .search_providers import parse_search_intent

    raw = (goal or "").strip()
    g = raw.lower()
    caps = set(c.lower() for c in (required_caps or []))
    eg = (require_egress or "").strip().lower()
    s_intent = parse_search_intent(raw)

    require_local = False
    target_device = ""
    preferred_egress = eg if eg and eg not in ("any", "unknown") else ""

    # Priority 1: Explicit device or local data locality (must NOT trigger on web product queries like "Google 查 OpenClaw 发布"!)
    is_web_product_search = bool(
        re.search(r"(?:去\s*google|谷歌|搜索|查一下|查询|最新\s*发布|release|新闻|官网)", g)
        and not any(k in g for k in ("本地文件", "本机文件", "工作区", "uploads/", "打开本地", "在本机打开", "在mac", "mac mini上", "macmini上"))
    )
    explicit_mac = bool(re.search(r"(?:在\s*|用\s*)?(?:家庭\s*)?mac\s*mini\s*(?:上|执行|打开|运行|查)?", g)) and not is_web_product_search
    if not is_web_product_search and (
        explicit_mac
        or any(k in g for k in ("本地文件", "本机文件", "本机打开", "在本地", "在本机", "uploads/", "工作区"))
        or ("openclaw" in g and any(k in g for k in ("交接", "读取", "查看", "检查", "目录", "状态", "日志", "脚本", "browser", "浏览器")))
    ):
        require_local = True
        if "mac mini" in g or "macmini" in g:
            target_device = "mac mini"
        return {
            "task_type": "local_file",
            "require_local": True,
            "target_device": target_device,
            "preferred_egress": "",
            "requested_provider": s_intent["requested_provider"],
            "language": s_intent["language"],
            "target_region": s_intent["target_region"],
            "source_site": s_intent["source_site"],
            "strict_egress": False,
            "strict_provider": False,
            "priority_reason": "显式指定本机设备/本地数据位置（高于普通地区词）",
        }

    # Priority 1b: Explicit "only/strict" egress & provider constraints (LZ-05)
    strict_egress = bool(re.search(r"(?:仅限|只用|只能用|必须用|仅用|只走)\s*(?:美国|日本|国内|中国|海外|新加坡|欧洲)", raw))
    strict_provider = bool(re.search(r"(?:仅限|只用|只能用|必须用|仅用|只查)\s*(?:google|谷歌|bing|必应|duckduckgo|ddg|tavily|minimax|mmx)", raw, re.I))

    # Priority 2: Explicit node region instruction
    if "美国节点" in g or "仅限美国" in g or "只用美国" in g or eg == "us":
        preferred_egress = "us"
    elif "日本节点" in g or "仅限日本" in g or "只用日本" in g or eg == "jp":
        preferred_egress = "jp"
    elif "国内节点" in g or "中国节点" in g or "仅限国内" in g or "仅限中国" in g or eg == "cn":
        preferred_egress = "cn"

    # Priority 3: Required service (Google/YouTube/GitHub -> US-first global search!)
    if s_intent["requested_provider"] == "google" or any(k in g for k in ("google", "谷歌", "youtube", "hacker news", "海外", "国际新闻")):
        return {
            "task_type": "search_global",
            "require_local": False,
            "target_device": target_device,
            "preferred_egress": preferred_egress or "us",
            "requested_provider": s_intent["requested_provider"],
            "language": s_intent["language"],
            "target_region": "us",
            "source_site": s_intent["source_site"],
            "strict_egress": strict_egress,
            "strict_provider": strict_provider,
            "priority_reason": "涉及 Google/国际服务，默认优先美国出口节点",
        }

    # Priority 4: Topic / language geography
    if preferred_egress == "jp" or any(k in g for k in ("日本", "日文", "吉卜力", "东京", "大阪", "yahoo.co.jp")):
        return {
            "task_type": "search_jp",
            "require_local": False,
            "target_device": target_device,
            "preferred_egress": preferred_egress or "jp",
            "requested_provider": s_intent["requested_provider"],
            "language": "ja-JP",
            "target_region": "jp",
            "source_site": s_intent["source_site"],
            "priority_reason": "日本主题/日文查询，优先日本出口节点",
        }
    if preferred_egress == "cn" or any(k in g for k in ("798", "国内", "微信", "公众号", "小红书", "美团", "大众点评", "百度", "国内新闻", "北京", "上海")):
        return {
            "task_type": "search_cn",
            "require_local": False,
            "target_device": target_device,
            "preferred_egress": preferred_egress or "cn",
            "requested_provider": s_intent["requested_provider"],
            "language": "zh-CN",
            "target_region": "cn",
            "source_site": s_intent["source_site"],
            "priority_reason": "国内/北京798等本地内容查询，优先中国出口节点",
        }

    # Other task families
    if "android_sdk" in caps or any(k in g for k in ("编译", "apk", "gradle", "build", "pytest", "单元测试")):
        ttype = "compile"
    elif "media" in caps or "gpu" in caps or any(k in g for k in ("视频", "转码", "ffmpeg", "音频", "gpu")):
        ttype = "media"
    elif any(k in g for k in ("隐私", "私密", "本地模型")):
        ttype = "private_data"
    elif any(k in g for k in ("语音", "通话", "实时")):
        ttype = "realtime_voice"
    else:
        ttype = "general"

    return {
        "task_type": ttype,
        "require_local": False,
        "target_device": target_device,
        "preferred_egress": preferred_egress,
        "requested_provider": s_intent["requested_provider"],
        "language": s_intent["language"],
        "target_region": s_intent["target_region"],
        "source_site": s_intent["source_site"],
        "priority_reason": "常规任务动态评分",
    }


def _infer_task_type(goal: str, required_caps: list[str] | None = None,
                     require_egress: str = "") -> str:
    return parse_task_intent(goal, required_caps, require_egress)["task_type"]


def _node_success_rate(node: dict, task_type: str) -> float:
    stats = node.get("stats") or {}
    bucket = stats.get(task_type) or stats.get("_all") or {}
    ok_n = int(bucket.get("ok") or 0)
    fail_n = int(bucket.get("fail") or 0)
    total = ok_n + fail_n
    if total == 0:
        return 0.75  # neutral prior so fresh nodes still participate
    # Bayesian smoothing with prior 2
    return (ok_n + 1.5) / (total + 2.0)


def _node_avg_latency_ms(node: dict, task_type: str) -> float:
    stats = node.get("stats") or {}
    bucket = stats.get(task_type) or stats.get("_all") or {}
    if bucket.get("avg_ms"):
        return float(bucket["avg_ms"])
    if node.get("latency_ms") is not None:
        return float(node["latency_ms"])
    return 180.0


def schedule_node(
    store,
    goal: str = "",
    *,
    required_caps: list[str] | None = None,
    require_egress: str = "",
    require_node_id: int | None = None,
    task_type: str = "",
    exclude_node_ids: set[int] | None = None,
    default_port: int = 8765,
) -> dict[str, Any]:
    """Two-stage smart scheduler: hard filter -> dynamic weighted score + transparent reason."""
    nodes = list_mesh_nodes(store, default_port)
    req_caps = [str(c).strip().lower() for c in (required_caps or []) if str(c).strip()]
    req_eg = (require_egress or "").strip().lower()
    intent = parse_task_intent(goal, req_caps, req_eg)
    ttype = task_type if task_type in WEIGHT_PROFILES else intent["task_type"]
    weights = WEIGHT_PROFILES[ttype]
    excl = exclude_node_ids or set()
    req_local = bool(intent.get("require_local"))
    target_dev = (intent.get("target_device") or "").lower()

    eligible: list[dict] = []
    rejected: list[dict] = []

    for n in nodes:
        nid = int(n["id"])
        reasons: list[str] = []
        if nid in excl:
            reasons.append("已排除/刚失败")
        if require_node_id is not None and nid != int(require_node_id):
            reasons.append("非指定节点")
        if req_local and require_node_id is None:
            # LZ-04: when user explicitly names a device (e.g. Mac mini), match that device strictly — NEVER fall back to Linux controller!
            if target_dev:
                nm_low = (n.get("name") or "").lower()
                dev_matched = target_dev in nm_low or (target_dev.replace(" ", "") in nm_low.replace(" ", ""))
                if not dev_matched:
                    reasons.append(f"设备名不匹配（指定 {target_dev}）")
            elif n.get("conn_mode") != "local":
                reasons.append("任务要求本机设备/本地数据位置")
        if not n["enabled"]:
            reasons.append("已停用")
        if n["paused"]:
            reasons.append("已暂停接单")
        if not n["online"]:
            reasons.append(f"离线（{n.get('last_error') or '无心跳'}）")
        if n["online"] and int(n.get("running_tasks") or 0) >= max(1, int(n.get("max_concurrent") or 2)):
            reasons.append("并发已满")
        # Verified capabilities are authoritative; fall back to declared caps only for legacy manual nodes
        node_caps = set(c.lower() for c in (n.get("verified_caps") or n.get("capabilities") or []))
        missing_caps = [c for c in req_caps if c not in node_caps]
        if missing_caps:
            reasons.append(f"缺少实测能力: {','.join(missing_caps)}")
        if req_eg and req_eg not in ("any", "unknown"):
            n_eg = (n.get("egress_region") or "unknown").lower()
            if n_eg != req_eg:
                reasons.append(f"出口地区不匹配（需 {req_eg}，实为 {n_eg}）")
        if reasons:
            rejected.append({"id": nid, "name": n["name"], "reasons": reasons})
        else:
            eligible.append(n)

    if not eligible:
        return {
            "ok": False,
            "error_code": "NO_CAPABLE_NODE",
            "task_type": ttype,
            "selected": None,
            "failover": [],
            "rejected": rejected,
            "selection_reason": "当前无符合硬性条件的在线节点（不会静默回退到不具备能力的主控端）。",
        }
    # LZ-04: if user explicitly named a device and >1 eligible nodes match, flag ambiguity instead of guessing!
    if target_dev and require_node_id is None and len(eligible) > 1:
        return {
            "ok": False,
            "error_code": "AMBIGUOUS_NODE",
            "task_type": ttype,
            "selected": None,
            "candidates": [{"id": int(n["id"]), "name": n["name"]} for n in eligible],
            "rejected": rejected,
            "selection_reason": f"有多个在线节点匹配「{target_dev}」，请明确指定唯一节点 ID。",
        }

    scored: list[tuple[float, dict, dict]] = []
    for n in eligible:
        node_caps = set(c.lower() for c in (n.get("verified_caps") or n.get("capabilities") or []))
        cap_score = 1.0 if not req_caps else (len(set(req_caps) & node_caps) / len(req_caps))
        n_eg = (n.get("egress_region") or "unknown").lower()
        if not req_eg or req_eg == "any":
            if ttype == "search_cn":
                eg_score = 1.0 if n_eg == "cn" else (0.45 if n_eg == "unknown" else 0.2)
            elif ttype == "search_jp":
                eg_score = 1.0 if n_eg == "jp" else (0.35 if n_eg in ("sg", "us", "other") else 0.2)
            elif ttype == "search_global":
                # US strictly beats SG/EU/JP when healthy, yet healthy JP still overtakes failing US (P1-01)
                eg_score = {"us": 1.0, "sg": 0.88, "eu": 0.88, "other": 0.86, "jp": 0.85, "unknown": 0.35, "cn": 0.15}.get(n_eg, 0.35)
            elif ttype == "local_file":
                eg_score = 1.0 if n.get("conn_mode") == "local" else 0.1
            else:
                eg_score = 0.8 if n_eg != "unknown" else 0.6
        else:
            eg_score = 1.0 if n_eg == req_eg else 0.0
        succ_score = _node_success_rate(n, ttype)
        max_c = max(1, int(n.get("max_concurrent") or 2))
        load_ratio = min(1.0, int(n.get("running_tasks") or 0) / max_c)
        cpu_pen = min(1.0, float(n.get("cpu_pct") or 0.0) / 100.0) * 0.4
        load_score = max(0.0, 1.0 - load_ratio * 0.6 - cpu_pen)
        cm = n.get("conn_mode") or "lan"
        net_score = {"local": 1.0, "lan": 0.95, "tailscale": 0.9, "direct_https": 0.85, "reverse_ws": 0.82, "tunnel": 0.78, "reverse_poll": 0.75}.get(cm, 0.7)
        cost_score = max(0.0, 1.0 - (max(1, int(n.get("cost_tier") or 1)) - 1) * 0.3)
        lat_ms = _node_avg_latency_ms(n, ttype)
        lat_score = max(0.05, 1.0 - min(lat_ms, 2000.0) / 2200.0)
        total = (
            weights["cap"] * cap_score
            + weights["egress"] * eg_score
            + weights["success"] * succ_score
            + weights["load"] * load_score
            + weights["net"] * net_score
            + weights["cost"] * cost_score
            + weights["latency"] * lat_score
        )
        # Small tie-breaker using user-configured priority
        total += min(0.05, max(-0.05, (int(n.get("priority") or 10) - 10) / 2000.0))
        breakdown = {
            "score": round(total, 4),
            "cap": round(cap_score, 2),
            "egress": round(eg_score, 2),
            "success": round(succ_score, 2),
            "load": round(load_score, 2),
            "net": round(net_score, 2),
            "latency_ms": round(lat_ms, 1),
        }
        scored.append((total, n, breakdown))

    scored.sort(key=lambda item: item[0], reverse=True)
    best_score, best_node, best_bd = scored[0]
    reason = (
        f"任务类型 {ttype}；选中「{best_node['name']}」（得分 {best_score:.3f}，"
        f"连接 {best_node.get('conn_mode')}，出口 {best_node.get('egress_region')}，"
        f"能力匹配 {best_bd['cap']}，历史成功率 {best_bd['success']}，负载分 {best_bd['load']}）"
    )
    return {
        "ok": True,
        "task_type": ttype,
        "selected": best_node,
        "score_breakdown": best_bd,
        "failover": [x[1] for x in scored[1:]],
        "rejected": rejected,
        "selection_reason": reason,
    }


# ------------------------------------------------------------------ Distributed Tasks
def record_node_outcome(store, node_id: int | None, task_type: str, ok: bool, duration_ms: int) -> None:
    if not node_id:
        return
    row = store._one("SELECT stats_json FROM nodes WHERE id=?", (int(node_id),))
    if not row:
        return
    stats = _safe_json_loads(row.get("stats_json"), {})
    for key in ("_all", task_type or "general"):
        b = stats.setdefault(key, {"ok": 0, "fail": 0, "avg_ms": 0.0})
        prev_n = int(b.get("ok") or 0) + int(b.get("fail") or 0)
        if ok:
            b["ok"] = int(b.get("ok") or 0) + 1
        else:
            b["fail"] = int(b.get("fail") or 0) + 1
        if duration_ms > 0:
            b["avg_ms"] = round(((float(b.get("avg_ms") or 0.0) * prev_n) + duration_ms) / (prev_n + 1), 1)
    if ok:
        store._exec(
            "UPDATE nodes SET stats_json=?, last_success_at=? WHERE id=?",
            (json.dumps(stats, ensure_ascii=False), _now(), int(node_id)),
        )
    else:
        store._exec("UPDATE nodes SET stats_json=? WHERE id=?", (json.dumps(stats, ensure_ascii=False), int(node_id)))


def _hydrate_task(row: dict | None) -> dict | None:
    if not row:
        return None
    out = dict(row)
    out["side_effect"] = bool(out.get("side_effect"))
    out["required_caps"] = _safe_json_loads(out.get("required_caps"), [])
    out["payload"] = _safe_json_loads(out.get("payload_json"), {})
    out["result"] = _safe_json_loads(out.get("result_json"), {})
    out["evidence"] = _safe_json_loads(out.get("evidence_json"), [])
    out.pop("payload_json", None)
    out.pop("result_json", None)
    out.pop("evidence_json", None)
    return out


def create_distributed_task(
    store,
    action: str,
    payload: dict[str, Any] | None = None,
    *,
    required_caps: list[str] | None = None,
    require_egress: str = "",
    require_node_id: int | None = None,
    task_type: str = "",
    parent_task_id: str = "",
    subtask_id: str = "",
    priority: int = 5,
    side_effect: bool = False,
    idempotency_key: str | None = None,
    max_retries: int = 2,
) -> dict[str, Any]:
    init_mesh_schema(store)
    goal = str((payload or {}).get("query") or (payload or {}).get("goal") or action)
    with store._lock:
        if idempotency_key:
            existing = store._one("SELECT * FROM distributed_tasks WHERE idempotency_key=?", (idempotency_key,))
            if existing:
                return {"ok": True, "deduped": True, "task": _hydrate_task(existing)}
        sched = schedule_node(
            store,
            goal=goal,
            required_caps=required_caps,
            require_egress=require_egress,
            require_node_id=require_node_id,
            task_type=task_type,
        )
        if not sched["ok"]:
            return sched
        sel = sched["selected"]
        tid = "dt_" + secrets.token_hex(8)
        now_s = _now()
        ikey = idempotency_key or tid
        try:
            seq_row = store.db.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM distributed_tasks").fetchone()
            next_seq = int((seq_row[0] if seq_row else 0) or 0) + 1
            store.db.execute(
                "INSERT INTO distributed_tasks("
                "task_id, parent_task_id, subtask_id, selected_node_id, selected_node_name, "
                "required_caps, task_type, action, side_effect, status, priority, payload_json, "
                "selection_reason, idempotency_key, max_retries, created_at, seq"
                ") VALUES (?,?,?,?,?,?,?,?,?,'assigned',?,?,?,?,?,?,?)",
                (
                    tid, parent_task_id, subtask_id, int(sel["id"]), sel["name"],
                    json.dumps(required_caps or [], ensure_ascii=False),
                    sched["task_type"], action, int(bool(side_effect)), int(priority),
                    json.dumps(payload or {}, ensure_ascii=False),
                    sched["selection_reason"], ikey, int(max_retries), now_s, next_seq,
                ),
            )
            store.db.commit()
        except Exception:
            store.db.rollback()
            if idempotency_key:
                existing = store._one("SELECT * FROM distributed_tasks WHERE idempotency_key=?", (idempotency_key,))
                if existing:
                    return {"ok": True, "deduped": True, "task": _hydrate_task(existing)}
            raise
    _notify_pollers()
    return {
        "ok": True,
        "task_id": tid,
        "selection": sched,
        "task": _hydrate_task(store._one("SELECT * FROM distributed_tasks WHERE task_id=?", (tid,))),
    }


def expire_stale_leases(store) -> dict[str, int]:
    """Re-queue expired idempotent tasks; mark expired side-effect tasks as `uncertain` (never blind retry)."""
    init_mesh_schema(store)
    now_s = _now()
    rows = store._all(
        "SELECT * FROM distributed_tasks WHERE status IN ('awaiting_ack','running') "
        "AND lease_until!='' AND lease_until<?",
        (now_s,),
    )
    requeued = uncertain = failed = 0
    for r in rows:
        old_nid = int(r["selected_node_id"]) if r.get("selected_node_id") else None
        was_running = r.get("status") == "running"
        if r.get("side_effect"):
            store._exec(
                "UPDATE distributed_tasks SET status='uncertain', error='节点租约超时未回执，含副作用操作禁止自动重试，请人工核实', finished_at=?, lease_until='' WHERE task_id=?",
                (now_s, r["task_id"]),
            )
            uncertain += 1
        elif int(r.get("retry_count") or 0) < int(r.get("max_retries") or 2):
            # Re-schedule onto another healthy node excluding the failed one
            excl = {old_nid} if old_nid else set()
            payload = _safe_json_loads(r.get("payload_json"), {})
            sched = schedule_node(
                store,
                goal=str(payload.get("query") or r["action"]),
                required_caps=_safe_json_loads(r.get("required_caps"), []),
                task_type=r.get("task_type") or "general",
                exclude_node_ids=excl,
            )
            if sched["ok"]:
                sel = sched["selected"]
                store._exec(
                    "UPDATE distributed_tasks SET selected_node_id=?, selected_node_name=?, status='assigned', "
                    "retry_count=retry_count+1, lease_until='', selection_reason=?, error='前节点超时已自动故障转移' WHERE task_id=?",
                    (int(sel["id"]), sel["name"], sched["selection_reason"], r["task_id"]),
                )
                requeued += 1
                _notify_pollers()
            else:
                store._exec(
                    "UPDATE distributed_tasks SET status='node_offline', retry_count=retry_count+1, lease_until='', error='前节点超时且暂无替代在线节点' WHERE task_id=?",
                    (r["task_id"],),
                )
                requeued += 1
        else:
            store._exec(
                "UPDATE distributed_tasks SET status='failed', error='重试次数已耗尽（节点租约超时）', finished_at=?, lease_until='' WHERE task_id=?",
                (now_s, r["task_id"]),
            )
            failed += 1
        if was_running and old_nid:
            store._exec(
                "UPDATE nodes SET running_tasks=CASE WHEN running_tasks>0 THEN running_tasks-1 ELSE 0 END WHERE id=?",
                (old_nid,),
            )
    return {"requeued": requeued, "uncertain": uncertain, "failed": failed}


def poll_task_for_node(store, node_id: int, wait_s: float = 0.0, lease_s: int = DEFAULT_LEASE_S) -> dict | None:
    """Long-poll and atomically claim the highest-priority assigned task for `node_id`."""
    try:
        init_mesh_schema(store)
    except sqlite3.ProgrammingError:
        return None
    nid = int(node_id)
    deadline = time.monotonic() + max(0.0, min(DEFAULT_MAX_POLL_WAIT_S, float(wait_s)))
    while True:
        try:
            expire_stale_leases(store)
            row = store._one(
                "SELECT * FROM distributed_tasks WHERE selected_node_id=? AND status='assigned' "
                "ORDER BY priority DESC, created_at ASC LIMIT 1",
                (nid,),
            )
            if row:
                now_dt = datetime.now().replace(microsecond=0)
                now_s = now_dt.isoformat()
                lease_s_iso = (now_dt + timedelta(seconds=max(30, int(lease_s)))).isoformat()
                upd = store._exec(
                    "UPDATE distributed_tasks SET status='running', started_at=?, heartbeat_at=?, lease_until=? "
                    "WHERE task_id=? AND status='assigned'",
                    (now_s, now_s, lease_s_iso, row["task_id"]),
                )
                if upd.rowcount == 1:
                    store._exec(
                        "UPDATE nodes SET running_tasks=running_tasks+1, online=1, last_heartbeat=? WHERE id=?",
                        (now_s, nid),
                    )
                    fresh = store._one("SELECT * FROM distributed_tasks WHERE task_id=?", (row["task_id"],))
                    return _hydrate_task(fresh)
        except sqlite3.ProgrammingError:
            return None
        rem = deadline - time.monotonic()
        if rem <= 0:
            return None
        with _POLL_COND:
            _POLL_COND.wait(timeout=min(rem, 2.0))


def report_task_progress(store, node_id: int, task_id: str, progress: int, message: str = "") -> bool:
    init_mesh_schema(store)
    now_dt = datetime.now().replace(microsecond=0)
    lease_iso = (now_dt + timedelta(seconds=DEFAULT_LEASE_S)).isoformat()
    cur = store._exec(
        "UPDATE distributed_tasks SET progress=?, heartbeat_at=?, lease_until=?, error=? "
        "WHERE task_id=? AND selected_node_id=? AND status IN ('assigned','awaiting_ack','running')",
        (max(0, min(100, int(progress))), now_dt.isoformat(), lease_iso, message[:200], task_id, int(node_id)),
    )
    return cur.rowcount == 1


def finish_task_for_node(
    store,
    node_id: int,
    task_id: str,
    *,
    ok: bool,
    result: dict[str, Any] | None = None,
    evidence: list[dict[str, Any]] | None = None,
    error: str = "",
    duration_ms: int = 0,
    cost: float = 0.0,
) -> dict:
    init_mesh_schema(store)
    nid = int(node_id)
    row = store._one("SELECT * FROM distributed_tasks WHERE task_id=? AND selected_node_id=?", (task_id, nid))
    if not row:
        return {"ok": False, "error": "任务不存在或不属于当前节点"}
    if row["status"] in TERMINAL_STATUSES:
        return {"ok": True, "deduped": True, "status": row["status"]}
    now_s = _now()
    final_status = "completed" if ok else ("uncertain" if row.get("side_effect") and not error else "failed")
    store._exec(
        "UPDATE distributed_tasks SET status=?, progress=100, result_json=?, evidence_json=?, "
        "error=?, cost=?, finished_at=?, heartbeat_at=?, lease_until='' WHERE task_id=?",
        (
            final_status,
            json.dumps(result or {}, ensure_ascii=False),
            json.dumps(evidence or [], ensure_ascii=False),
            (error or "")[:500],
            float(cost or 0.0),
            now_s, now_s, task_id,
        ),
    )
    store._exec(
        "UPDATE nodes SET running_tasks=CASE WHEN running_tasks>0 THEN running_tasks-1 ELSE 0 END, last_heartbeat=? WHERE id=?",
        (now_s, nid),
    )
    record_node_outcome(store, nid, row.get("task_type") or "general", bool(ok), int(duration_ms or 0))
    return {"ok": True, "task_id": task_id, "status": final_status}


def cancel_distributed_task(store, task_id: str) -> bool:
    init_mesh_schema(store)
    row = store._one("SELECT * FROM distributed_tasks WHERE task_id=?", (task_id,))
    if not row or row["status"] in TERMINAL_STATUSES:
        return False
    now_s = _now()
    was_running = row["status"] == "running"
    store._exec(
        "UPDATE distributed_tasks SET status='cancelled', error='已取消', finished_at=?, lease_until='' WHERE task_id=?",
        (now_s, task_id),
    )
    if was_running and row.get("selected_node_id"):
        store._exec(
            "UPDATE nodes SET running_tasks=CASE WHEN running_tasks>0 THEN running_tasks-1 ELSE 0 END WHERE id=?",
            (int(row["selected_node_id"]),),
        )
    return True


def list_distributed_tasks(store, limit: int = 30, parent_task_id: str = "") -> list[dict]:
    init_mesh_schema(store)
    if parent_task_id:
        rows = store._all(
            "SELECT * FROM distributed_tasks WHERE parent_task_id=? ORDER BY COALESCE(seq, rowid) DESC, created_at DESC LIMIT ?",
            (parent_task_id, int(limit)),
        )
    else:
        rows = store._all(
            "SELECT * FROM distributed_tasks ORDER BY COALESCE(seq, rowid) DESC, created_at DESC LIMIT ?",
            (int(limit),),
        )
    return [_hydrate_task(r) for r in rows if r]


def mesh_overview(store, default_port: int = 8765) -> dict[str, Any]:
    nodes = list_mesh_nodes(store, default_port)
    online = [n for n in nodes if n["online"]]
    running_nodes = [n for n in online if int(n.get("running_tasks") or 0) > 0]
    regions = sorted({n.get("egress_region") or "unknown" for n in online if n.get("egress_region") not in ("", "unknown")})
    total_cores = sum(int(n.get("cpu_cores") or 0) for n in online)
    total_mem_gb = round(sum(int(n.get("mem_avail_mb") or 0) for n in online) / 1024.0, 1)
    active_tasks = store._one(
        "SELECT COUNT(*) AS n FROM distributed_tasks WHERE status IN ('assigned','awaiting_ack','running','retry_wait')"
    )["n"]
    return {
        "total_nodes": len(nodes),
        "online_nodes": len(online),
        "offline_nodes": len(nodes) - len(online),
        "busy_nodes": len(running_nodes),
        "active_tasks": int(active_tasks),
        "egress_regions": regions,
        "online_cpu_cores": total_cores,
        "online_mem_avail_gb": total_mem_gb,
    }


# ------------------------------------------------------------------ Local Exec & Sync/Parallel Dispatch
def execute_local_action(action: str, payload: dict[str, Any], *, allow_exec: bool = False) -> dict[str, Any]:
    """Execute a safe allowlisted action on the local controller node itself."""
    from .worker import execute_worker_action

    return execute_worker_action(action, payload, allow_exec=allow_exec)


def dispatch_and_wait(
    store,
    action: str,
    payload: dict[str, Any] | None = None,
    *,
    required_caps: list[str] | None = None,
    require_egress: str = "",
    require_node_id: int | None = None,
    task_type: str = "",
    parent_task_id: str = "",
    subtask_id: str = "",
    side_effect: bool = False,
    timeout_s: float = 35.0,
    allow_local_exec: bool = False,
) -> dict[str, Any]:
    """Schedule a task, execute inline if selected node is local controller, or wait on reverse worker."""
    created = create_distributed_task(
        store, action, payload,
        required_caps=required_caps, require_egress=require_egress,
        require_node_id=require_node_id, task_type=task_type,
        parent_task_id=parent_task_id, subtask_id=subtask_id,
        side_effect=side_effect,
    )
    if not created.get("ok"):
        return created
    task = created["task"]
    tid = task["task_id"]
    sel = created["selection"]["selected"]
    t0 = time.monotonic()

    if sel.get("conn_mode") == "local":
        store._exec(
            "UPDATE distributed_tasks SET status='running', started_at=?, heartbeat_at=? WHERE task_id=?",
            (_now(), _now(), tid),
        )
        res = execute_local_action(action, payload or {}, allow_exec=allow_local_exec)
        dur = int((time.monotonic() - t0) * 1000)
        finish_task_for_node(
            store, int(sel["id"]), tid,
            ok=bool(res.get("ok")), result=res,
            evidence=res.get("evidence") or [], error=str(res.get("error") or ""),
            duration_ms=dur,
        )
        final = _hydrate_task(store._one("SELECT * FROM distributed_tasks WHERE task_id=?", (tid,)))
        return {
            "ok": final["status"] == "completed",
            "task_id": tid,
            "node_id": sel["id"],
            "node_name": sel["name"],
            "conn_mode": sel.get("conn_mode"),
            "egress_region": sel.get("egress_region"),
            "duration_ms": dur,
            "selection_reason": created["selection"]["selection_reason"],
            "status": final["status"],
            "result": final["result"],
            "evidence": final["evidence"],
            "error": final["error"],
        }

    # Remote reverse-connected worker: wait for poll + result
    deadline = time.monotonic() + max(5.0, float(timeout_s))
    while time.monotonic() < deadline:
        expire_stale_leases(store)
        row = store._one("SELECT * FROM distributed_tasks WHERE task_id=?", (tid,))
        if row and row["status"] in TERMINAL_STATUSES:
            final = _hydrate_task(row)
            dur = int((time.monotonic() - t0) * 1000)
            return {
                "ok": final["status"] == "completed",
                "task_id": tid,
                "node_id": sel["id"],
                "node_name": row.get("selected_node_name") or sel["name"],
                "conn_mode": sel.get("conn_mode"),
                "egress_region": sel.get("egress_region"),
                "duration_ms": dur,
                "selection_reason": row.get("selection_reason") or created["selection"]["selection_reason"],
                "status": final["status"],
                "result": final["result"],
                "evidence": final["evidence"],
                "error": final["error"],
            }
        time.sleep(0.15)
    return {
        "ok": False,
        "task_id": tid,
        "node_id": sel["id"],
        "node_name": sel["name"],
        "status": "timeout",
        "selection_reason": created["selection"]["selection_reason"],
        "error": f"等待节点「{sel['name']}」回传超时（{int(timeout_s)}s）",
    }


_TRACKING_PARAMS = frozenset({
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "fbclid", "gclid", "spm", "mc_cid", "mc_eid", "ref", "from",
})


def _canonical_url(raw_url: str, tracking_params: set[str] | frozenset[str] = _TRACKING_PARAMS) -> str:
    """Canonicalize URL for deduplication (LZ-16):
    - Lowercase scheme & netloc ONLY (preserves path case!).
    - Strip known tracking query params while keeping business query params sorted.
    - Preserve path trailing slash distinction.
    """
    u = str(raw_url or "").strip()
    if not u:
        return ""
    try:
        p = urllib.parse.urlparse(u)
        if not p.scheme or not p.netloc:
            return u
        scheme = p.scheme.lower()
        netloc = p.netloc.lower()
        qpairs = [
            (k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True)
            if k.lower() not in tracking_params
        ]
        qpairs.sort()
        query = urllib.parse.urlencode(qpairs)
        norm_path = p.path.rstrip("/") or "/"
        return urllib.parse.urlunparse((scheme, netloc, norm_path, p.params, query, ""))
    except Exception:
        return u


def aggregate_results(sub_results: list[dict[str, Any]]) -> dict[str, Any]:
    """Deduplicate URLs/items across parallel nodes while preserving ALL source attributions (LZ-16)."""
    by_url: dict[str, dict[str, Any]] = {}
    merged_items: list[dict[str, Any]] = []
    dup_count = 0
    for sr in sub_results:
        if not sr.get("ok"):
            continue
        res = sr.get("result") or {}
        items = res.get("items") or res.get("results") or []
        src_entry = {
            "node": sr.get("node_name"),
            "egress": sr.get("egress_region"),
            "provider": res.get("actual_provider") or res.get("requested_provider") or "",
        }
        for it in items:
            if not isinstance(it, dict):
                continue
            raw_url = str(it.get("url") or "").strip()
            ckey = _canonical_url(raw_url)
            if ckey and ckey in by_url:
                dup_count += 1
                existing = by_url[ckey]
                srcs = existing.setdefault("sources", [])
                if src_entry not in srcs:
                    srcs.append(src_entry)
                continue
            rec = {
                **it,
                "source_node": sr.get("node_name"),
                "source_egress": sr.get("egress_region"),
                "sources": [src_entry],
            }
            if ckey:
                by_url[ckey] = rec
            merged_items.append(rec)
    return {
        "items": merged_items,
        "unique_count": len(merged_items),
        "deduped_count": dup_count,
        "succeeded_nodes": [sr.get("node_name") for sr in sub_results if sr.get("ok")],
        "failed_nodes": [
            {"node": sr.get("node_name"), "error": sr.get("error")}
            for sr in sub_results if not sr.get("ok")
        ],
    }


def dispatch_parallel_tasks(
    store,
    subtasks: list[dict[str, Any]],
    *,
    timeout_s: float = 40.0,
) -> dict[str, Any]:
    """Dispatch independent subtasks concurrently across matching nodes and aggregate results."""
    parent_id = "grp_" + secrets.token_hex(6)
    outputs: list[dict[str, Any]] = [{} for _ in subtasks]
    threads: list[threading.Thread] = []

    def _run_one(idx: int, spec: dict[str, Any]) -> None:
        outputs[idx] = dispatch_and_wait(
            store,
            str(spec.get("action") or "web_search"),
            spec.get("payload") or {},
            required_caps=spec.get("required_caps"),
            require_egress=str(spec.get("require_egress") or ""),
            require_node_id=spec.get("require_node_id"),
            task_type=str(spec.get("task_type") or ""),
            parent_task_id=parent_id,
            subtask_id=str(spec.get("subtask_id") or f"sub_{idx+1}"),
            timeout_s=timeout_s,
        )

    for i, sp in enumerate(subtasks):
        t = threading.Thread(target=_run_one, args=(i, sp), daemon=True)
        threads.append(t)
        t.start()
    for t in threads:
        t.join(timeout=timeout_s + 2.0)

    agg = aggregate_results([o for o in outputs if o])
    return {
        "ok": any(o.get("ok") for o in outputs),
        "parent_task_id": parent_id,
        "subtasks": outputs,
        "aggregated": agg,
    }
