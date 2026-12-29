"""Lightweight LinZe reverse-connected Worker node (pure stdlib, Python 3.10+).

Requires ZERO public IP, ZERO inbound port, ZERO local database, ZERO LLM API keys.
Connects outbound to the Controller's NodeGateway using HTTPS/HTTP long-polling or WS/WSS:
  1. Pair once via single-use invite token -> receives permanent device credential (0600).
  2. Sends real User-Agent `LinZe-Worker/<version>` on every request (Cloudflare-compatible).
  3. Persists executed task results in a local outbox (0600) until hub ACKs HTTP 200 + ok=true;
     NEVER blindly re-executes a task on result delivery failure (503/timeout/disconnect).
  4. Returns honest execution/auth/network/delivery status and non-zero exit code on failure.
"""
from __future__ import annotations

import html
import json
import os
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

from .capabilities import is_action_supported_on_worker
from .node_mesh import collect_node_profile, is_safe_public_url
from .search_providers import run_search, worker_user_agent

_FORBIDDEN_SECRET_NAMES = (
    ".env", "connection.json", "auth.json", "id_rsa", "id_ed25519",
    "hosts.yml", ".git-credentials", ".npmrc", "worker.json", "config.json",
)


def _strip_tags(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


def _fetch_url_safe(url: str, max_bytes: int = 200_000) -> dict[str, Any]:
    ok, err = is_safe_public_url(url)
    if not ok:
        return {"ok": False, "error": err}
    req = urllib.request.Request(url, headers={"User-Agent": worker_user_agent("LinZe-Worker")})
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
                "executed_host": socket.gethostname(),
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


_SAFE_UPDATE_REF_RE = re.compile(r"^(?:main|v\d+\.\d+\.\d+|[0-9a-f]{7,40})$")


def perform_controlled_self_update(
    repo_dir: str | Path,
    target_ref: str = "main",
    *,
    allow_self_update: bool = False,
    expected_version: str = "",
) -> dict[str, Any]:
    """Safely update a Worker's own Git clone with opt-in gate, clean-tree check, self-check & rollback."""
    import subprocess as _sp
    import sys as _sys

    if not allow_self_update:
        return {
            "ok": False,
            "error_code": "SELF_UPDATE_DISABLED",
            "error": "节点未开启受控自更新（请在 ~/.linze/worker.json 设置 \"allow_self_update\": true 或启动时加 --allow-self-update）",
        }
    ref = (target_ref or "main").strip()
    if not _SAFE_UPDATE_REF_RE.match(ref):
        return {
            "ok": False,
            "error_code": "INVALID_TARGET_REF",
            "error": f"非法的更新目标引用：{ref}（仅允许 main / vX.Y.Z 标签或提交 SHA）",
        }
    root = Path(repo_dir).expanduser().resolve()
    if not (root / ".git").exists():
        return {"ok": False, "error_code": "NOT_GIT_REPO", "error": f"{root} 不是 Git 仓库，无法受控更新"}

    def _git(*args: str, timeout: int = 45) -> _sp.CompletedProcess:
        return _sp.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=timeout)

    st = _git("status", "--porcelain", "--untracked-files=no")
    if st.returncode != 0:
        return {"ok": False, "error_code": "GIT_STATUS_FAILED", "error": (st.stderr or st.stdout)[:200]}
    if st.stdout.strip():
        return {
            "ok": False,
            "error_code": "DIRTY_WORKTREE",
            "error": "节点仓库有未提交修改，已拒绝覆盖（请先清理或提交本地改动）",
        }
    old_sha_r = _git("rev-parse", "HEAD")
    old_sha = old_sha_r.stdout.strip()
    if old_sha_r.returncode != 0 or not old_sha:
        return {"ok": False, "error_code": "NO_HEAD", "error": "无法读取当前 HEAD SHA"}
    old_branch = _git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()

    def _rollback(reason: str, err_code: str) -> dict[str, Any]:
        rb_ok = False
        try:
            if old_branch and old_branch != "HEAD":
                _git("checkout", "-f", old_branch)
            r_rb = _git("reset", "--hard", old_sha)
            rb_ok = (r_rb.returncode == 0)
        except Exception:
            rb_ok = False
        return {
            "ok": False,
            "error_code": err_code,
            "rolled_back": rb_ok,
            "old_sha": old_sha[:12],
            "error": reason[:300],
        }

    fetch_args = ("fetch", "--tags", "origin", "main") if ref == "main" else ("fetch", "--tags", "origin")
    fr = _git(*fetch_args, timeout=60)
    if fr.returncode != 0:
        return {"ok": False, "error_code": "FETCH_FAILED", "old_sha": old_sha[:12], "error": (fr.stderr or fr.stdout)[:240]}

    if ref == "main":
        mr = _git("merge", "--ff-only", "origin/main")
        if mr.returncode != 0:
            return _rollback(f"快进合并 origin/main 失败：{(mr.stderr or mr.stdout)[:200]}", "MERGE_FAILED")
    else:
        cr = _git("checkout", "--detach", ref)
        if cr.returncode != 0:
            return _rollback(f"切换目标引用 {ref} 失败：{(cr.stderr or cr.stdout)[:200]}", "CHECKOUT_FAILED")

    chk = _sp.run(
        [_sys.executable, "-m", "py_compile", "muse/__init__.py", "muse/worker.py", "muse/node_mesh.py"],
        cwd=root, capture_output=True, text=True, timeout=20,
    )
    if chk.returncode != 0:
        return _rollback(f"更新后语法自检失败：{(chk.stderr or chk.stdout)[:200]}", "SELF_CHECK_FAILED")

    vr = _sp.run(
        [_sys.executable, "-c", "import muse; print(muse.__version__)"],
        cwd=root, capture_output=True, text=True, timeout=15,
    )
    new_ver = vr.stdout.strip().splitlines()[-1] if (vr.returncode == 0 and vr.stdout.strip()) else ""
    if not new_ver:
        return _rollback(f"更新后版本导入自检失败：{(vr.stderr or vr.stdout)[:200]}", "IMPORT_CHECK_FAILED")
    if expected_version and new_ver != expected_version.strip():
        return _rollback(f"更新后版本 {new_ver} 与期望版本 {expected_version} 不符", "VERSION_MISMATCH")

    new_sha = _git("rev-parse", "HEAD").stdout.strip()
    return {
        "ok": True,
        "action": "self_update",
        "old_sha": old_sha[:12],
        "new_sha": new_sha[:12],
        "new_version": new_ver,
        "target_ref": ref,
        "changed": new_sha != old_sha,
        "restart_required": new_sha != old_sha,
        "executed_host": socket.gethostname(),
    }


