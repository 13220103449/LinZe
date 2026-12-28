"""Lightweight LinZe reverse-connected Worker node (pure stdlib, Python 3.10+).

Requires ZERO public IP, ZERO inbound port, ZERO local database, ZERO LLM API keys.
Connects outbound to the Controller's NodeGateway using HTTPS/HTTP long-polling:
  1. Pair once via single-use invite token -> receives permanent device credential (0600).
  2. Sends heartbeats (every 30s) with real OS/CPU/RAM/disk/capability telemetry.
  3. Long-polls `/api/gateway/poll`, runs allowlisted safe executors, returns evidence.
  4. Exponential backoff reconnect on network blip, hub restart, or sleep/wake.
"""
from __future__ import annotations

import html
import json
import os
import platform
import re
import signal
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from .node_mesh import collect_node_profile, is_safe_public_url

_FORBIDDEN_SECRET_NAMES = (
    ".env", "connection.json", "auth.json", "id_rsa", "id_ed25519",
    "hosts.yml", ".git-credentials", ".npmrc", "worker.json", "config.json",
)


def _strip_tags(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


def _web_search_ddg(query: str, max_results: int = 6) -> dict[str, Any]:
    """Zero-key real web search from this node's own network egress (DuckDuckGo HTML)."""
    q = (query or "").strip()
    if not q:
        return {"ok": False, "error": "搜索词不能为空"}
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(q)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 LinZeWorker/4.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read(512 * 1024).decode("utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:180]}"}
    items: list[dict[str, Any]] = []
    for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', body, re.S):
        href = html.unescape(m.group(1))
        if "uddg=" in href:
            parsed_q = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
            if parsed_q.get("uddg"):
                href = parsed_q["uddg"][0]
        title = _strip_tags(m.group(2))
        if href.startswith(("http://", "https://")) and title:
            items.append({"title": title, "url": href, "snippet": ""})
        if len(items) >= max(1, min(12, int(max_results))):
            break
    return {
        "ok": True,
        "query": q,
        "items": items,
        "evidence": [{"kind": "search_url", "value": x["url"]} for x in items],
    }


def _fetch_url_safe(url: str, max_bytes: int = 200_000) -> dict[str, Any]:
    ok, err = is_safe_public_url(url)
    if not ok:
        return {"ok": False, "error": err}
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 LinZeWorker/4.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read(max_bytes)
            text = raw.decode("utf-8", errors="replace")
            if "<html" in text[:400].lower():
                text = _strip_tags(text)
            return {
                "ok": True,
                "url": url,
                "status": resp.status,
                "content": text[:8000],
                "evidence": [{"kind": "url", "value": url, "http_status": resp.status}],
            }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:180]}"}


def _safe_workspace_path(workspace: Path, rel: str) -> Path | None:
    base = workspace.resolve()
    target = (base / (rel or "").lstrip("/\\")).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return None
    low = target.name.lower()
    if any(sec == low or low.endswith(sec) for sec in _FORBIDDEN_SECRET_NAMES):
        return None
    return target


