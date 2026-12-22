"""Personal AI CDN / Smart Node Mesh (Plan A: single primary DB + optimal node routing)."""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime

REGION_RANK = {
    "local": 0,
    "lan": 1,
    "tailscale": 2,
    "china": 3,
    "overseas": 4,
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    url TEXT NOT NULL UNIQUE,
    region TEXT DEFAULT 'lan',       -- local | lan | tailscale | china | overseas
    capabilities TEXT DEFAULT '[]',  -- JSON array: chat, tts, ollama, gpu, always_on, overseas, files
    priority INTEGER DEFAULT 10,     -- higher wins within same region
    is_primary INTEGER DEFAULT 0,
    enabled INTEGER DEFAULT 1,
    online INTEGER DEFAULT 0,
    latency_ms INTEGER,
    last_checked TEXT DEFAULT '',
    last_error TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def init_schema(store, default_port: int = 8765) -> None:
    with store._lock:
        store.db.executescript(SCHEMA)
        store.db.commit()
        if store._one("SELECT COUNT(*) AS n FROM nodes")["n"] == 0:
            store.db.execute(
                "INSERT INTO nodes(name, url, region, capabilities, priority, is_primary, enabled, online, latency_ms, last_checked, created_at) "
                "VALUES (?,?,?,?,?,1,1,1,1,?,?)",
                ("本机 Mac mini（主节点）", f"http://127.0.0.1:{default_port}", "local",
                 json.dumps(["chat", "tts", "files", "local"], ensure_ascii=False),
                 100, _now(), _now()))
            store.db.commit()


def _fmt(row: dict) -> dict:
    row["is_primary"] = bool(row.get("is_primary"))
    row["enabled"] = bool(row.get("enabled"))
    row["online"] = bool(row.get("online"))
    try:
        row["capabilities"] = json.loads(row.get("capabilities") or "[]")
    except (TypeError, json.JSONDecodeError):
        row["capabilities"] = []
    return row


def list_nodes(store, default_port: int = 8765) -> list[dict]:
    init_schema(store, default_port)
    rows = [_fmt(r) for r in store._all("SELECT * FROM nodes ORDER BY is_primary DESC, priority DESC, id ASC")]
    return rows


def add_node(store, name: str, url: str, region: str = "lan", capabilities: list[str] | None = None,
             priority: int = 10, is_primary: bool = False) -> int:
    init_schema(store)
    url = url.strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        url = "http://" + url
    if region not in REGION_RANK:
        region = "lan"
    caps = [str(c).strip().lower() for c in (capabilities or ["chat"]) if str(c).strip()]
    if is_primary:
        store._exec("UPDATE nodes SET is_primary=0")
    cur = store._exec(
        "INSERT INTO nodes(name, url, region, capabilities, priority, is_primary, enabled, online, created_at) "
        "VALUES (?,?,?,?,?,?,1,0,?)",
        (name.strip(), url, region, json.dumps(caps, ensure_ascii=False),
         int(priority or 10), int(bool(is_primary)), _now()))
    return cur.lastrowid


def update_node(store, node_id: int, **fields) -> bool:
    init_schema(store)
    cur = store._one("SELECT * FROM nodes WHERE id=?", (int(node_id),))
    if not cur:
        return False
    if fields.get("is_primary"):
        store._exec("UPDATE nodes SET is_primary=0")
    name = str(fields["name"]).strip() if fields.get("name") else cur["name"]
    url = str(fields["url"]).strip().rstrip("/") if fields.get("url") else cur["url"]
    region = fields["region"] if fields.get("region") in REGION_RANK else cur["region"]
    caps = json.dumps([str(c).strip().lower() for c in fields["capabilities"] if str(c).strip()], ensure_ascii=False) \
        if isinstance(fields.get("capabilities"), list) else cur["capabilities"]
    priority = int(fields["priority"]) if fields.get("priority") is not None else cur["priority"]
    is_primary = int(bool(fields["is_primary"])) if fields.get("is_primary") is not None else cur["is_primary"]
    enabled = int(bool(fields["enabled"])) if fields.get("enabled") is not None else cur["enabled"]
    store._exec(
        "UPDATE nodes SET name=?, url=?, region=?, capabilities=?, priority=?, is_primary=?, enabled=? WHERE id=?",
        (name, url, region, caps, priority, is_primary, enabled, int(node_id)))
    return True


def delete_node(store, node_id: int) -> bool:
    init_schema(store)
    return store._exec("DELETE FROM nodes WHERE id=?", (int(node_id),)).rowcount > 0


def probe_node(store, node_id: int, timeout: float = 3.0) -> dict | None:
    """Measure real HTTP RTT against `<node_url>/api/ping`."""
    init_schema(store)
    row = store._one("SELECT * FROM nodes WHERE id=?", (int(node_id),))
    if not row:
        return None
    target = row["url"].rstrip("/") + "/api/ping"
    t0 = time.monotonic()
    online, latency, err = False, None, ""
    try:
        req = urllib.request.Request(target, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if 200 <= resp.status < 400:
                online = True
                latency = int(round((time.monotonic() - t0) * 1000))
            else:
                err = f"HTTP {resp.status}"
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {str(e)[:120]}"
    store._exec(
        "UPDATE nodes SET online=?, latency_ms=?, last_checked=?, last_error=? WHERE id=?",
        (int(online), latency, _now(), err, int(node_id)))
    return _fmt(store._one("SELECT * FROM nodes WHERE id=?", (int(node_id),)))


def probe_all_nodes(store, timeout: float = 3.0) -> list[dict]:
    nodes = list_nodes(store)
    threads = [
        threading.Thread(target=probe_node, args=(store, n["id"], timeout), daemon=True)
        for n in nodes if n["enabled"]
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=timeout + 1.0)
    return list_nodes(store)


def pick_best_node(store, required_cap: str | None = None, default_port: int = 8765) -> dict:
    """Return optimal online node + ordered failover list for the requested capability."""
    nodes = list_nodes(store, default_port)
    cap = (required_cap or "").strip().lower()
    enabled = [n for n in nodes if n["enabled"]]
    candidates = [n for n in enabled if n["online"]]
    if cap:
        cap_matches = [n for n in candidates if cap in (n.get("capabilities") or [])]
        if cap_matches:
            candidates = cap_matches
        else:
            # No online node with required_cap: report fallback clearly
            primary = next((n for n in enabled if n["is_primary"]), enabled[0] if enabled else None)
            return {"best": primary, "failover": [], "matched_capability": False, "required_cap": cap}

    def score(n: dict):
        return (
            REGION_RANK.get(n.get("region"), 9),
            -int(n.get("priority") or 0),
            int(n["latency_ms"]) if n.get("latency_ms") is not None else 99999,
        )

    ordered = sorted(candidates, key=score)
    if not ordered:
        primary = next((n for n in enabled if n["is_primary"]), enabled[0] if enabled else None)
        return {"best": primary, "failover": [], "matched_capability": False, "required_cap": cap}
    return {
        "best": ordered[0],
        "failover": ordered[1:],
        "matched_capability": True,
        "required_cap": cap,
    }