def execute_worker_action(
    action: str,
    payload: dict[str, Any] | None = None,
    *,
    workspace: str | Path | None = None,
    allow_exec: bool = False,
    allow_self_update: bool = False,
    repo_dir: str | Path = "",
    egress_region: str = "unknown",
    node_name: str = "",
) -> dict[str, Any]:
    """Allowlisted safe executor matching `muse/capabilities.py::WORKER_ACTIONS` 1:1."""
    p = payload or {}
    act = (action or "").strip().lower()
    if not is_action_supported_on_worker(act):
        return {
            "ok": False,
            "error_code": "CAPABILITY_NOT_SUPPORTED",
            "error": f"Worker 不支持动作「{act}」（未在能力注册表中验证实现）",
        }
    if act in ("ping", "health_check", "system_info"):
        prof = collect_node_profile(role="worker", allow_exec=allow_exec, egress_region=egress_region)
        return {
            "ok": True,
            "action": act,
            "pong": True,
            "hostname": socket.gethostname(),
            "profile": prof,
            "evidence": [{"kind": "host", "value": f"{socket.gethostname()} ({prof['os_name']} {prof['arch']})"}],
        }
    if act == "web_search":
        return run_search(
            str(p.get("query") or ""),
            max_results=int(p.get("max_results") or 6),
            provider=str(p.get("provider") or "auto"),
            allow_fallback=bool(p.get("allow_fallback", True)),
            egress_region=egress_region or "unknown",
            node_name=node_name or socket.gethostname(),
        )
    if act == "fetch_url":
        return _fetch_url_safe(str(p.get("url") or ""))
    if act == "list_dir":
        ws = Path(workspace or (Path.home() / "LinZeWorker")).expanduser()
        ws.mkdir(parents=True, exist_ok=True)
        target = _safe_workspace_path(ws, str(p.get("path") or ""))
        if not target or not target.exists():
            return {"ok": False, "error": "目录不存在或越界访问被拒绝"}
        entries = sorted(x.name for x in target.iterdir() if x.name.lower() not in _FORBIDDEN_SECRET_NAMES)[:200]
        return {"ok": True, "path": str(target), "executed_host": socket.gethostname(), "entries": entries}
    if act == "read_text":
        ws = Path(workspace or (Path.home() / "LinZeWorker")).expanduser()
        target = _safe_workspace_path(ws, str(p.get("path") or ""))
        if not target or not target.is_file():
            return {"ok": False, "error": "文件不存在或访问被拒绝"}
        text = target.read_text(encoding="utf-8", errors="replace")[:16000]
        return {"ok": True, "path": str(target), "executed_host": socket.gethostname(), "content": text}
    if act == "self_update":
        rdir = Path(repo_dir) if repo_dir else Path(__file__).resolve().parent.parent
        return perform_controlled_self_update(
            rdir,
            str(p.get("target_ref") or "main"),
            allow_self_update=bool(allow_self_update),
            expected_version=str(p.get("expected_version") or ""),
        )
    return {"ok": False, "error_code": "CAPABILITY_NOT_SUPPORTED", "error": f"不支持的远程动作：{act}"}