def execute_worker_action(
    action: str,
    payload: dict[str, Any] | None = None,
    *,
    workspace: str | Path | None = None,
    allow_exec: bool = False,
) -> dict[str, Any]:
    """Allowlisted safe executor for remote worker nodes (no arbitrary shell by default)."""
    p = payload or {}
    act = (action or "").strip().lower()
    if act in ("ping", "health_check", "system_info"):
        prof = collect_node_profile(role="worker", allow_exec=allow_exec)
        return {
            "ok": True,
            "action": act,
            "pong": True,
            "hostname": socket.gethostname(),
            "profile": prof,
            "evidence": [{"kind": "host", "value": f"{socket.gethostname()} ({prof['os_name']} {prof['arch']})"}],
        }
    if act == "web_search":
        return _web_search_ddg(str(p.get("query") or ""), int(p.get("max_results") or 6))
    if act == "fetch_url":
        return _fetch_url_safe(str(p.get("url") or ""))
    if act == "list_dir":
        ws = Path(workspace or (Path.home() / "LinZeWorker")).expanduser()
        ws.mkdir(parents=True, exist_ok=True)
        target = _safe_workspace_path(ws, str(p.get("path") or ""))
        if not target or not target.exists():
            return {"ok": False, "error": "目录不存在或越界访问被拒绝"}
        entries = sorted(x.name for x in target.iterdir() if x.name.lower() not in _FORBIDDEN_SECRET_NAMES)[:200]
        return {"ok": True, "path": str(target), "entries": entries}
    if act == "read_text":
        ws = Path(workspace or (Path.home() / "LinZeWorker")).expanduser()
        target = _safe_workspace_path(ws, str(p.get("path") or ""))
        if not target or not target.is_file():
            return {"ok": False, "error": "文件不存在或访问被拒绝"}
        text = target.read_text(encoding="utf-8", errors="replace")[:16000]
        return {"ok": True, "path": str(target), "content": text}
    return {"ok": False, "error": f"不支持的远程动作：{act}"}


def _http_post_json(url: str, body: dict[str, Any], *, credential: str = "", timeout: float = 30.0) -> tuple[int, dict]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    if credential:
        req.add_header("X-LinZe-Node-Token", credential)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"ok": False, "error": raw[:200]}


