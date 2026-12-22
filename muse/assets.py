"""Digital asset steward: servers, domains, SSL certs, AI memberships, subscriptions."""
from __future__ import annotations

from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,              -- server | domain | ssl | subscription | api | device
    name TEXT NOT NULL,
    provider TEXT DEFAULT '',
    cost_monthly REAL DEFAULT 0,
    renews_at TEXT DEFAULT '',       -- YYYY-MM-DD
    note TEXT DEFAULT '',
    status TEXT DEFAULT 'active',    -- active | cancelled
    created_at TEXT NOT NULL
);
"""


def init_schema(store) -> None:
    with store._lock:
        store.db.executescript(SCHEMA)
        store.db.commit()


def add_asset(store, kind: str, name: str, provider: str = "", cost_monthly: float = 0,
              renews_at: str = "", note: str = "") -> int:
    init_schema(store)
    if kind not in ("server", "domain", "ssl", "subscription", "api", "device"):
        kind = "subscription"
    ts = datetime.now().replace(microsecond=0).isoformat()
    cur = store._exec(
        "INSERT INTO assets(kind, name, provider, cost_monthly, renews_at, note, status, created_at) VALUES (?,?,?,?,?,?,'active',?)",
        (kind, name.strip(), (provider or "").strip(), float(cost_monthly or 0),
         (renews_at or "").strip()[:10], (note or "").strip(), ts))
    return cur.lastrowid


def list_assets(store, include_cancelled: bool = False) -> list[dict]:
    init_schema(store)
    sql = "SELECT * FROM assets" + ("" if include_cancelled else " WHERE status='active'") + " ORDER BY kind, renews_at, id DESC"
    return store._all(sql)


def delete_asset(store, asset_id: int) -> bool:
    init_schema(store)
    return store._exec("DELETE FROM assets WHERE id=?", (int(asset_id),)).rowcount > 0


def audit_assets(store) -> dict:
    """Compute monthly/yearly cost, renewals within 30 days, and overlapping categories."""
    items = list_assets(store)
    today = datetime.now().date()
    monthly = round(sum(float(a.get("cost_monthly") or 0) for a in items), 2)
    expiring = []
    by_kind: dict[str, list[str]] = {}
    for a in items:
        by_kind.setdefault(a["kind"], []).append(a["name"])
        ra = (a.get("renews_at") or "").strip()
        if ra:
            try:
                days = (datetime.strptime(ra[:10], "%Y-%m-%d").date() - today).days
                if days <= 30:
                    expiring.append({"id": a["id"], "name": a["name"], "renews_at": ra, "days_left": days})
            except ValueError:
                pass
    overlaps = [{"kind": k, "count": len(v), "names": v}
                for k, v in by_kind.items() if k in ("subscription", "api") and len(v) >= 2]
    return {
        "total_count": len(items),
        "monthly_total": monthly,
        "yearly_total": round(monthly * 12, 2),
        "expiring_soon": sorted(expiring, key=lambda x: x["days_left"]),
        "overlaps": overlaps,
    }