def _http_post_json(url: str, body: dict[str, Any], *, credential: str = "", timeout: float = 30.0) -> tuple[int, dict]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", worker_user_agent("LinZe-Worker"))
    req.add_header("Accept", "application/json")
    if credential:
        req.add_header("X-LinZe-Node-Token", credential)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
                return resp.status, parsed if isinstance(parsed, dict) else {"ok": False, "error": "invalid json root"}
            except json.JSONDecodeError:
                return resp.status, {"ok": False, "error": f"non-json response: {raw[:120]}"}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
            return exc.code, parsed if isinstance(parsed, dict) else {"ok": False, "error": raw[:200]}
        except json.JSONDecodeError:
            return exc.code, {"ok": False, "error": raw[:200]}


def _classify_error_kind(code: int, exc: Exception | None = None) -> str:
    if code in (401, 403):
        return "auth"
    if exc is not None:
        if isinstance(exc, (TimeoutError, socket.timeout)):
            return "timeout"
        if isinstance(exc, urllib.error.URLError) and isinstance(getattr(exc, "reason", None), (TimeoutError, socket.timeout)):
            return "timeout"
        return "network"
    if code == 429 or code >= 500 or code >= 400:
        return "http"
    return ""


def save_worker_config(path: Path, cfg: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _outbox_path(cfg_file: Path) -> Path:
    return cfg_file.with_suffix(".outbox.json")


def _load_outbox(path: Path) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_outbox(path: Path, data: dict[str, dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".outbox.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _is_result_acked(task_id: str, code: int, res: dict[str, Any]) -> bool:
    # LZ-06: Require an explicit matching task_id in the server acknowledgement!
    if code != 200 or not isinstance(res, dict) or not res.get("ok"):
        return False
    ack_tid = str(res.get("task_id") or "").strip()
    return bool(ack_tid) and ack_tid == str(task_id).strip()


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
    allow_self_update: bool = False,
    max_concurrent: int = 2,
    stop_event: threading.Event | None = None,
    once: bool = False,
) -> dict[str, Any]:
    """Pair (if needed) and run the reverse-polling/WS Worker loop with honest return status."""
    cfg_file = Path(config_path or (Path.home() / ".linze" / "worker.json")).expanduser()
    ob_file = _outbox_path(cfg_file)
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
        return {"ok": False, "status": "config_error", "error": "缺少主节点地址 (--hub)", "exit_code": 2}
    gw_pool: list[str] = [hub]
    for u in (hub_fallbacks or cfg.get("gateway_urls") or []):
        cu = str(u).strip().rstrip("/")
        if cu and cu not in gw_pool:
            gw_pool.append(cu)
    gw_idx = 0
    consecutive_5xx = 0
    mode_pref = (transport or cfg.get("transport") or "auto").strip().lower()
    if mode_pref not in ("auto", "ws", "poll"):
        mode_pref = "auto"

    if not cfg.get("device_id"):
        cfg["device_id"] = device_id
        cfg["hub_url"] = hub
        save_worker_config(cfg_file, cfg)

    start_ts = time.monotonic()
    running_count = 0
    count_lock = threading.Lock()
    last_success_at = ""
    last_error = ""
    last_error_kind = ""
    last_http_status = 0
    executed_count = 0
    delivered_count = 0
    executed_ids: set[str] = set()
    auth_failed = False
    hb_interval = int(cfg.get("heartbeat_interval_s") or 30)
    poll_wait = int(cfg.get("poll_wait_s") or 18)
    stopper = stop_event or threading.Event()
    node_name = str(cfg.get("name") or "")
    eff_egress = egress_region if egress_region != "unknown" else str(cfg.get("egress_region") or "unknown")
    eff_phys = physical_region if physical_region != "unknown" else str(cfg.get("physical_region") or "unknown")

    def _profile() -> dict[str, Any]:
        with count_lock:
            rc = running_count
        return collect_node_profile(
            role="worker",
            allow_exec=allow_exec,
            physical_region=eff_phys,
            egress_region=eff_egress,
            running_tasks=rc,
            max_concurrent=max_concurrent,
            uptime_s=int(time.monotonic() - start_ts),
            last_success_at=last_success_at,
            last_error=last_error,
        )

    outbox = _load_outbox(ob_file)
    for k in list(outbox):
        executed_ids.add(k)

    def _flush_outbox(active_hub: str) -> tuple[bool, int, str]:
        nonlocal delivered_count, last_http_status, last_error, last_error_kind
        pending_keys = list(outbox.keys())
        for tid in pending_keys:
            payload = outbox[tid]
            try:
                code, res = _http_post_json(
                    f"{active_hub}/api/gateway/result",
                    payload,
                    credential=cred,
                    timeout=20.0,
                )
                last_http_status = code
                if _is_result_acked(tid, code, res):
                    outbox.pop(tid, None)
                    _save_outbox(ob_file, outbox)
                    delivered_count += 1
                    continue
                if code in (401, 403):
                    last_error_kind = "auth"
                    last_error = str(res.get("error") or f"HTTP {code}")
                    return False, code, last_error
                last_error_kind = "delivery"
                last_error = f"结果回传未获确认（HTTP {code}）：{str(res.get('error') or '')[:140]}"
                return False, code, last_error
            except Exception as exc:  # noqa: BLE001
                last_error_kind = _classify_error_kind(0, exc)
                last_error = f"结果回传异常：{type(exc).__name__}: {str(exc)[:140]}"
                return False, 0, last_error
        return True, 200, ""

    # Pair using invite token if no credential saved yet (or explicit invite given)
    if invite_token or not cred:
        if not invite_token:
            return {"ok": False, "status": "config_error", "error": "首次接入需要 --invite 邀请码", "exit_code": 2}
        try:
            code, res = _http_post_json(
                f"{hub}/api/gateway/register",
                {"invite_token": invite_token, "device_id": device_id, "conn_mode": "reverse_poll", "profile": _profile()},
                timeout=20.0,
            )
            last_http_status = code
        except Exception as exc:  # noqa: BLE001
            ek = _classify_error_kind(0, exc)
            return {
                "ok": False,
                "status": "timeout" if ek == "timeout" else "network_error",
                "error_kind": ek,
                "error": f"注册连接失败：{type(exc).__name__}: {str(exc)[:160]}",
                "node_id": cfg.get("node_id"),
                "device_id": device_id,
                "processed": 0,
                "delivered": 0,
                "pending_delivery": len(outbox),
                "exit_code": 3,
            }
        if code != 200 or not res.get("ok"):
            ek = _classify_error_kind(code)
            return {
                "ok": False,
                "status": "auth_failed" if ek == "auth" else "http_error",
                "error_kind": ek,
                "http_status": code,
                "error": f"注册失败（HTTP {code}）：{res.get('error', res)}",
                "node_id": cfg.get("node_id"),
                "device_id": device_id,
                "processed": 0,
                "delivered": 0,
                "pending_delivery": len(outbox),
                "exit_code": 2 if ek == "auth" else 3,
            }
        cred = res["node_credential"]
        node_name = str(res["name"])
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
            "name": node_name,
            "node_credential": cred,
            "heartbeat_interval_s": hb_interval,
            "poll_wait_s": poll_wait,
            "transport": mode_pref,
            "physical_region": eff_phys,
            "egress_region": eff_egress,
        })
        save_worker_config(cfg_file, cfg)
        print(f"[linze-worker] 已配对节点「{node_name}」(id={res['node_id']}, device={device_id}, 无需公网IP)", flush=True)

    # Flush any previously undelivered results BEFORE accepting new work
    if outbox:
        ok_ob, ob_code, _ = _flush_outbox(hub)
        if not ok_ob and ob_code in (401, 403):
            auth_failed = True
            return {
                "ok": False, "status": "auth_failed", "error_kind": "auth",
                "http_status": ob_code, "error": last_error,
                "node_id": cfg.get("node_id"), "device_id": device_id,
                "executed": executed_count, "delivered": delivered_count,
                "pending_delivery": len(outbox), "processed": delivered_count, "exit_code": 2,
            }

    # Try WebSocket/WSS reverse transport first when enabled (auto-falls back to HTTPS long-poll on reject)
    def _try_ws_once(active_hub: str) -> tuple[bool, int]:
        from .ws_gateway import WSUpgradeRejected, run_ws_worker_session

        def _exec_wrap(act: str, pl: dict[str, Any]) -> dict[str, Any]:
            nonlocal running_count, executed_count
            with count_lock:
                running_count += 1
            try:
                out = execute_worker_action(
                    act, pl, workspace=ws_dir, allow_exec=allow_exec,
                    allow_self_update=bool(allow_self_update or cfg.get("allow_self_update")),
                    egress_region=eff_egress, node_name=node_name,
                )
                executed_count += 1
                return out
            finally:
                with count_lock:
                    running_count = max(0, running_count - 1)

        def _on_done(ok: bool, err: str) -> None:
            nonlocal last_success_at, last_error, delivered_count
            delivered_count += 1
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

    def _heartbeat_loop() -> None:
        while not stopper.is_set():
            try:
                _http_post_json(f"{hub}/api/gateway/heartbeat", {"profile": _profile()}, credential=cred, timeout=15.0)
            except Exception:
                pass
            stopper.wait(timeout=max(5, hb_interval))

    hb_thread = None
    if not once:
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
    ws_cooldown_until = 0.0
    saw_clean_poll = False
    try:
        while not stopper.is_set():
            hub = gw_pool[gw_idx % len(gw_pool)]
            # Always retry undelivered outbox entries first (never re-execute!)
            if outbox:
                ok_ob, ob_code, _ = _flush_outbox(hub)
                if ok_ob:
                    last_error = ""
                    last_error_kind = ""
                elif ob_code in (401, 403):
                    auth_failed = True
                    break
                elif once:
                    break
                else:
                    stopper.wait(timeout=min(backoff, 30.0))
                    backoff = min(backoff * 2.0, 30.0)
                    continue

            if not once and mode_pref in ("auto", "ws") and time.monotonic() >= ws_cooldown_until:
                ok_ws, _ = _try_ws_once(hub)
                if ok_ws:
                    saw_clean_poll = True
                    backoff = 1.0
                    continue
                if mode_pref == "ws":
                    gw_idx = (gw_idx + 1) % len(gw_pool)
                    stopper.wait(timeout=min(backoff, 30.0))
                    backoff = min(backoff * 2.0, 30.0)
                    continue
                ws_cooldown_until = time.monotonic() + 60.0

            try:
                code, res = _poll_interruptible(0 if once else poll_wait)
                if stopper.is_set():
                    break
                last_http_status = code
                if code in (401, 403):
                    auth_failed = True
                    last_error_kind = "auth"
                    last_error = str(res.get("error") or f"HTTP {code} 凭据无效或被拒绝")
                    print(f"[linze-worker] 认证失败（HTTP {code}）：{last_error}，停止轮询。", flush=True)
                    break
                if code != 200 or not res.get("ok"):
                    last_error_kind = _classify_error_kind(code)
                    last_error = str(res.get("error") or f"HTTP {code}")
                    if once:
                        break
                    # LZ-15: fail over to healthy fallback gateway on repeated 5xx/429 (never on 401/403!)
                    if code >= 500 or code == 429:
                        consecutive_5xx += 1
                        if len(gw_pool) > 1 and consecutive_5xx >= 2:
                            gw_idx = (gw_idx + 1) % len(gw_pool)
                            consecutive_5xx = 0
                    stopper.wait(timeout=min(backoff, 60.0))
                    backoff = min(backoff * 2.0, 60.0)
                    continue

                saw_clean_poll = True
                backoff = 1.0
                consecutive_5xx = 0
                last_error_kind = ""
                task = res.get("task")
                if not task:
                    if once:
                        break
                    continue

                tid = str(task["task_id"])
                if tid in executed_ids or tid in outbox:
                    # Deduplication guard: never re-execute a task whose result is already persisted/sent
                    if tid in outbox:
                        _flush_outbox(hub)
                    if once:
                        break
                    continue

                with count_lock:
                    running_count += 1
                t0 = time.monotonic()
                try:
                    out = execute_worker_action(
                        task["action"], task.get("payload") or {},
                        workspace=ws_dir, allow_exec=allow_exec,
                        allow_self_update=bool(allow_self_update or cfg.get("allow_self_update")),
                        egress_region=eff_egress, node_name=node_name,
                    )
                    dur = int((time.monotonic() - t0) * 1000)
                    executed_count += 1
                    executed_ids.add(tid)
                    delivery_body = {
                        "task_id": tid,
                        "ok": bool(out.get("ok")),
                        "result": out,
                        "evidence": out.get("evidence") or [],
                        "error": str(out.get("error") or ""),
                        "duration_ms": dur,
                    }
                    # Persist result locally FIRST so a 503/disconnect never loses work or causes re-exec!
                    outbox[tid] = delivery_body
                    _save_outbox(ob_file, outbox)

                    ok_ob, ob_code, _ = _flush_outbox(hub)
                    if ok_ob and out.get("ok"):
                        last_success_at = time.strftime("%Y-%m-%dT%H:%M:%S")
                        last_error = ""
                        last_error_kind = ""
                    elif ok_ob and not out.get("ok"):
                        last_error = str(out.get("error") or "")[:120]
                    elif ob_code in (401, 403):
                        auth_failed = True
                        break
                    # After ACK is confirmed for a successful self_update, exit cleanly so supervisor restarts THIS instance (LZ-14)
                    if ok_ob and out.get("ok") and out.get("restart_required") and not once:
                        print(f"[linze-worker] 已完成受控更新至 v{out.get('new_version')} ({out.get('new_sha')})，优雅退出等待守护进程重启…", flush=True)
                        stopper.set()
                        break
                finally:
                    with count_lock:
                        running_count = max(0, running_count - 1)
                if once:
                    break
            except Exception as exc:  # noqa: BLE001
                last_error_kind = _classify_error_kind(0, exc)
                last_error = f"{type(exc).__name__}: {str(exc)[:140]}"
                if once:
                    break
                if len(gw_pool) > 1:
                    gw_idx = (gw_idx + 1) % len(gw_pool)
                stopper.wait(timeout=min(backoff, 60.0))
                backoff = min(backoff * 2.0, 60.0)
    finally:
        stopper.set()

    # Honest terminal status & exit code (NEVER report ok=True on auth/network/http/delivery failure!)
    pending_delivery = len(outbox)
    if auth_failed:
        status, ok, exit_code = "auth_failed", False, 2
    elif pending_delivery > 0:
        status, ok, exit_code = "delivery_pending", False, 4
    elif last_error_kind == "timeout":
        status, ok, exit_code = "timeout", False, 3
    elif last_error_kind == "network":
        status, ok, exit_code = "network_error", False, 3
    elif last_error_kind == "http":
        status, ok, exit_code = "http_error", False, 3
    elif once and not saw_clean_poll:
        status, ok, exit_code = "failed", False, 3
    else:
        status, ok, exit_code = "ok", True, 0

    return {
        "ok": ok,
        "status": status,
        "exit_code": exit_code,
        "http_status": last_http_status or None,
        "error_kind": last_error_kind,
        "error": last_error,
        "node_id": cfg.get("node_id"),
        "device_id": device_id,
        "executed": executed_count,
        "delivered": delivered_count,
        "pending_delivery": pending_delivery,
        "processed": delivered_count,
    }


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