def save_worker_config(path: Path, cfg: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def run_worker_loop(
    *,
    hub_url: str = "",
    hub_fallbacks: list[str] | None = None,
    invite_token: str = "",
    config_path: str | Path = "",
    workspace: str | Path = "",
    physical_region: str = "unknown",
    egress_region: str = "unknown",
    transport: str = "auto",  # auto | ws | poll
    allow_exec: bool = False,
    max_concurrent: int = 2,
    stop_event: threading.Event | None = None,
    once: bool = False,
) -> dict[str, Any]:
    """Pair (if needed) and run the reverse-polling Worker loop until stopped."""
    cfg_file = Path(config_path or (Path.home() / ".linze" / "worker.json")).expanduser()
    ws_dir = Path(workspace or (Path.home() / "LinZeWorker")).expanduser()
    ws_dir.mkdir(parents=True, exist_ok=True)
    cfg: dict[str, Any] = {}
    if cfg_file.is_file():
        try:
            cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            cfg = {}

    hub = (hub_url or cfg.get("hub_url") or "").strip().rstrip("/")
    cred = str(cfg.get("node_credential") or "")
    device_id = str(cfg.get("device_id") or f"dev_{uuid.uuid4().hex[:16]}")
    if not hub:
        raise ValueError("缺少主节点地址 (--hub)")
    gw_pool: list[str] = [hub]
    for u in (hub_fallbacks or cfg.get("gateway_urls") or []):
        cu = str(u).strip().rstrip("/")
        if cu and cu not in gw_pool:
            gw_pool.append(cu)
    gw_idx = 0
    mode_pref = (transport or cfg.get("transport") or "auto").strip().lower()
    if mode_pref not in ("auto", "ws", "poll"):
        mode_pref = "auto"

    # Persist device_id early so interrupted pairing can recover using the same invite token
    if not cfg.get("device_id"):
        cfg["device_id"] = device_id
        cfg["hub_url"] = hub
        save_worker_config(cfg_file, cfg)

    start_ts = time.monotonic()
    running_count = 0
    count_lock = threading.Lock()
    last_success_at = ""
    last_error = ""
    hb_interval = int(cfg.get("heartbeat_interval_s") or 30)
    poll_wait = int(cfg.get("poll_wait_s") or 18)
    stopper = stop_event or threading.Event()

    def _profile() -> dict[str, Any]:
        with count_lock:
            rc = running_count
        return collect_node_profile(
            role="worker",
            allow_exec=allow_exec,
            physical_region=physical_region or cfg.get("physical_region") or "unknown",
            egress_region=egress_region or cfg.get("egress_region") or "unknown",
            running_tasks=rc,
            max_concurrent=max_concurrent,
            uptime_s=int(time.monotonic() - start_ts),
            last_success_at=last_success_at,
            last_error=last_error,
        )

    # Pair using invite token if no credential saved yet (or explicit invite given)
    if invite_token or not cred:
        if not invite_token:
            raise ValueError("首次接入需要 --invite 邀请码")
        code, res = _http_post_json(
            f"{hub}/api/gateway/register",
            {"invite_token": invite_token, "device_id": device_id, "conn_mode": "reverse_poll", "profile": _profile()},
            timeout=20.0,
        )
        if code != 200 or not res.get("ok"):
            raise RuntimeError(f"注册失败（HTTP {code}）：{res.get('error', res)}")
        cred = res["node_credential"]
        hb_interval = int(res.get("heartbeat_interval_s") or 30)
        poll_wait = int(res.get("poll_wait_s") or 18)
        if isinstance(res.get("gateway_urls"), list):
            for u in res["gateway_urls"]:
                cu = str(u).strip().rstrip("/")
                if cu and cu not in gw_pool:
                    gw_pool.append(cu)
        cfg.update({
            "hub_url": hub,
            "gateway_urls": gw_pool,
            "device_id": device_id,
            "node_id": res["node_id"],
            "name": res["name"],
            "node_credential": cred,
            "heartbeat_interval_s": hb_interval,
            "poll_wait_s": poll_wait,
            "transport": mode_pref,
            "physical_region": physical_region or cfg.get("physical_region") or "unknown",
            "egress_region": egress_region or cfg.get("egress_region") or "unknown",
        })
        save_worker_config(cfg_file, cfg)
        print(f"[linze-worker] 已配对节点「{res['name']}」(id={res['node_id']}, device={device_id}, 无需公网IP)", flush=True)

    # Try WebSocket/WSS reverse transport first when enabled (auto-falls back to HTTPS long-poll on reject)
    def _try_ws_once(active_hub: str) -> tuple[bool, int]:
        from .ws_gateway import WSUpgradeRejected, run_ws_worker_session

        def _exec_wrap(act: str, pl: dict[str, Any]) -> dict[str, Any]:
            nonlocal running_count
            with count_lock:
                running_count += 1
            try:
                return execute_worker_action(act, pl, workspace=ws_dir, allow_exec=allow_exec)
            finally:
                with count_lock:
                    running_count = max(0, running_count - 1)

        def _on_done(ok: bool, err: str) -> None:
            nonlocal last_success_at, last_error
            if ok:
                last_success_at = time.strftime("%Y-%m-%dT%H:%M:%S")
                last_error = ""
            else:
                last_error = err[:120]

        try:
            res_ws = run_ws_worker_session(
                active_hub, cred,
                profile_fn=_profile,
                exec_fn=_exec_wrap,
                stop_event=stopper,
                heartbeat_interval_s=hb_interval,
                on_task_done=_on_done,
            )
            return True, int(res_ws.get("processed") or 0)
        except WSUpgradeRejected as exc:
            print(f"[linze-worker] WS 升级不可用，自动回退 HTTPS 长轮询：{exc}", flush=True)
            return False, 0
        except Exception as exc:  # noqa: BLE001
            last_error = f"ws: {type(exc).__name__}: {str(exc)[:100]}"
            return False, 0

    # Background heartbeat sender
    def _heartbeat_loop() -> None:
        while not stopper.is_set():
            try:
                _http_post_json(f"{hub}/api/gateway/heartbeat", {"profile": _profile()}, credential=cred, timeout=15.0)
            except Exception:
                pass
            stopper.wait(timeout=max(5, hb_interval))

    hb_thread = threading.Thread(target=_heartbeat_loop, daemon=True)
    hb_thread.start()

    def _poll_interruptible(wait_sec: int) -> tuple[int, dict]:
        holder: dict[str, Any] = {}
        done = threading.Event()

        def _do():
            try:
                c, r = _http_post_json(
                    f"{hub}/api/gateway/poll",
                    {"wait_s": wait_sec},
                    credential=cred,
                    timeout=(10.0 if once else wait_sec + 15.0),
                )
                holder["val"] = (c, r)
            except Exception as exc:  # noqa: BLE001
                holder["err"] = exc
            finally:
                done.set()

        t = threading.Thread(target=_do, daemon=True)
        t.start()
        while not done.is_set():
            if stopper.is_set():
                return 0, {"ok": False, "error": "stopping"}
            done.wait(timeout=0.2)
        if "err" in holder:
            raise holder["err"]
        return holder["val"]

    backoff = 1.0
    processed = 0
    ws_cooldown_until = 0.0
    try:
        while not stopper.is_set():
            hub = gw_pool[gw_idx % len(gw_pool)]
            if not once and mode_pref in ("auto", "ws") and time.monotonic() >= ws_cooldown_until:
                ok_ws, n_ws = _try_ws_once(hub)
                processed += n_ws
                if ok_ws:
                    backoff = 1.0
                    continue
                if mode_pref == "ws":
                    gw_idx = (gw_idx + 1) % len(gw_pool)
                    stopper.wait(timeout=min(backoff, 30.0))
                    backoff = min(backoff * 2.0, 30.0)
                    continue
                # auto mode: fall back to HTTPS long-poll cleanly, retry WS upgrade after 60s
                ws_cooldown_until = time.monotonic() + 60.0
            try:
                code, res = _poll_interruptible(0 if once else poll_wait)
                if stopper.is_set():
                    break
                if code == 401:
                    last_error = "节点凭据已被撤销或失效"
                    print(f"[linze-worker] {last_error}，停止轮询。", flush=True)
                    break
                if code != 200 or not res.get("ok"):
                    last_error = str(res.get("error") or f"HTTP {code}")
                    stopper.wait(timeout=min(backoff, 60.0))
                    backoff = min(backoff * 2.0, 60.0)
                    continue
                backoff = 1.0
                task = res.get("task")
                if not task:
                    if once:
                        break
                    continue
                tid = task["task_id"]
                with count_lock:
                    running_count += 1
                t0 = time.monotonic()
                try:
                    out = execute_worker_action(task["action"], task.get("payload") or {}, workspace=ws_dir, allow_exec=allow_exec)
                    dur = int((time.monotonic() - t0) * 1000)
                    _http_post_json(
                        f"{hub}/api/gateway/result",
                        {
                            "task_id": tid,
                            "ok": bool(out.get("ok")),
                            "result": out,
                            "evidence": out.get("evidence") or [],
                            "error": str(out.get("error") or ""),
                            "duration_ms": dur,
                        },
                        credential=cred,
                        timeout=20.0,
                    )
                    if out.get("ok"):
                        last_success_at = time.strftime("%Y-%m-%dT%H:%M:%S")
                        last_error = ""
                    else:
                        last_error = str(out.get("error") or "")[:120]
                    processed += 1
                finally:
                    with count_lock:
                        running_count = max(0, running_count - 1)
                if once:
                    break
            except Exception as exc:  # noqa: BLE001
                last_error = f"{type(exc).__name__}: {str(exc)[:120]}"
                if once:
                    break
                if len(gw_pool) > 1:
                    gw_idx = (gw_idx + 1) % len(gw_pool)
                stopper.wait(timeout=min(backoff, 60.0))
                backoff = min(backoff * 2.0, 60.0)
    finally:
        stopper.set()
    return {"ok": True, "node_id": cfg.get("node_id"), "device_id": device_id, "processed": processed}


def install_signal_handlers(stopper: threading.Event) -> None:
    def _stop(_sig, _frame):
        stopper.set()
    for sname in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sname, None)
        if sig is not None:
            try:
                signal.signal(sig, _stop)
            except (ValueError, OSError):
                pass
