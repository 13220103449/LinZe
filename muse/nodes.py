"""Personal AI CDN / Smart Node Mesh (Plan A: single primary DB + optimal node routing)."""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

REPO_URL = "https://github.com/13220103449/LinZe.git"
REPO_BRANCH = "v2"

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
CREATE TABLE IF NOT EXISTS node_invites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    region TEXT DEFAULT 'auto',
    capabilities TEXT DEFAULT '["chat"]',
    hub_url TEXT NOT NULL,
    status TEXT DEFAULT 'pending',   -- pending | used | revoked
    node_id INTEGER,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT DEFAULT ''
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


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _normalize_http_url(raw: str) -> str:
    u = (raw or "").strip().rstrip("/")
    if not u:
        return ""
    if not u.startswith(("http://", "https://")):
        u = "http://" + u
    parsed = urllib.parse.urlparse(u)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return ""
    if any(ch.isspace() for ch in u):
        return ""
    return u


def detect_lan_ip() -> str:
    """Best-effort LAN IP for default hub URL when opened on loopback."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
        finally:
            s.close()
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    return "127.0.0.1"


def build_join_prompt(name: str, hub_url: str, raw_token: str, region: str = "auto",
                      capabilities: list[str] | None = None, expires_at: str = "") -> str:
    caps = [str(c).strip().lower() for c in (capabilities or ["chat"]) if str(c).strip()] or ["chat"]
    caps_json = json.dumps(caps, ensure_ascii=False)
    reg_hint = "按实测网络自动填 lan / tailscale / china / overseas" if region == "auto" else region
    return (
        f"请帮我在这台设备上自动下载、安装并启动「林泽（LinZe）」，然后把它作为节点「{name}」加入我的主节点。\n"
        f"按顺序自动完成（不要让我手动敲命令）：\n"
        f"1. 检测当前系统（macOS / Linux / Windows）和 **Python 3.12+**（v2 使用了 PEP 701 f-string，3.10/3.11 会报语法错误；缺 Python 3.12 或 git 时先安装）。\n"
        f"2. **必须**从 GitHub 的 **`{REPO_BRANCH}` 分支**拉取林泽到干净目录（如 ~/LinZe 或 %USERPROFILE%\\LinZe；`main` 是旧线，没有 /api/ping 协议）：\n"
        f"   git clone -b {REPO_BRANCH} {REPO_URL} ~/LinZe\n"
        f"   （若目录已存在则执行 git -C ~/LinZe fetch && git -C ~/LinZe checkout {REPO_BRANCH} && git -C ~/LinZe pull --ff-only）\n"
        f"3. 选一个空闲端口（默认 8765）；在 `config.json` 中设置 `server.host=\"0.0.0.0\"`、`server.port=<端口>`，并自动生成随机 `server.access_token`（至少 24 位，仅保存本机，绝不打印或回传给主节点）。然后用 **`python3.12 -m muse serve --port <端口>`** 以后台守护方式启动（仓库根目录没有 `run.py`！macOS/Linux 用 nohup/supervisord/launchd；Windows 用 Start-Process），并验证 `GET http://127.0.0.1:<端口>/api/ping` 返回 200。\n"
        f"4. 确定主节点能访问到本机的 URL（优先 Tailscale 100.x.y.z，其次局域网 IP，公网服务器用公网 IP/域名；不要填 127.0.0.1 或 169.254.x.x 链路本地地址）。同时探测本机可用能力标签（基础为 {caps_json}；如检测到 Ollama/NVIDIA或Apple GPU/TTS 再追加对应标签）。\n"
        f"5. **仅当第 4 步已获得主节点可达地址时**，再用下面这条单次邀请码调用主节点登记接口（若当前位于无公网/无 Tailscale 的 NAT 或云容器内，请先停下不要消耗邀请码，告诉我选 Tailscale 还是 Cloudflare Tunnel）：\n"
        f"   POST {hub_url}/api/nodes/join\n"
        f"   Content-Type: application/json\n"
        f"   JSON Body: {{\"invite_token\":\"{raw_token}\",\"url\":\"http://<本机可达IP>:<端口>\",\"region\":\"<{reg_hint}>\",\"capabilities\":{caps_json}}}\n"
        f"6. 确认接口返回 ok=true，最后把「安装路径 / 本机访问地址 / 节点加入状态与测速延迟」汇总给我。\n"
        f"说明：该邀请码单次有效、有效期至 {expires_at}，不包含主节点管理员密钥。"
    )


def create_node_invite(store, name: str, hub_url: str, *, region: str = "auto",
                       capabilities: list[str] | None = None, ttl_hours: int = 24,
                       default_port: int = 8765) -> dict:
    init_schema(store, default_port)
    clean_name = (name or "").strip()[:60]
    if not clean_name:
        return {"ok": False, "error": "节点名不能为空"}
    clean_hub = _normalize_http_url(hub_url)
    if not clean_hub:
        return {"ok": False, "error": "主节点接入地址格式不正确（需 http:// 或 https://）"}
    reg = region if (region == "auto" or region in REGION_RANK) else "auto"
    caps = [str(c).strip().lower() for c in (capabilities or ["chat"]) if str(c).strip()] or ["chat"]
    raw_token = "lz_join_" + secrets.token_urlsafe(24)
    now_dt = datetime.now().replace(microsecond=0)
    exp_dt = now_dt + timedelta(hours=max(1, min(168, int(ttl_hours or 24))))
    now_s, exp_s = now_dt.isoformat(), exp_dt.isoformat()
    cur = store._exec(
        "INSERT INTO node_invites(name, token_hash, region, capabilities, hub_url, status, created_at, expires_at) "
        "VALUES (?,?,?,?,?,'pending',?,?)",
        (clean_name, _hash_token(raw_token), reg, json.dumps(caps, ensure_ascii=False), clean_hub, now_s, exp_s),
    )
    inv_id = cur.lastrowid
    prompt = build_join_prompt(clean_name, clean_hub, raw_token, region=reg, capabilities=caps, expires_at=exp_s)
    return {
        "ok": True,
        "invite": {
            "id": inv_id,
            "name": clean_name,
            "region": reg,
            "capabilities": caps,
            "hub_url": clean_hub,
            "status": "pending",
            "created_at": now_s,
            "expires_at": exp_s,
        },
        "agent_prompt": prompt,
    }


def list_node_invites(store, limit: int = 20, default_port: int = 8765) -> list[dict]:
    init_schema(store, default_port)
    rows = store._all(
        "SELECT id, name, region, capabilities, hub_url, status, node_id, created_at, expires_at, used_at "
        "FROM node_invites ORDER BY id DESC LIMIT ?",
        (int(limit),),
    )
    now_s = _now()
    for r in rows:
        try:
            r["capabilities"] = json.loads(r.get("capabilities") or "[]")
        except (TypeError, json.JSONDecodeError):
            r["capabilities"] = ["chat"]
        if r["status"] == "pending" and r["expires_at"] < now_s:
            r["status"] = "expired"
    return rows


def revoke_node_invite(store, invite_id: int, default_port: int = 8765) -> bool:
    init_schema(store, default_port)
    return store._exec(
        "UPDATE node_invites SET status='revoked' WHERE id=? AND status='pending'",
        (int(invite_id),),
    ).rowcount > 0


def accept_node_invite(store, raw_token: str, node_url: str, *, region: str = "",
                       capabilities: list[str] | None = None, client_ip: str = "",
                       default_port: int = 8765) -> tuple[int, dict]:
    init_schema(store, default_port)
    tok = (raw_token or "").strip()
    if not tok.startswith("lz_join_") or len(tok) < 20:
        return 401, {"ok": False, "error": "邀请码格式无效"}
    clean_url = _normalize_http_url(node_url)
    if not clean_url:
        return 400, {"ok": False, "error": "节点地址格式无效（需 http:// 或 https://）"}
    host = (urllib.parse.urlparse(clean_url).hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1") and client_ip not in ("", "127.0.0.1", "::1"):
        return 400, {"ok": False, "error": "远程节点不能填写 127.0.0.1/localhost，请填写主节点可访问的局域网、Tailscale 或公网地址"}
    if host.startswith("169.254."):
        return 400, {"ok": False, "error": "169.254.x.x 是链路本地地址，主节点无法路由访问，请先配置 Tailscale 或 Cloudflare Tunnel"}

    want_hash = _hash_token(tok)
    candidates = store._all("SELECT * FROM node_invites WHERE status='pending'")
    matched = None
    for row in candidates:
        if hmac.compare_digest(str(row["token_hash"]), want_hash):
            matched = row
            break
    if not matched:
        return 403, {"ok": False, "error": "邀请码无效、已使用或已撤销"}
    now_s = _now()
    if matched["expires_at"] < now_s:
        store._exec("UPDATE node_invites SET status='expired' WHERE id=? AND status='pending'", (matched["id"],))
        return 403, {"ok": False, "error": "邀请码已过期，请在主节点重新生成"}

    # Atomically claim single-use invite before mutating nodes
    claimed = store._exec(
        "UPDATE node_invites SET status='used', used_at=? WHERE id=? AND status='pending'",
        (now_s, matched["id"]),
    )
    if claimed.rowcount != 1:
        return 409, {"ok": False, "error": "邀请码已被使用"}

    inv_region = matched.get("region") or "auto"
    final_region = region if region in REGION_RANK else (inv_region if inv_region in REGION_RANK else "lan")
    try:
        inv_caps = json.loads(matched.get("capabilities") or "[]")
    except (TypeError, json.JSONDecodeError):
        inv_caps = ["chat"]
    if isinstance(capabilities, list) and capabilities:
        final_caps = [str(c).strip().lower() for c in capabilities if str(c).strip()]
    else:
        final_caps = inv_caps or ["chat"]
    caps_json = json.dumps(final_caps, ensure_ascii=False)

    existing = store._one("SELECT id FROM nodes WHERE url=?", (clean_url,))
    if existing:
        nid = int(existing["id"])
        store._exec(
            "UPDATE nodes SET name=?, region=?, capabilities=?, enabled=1 WHERE id=?",
            (matched["name"], final_region, caps_json, nid),
        )
    else:
        cur = store._exec(
            "INSERT INTO nodes(name, url, region, capabilities, priority, is_primary, enabled, online, created_at) "
            "VALUES (?,?,?,?,10,0,1,0,?)",
            (matched["name"], clean_url, final_region, caps_json, now_s),
        )
        nid = cur.lastrowid
    store._exec("UPDATE node_invites SET node_id=? WHERE id=?", (nid, matched["id"]))
    probed = probe_node(store, nid, timeout=3.0)
    return 200, {
        "ok": True,
        "node_id": nid,
        "name": matched["name"],
        "node": probed,
        "online": bool(probed and probed.get("online")),
        "latency_ms": probed.get("latency_ms") if probed else None,
        "last_error": probed.get("last_error", "") if probed else "",
    }
