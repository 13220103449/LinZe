"""Pure-stdlib RFC 6455 WebSocket gateway (server handler + client transport).

Supports:
- Server-side `GET /api/gateway/ws` HTTP/1.1 Upgrade authenticated via `X-LinZe-Node-Token`
  (never leaking node credentials inside query strings).
- Bidirectional JSON messages: server pushes `task` immediately on wake; worker sends
  `heartbeat`, `progress`, `result`, and `ping`.
- Client-side `ws://` / `wss://` connector with clean fallback error classification so
  `muse/worker.py` automatically drops back to HTTPS long-polling when a proxy/CDN rejects Upgrade.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import ssl
import struct
import threading
import time
import urllib.parse
from typing import Any, Callable

WS_MAGIC = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
OP_CONT = 0x0
OP_TEXT = 0x1
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA
MAX_FRAME_BYTES = 4 * 1024 * 1024


class WSUpgradeRejected(RuntimeError):
    """Raised when an upstream proxy or server rejects the WebSocket Upgrade handshake."""


def ws_accept_key(client_key: str) -> str:
    raw = (client_key.strip() + WS_MAGIC).encode("ascii")
    return base64.b64encode(hashlib.sha1(raw).digest()).decode("ascii")


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("WebSocket EOF")
        buf.extend(chunk)
    return bytes(buf)


def ws_send_frame(sock: socket.socket, payload: bytes, opcode: int = OP_TEXT, *, mask: bool = False) -> None:
    if len(payload) > MAX_FRAME_BYTES:
        raise ValueError("WebSocket frame exceeds limit")
    b0 = 0x80 | (opcode & 0x0F)
    mask_bit = 0x80 if mask else 0x00
    length = len(payload)
    if length < 126:
        header = struct.pack("!BB", b0, mask_bit | length)
    elif length < 65536:
        header = struct.pack("!BBH", b0, mask_bit | 126, length)
    else:
        header = struct.pack("!BBQ", b0, mask_bit | 127, length)
    if mask:
        mkey = os.urandom(4)
        masked = bytes(payload[i] ^ mkey[i & 3] for i in range(length))
        sock.sendall(header + mkey + masked)
    else:
        sock.sendall(header + payload)


def ws_send_json(sock: socket.socket, obj: dict[str, Any], *, mask: bool = False, lock: threading.Lock | None = None) -> None:
    raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    if lock is not None:
        with lock:
            ws_send_frame(sock, raw, OP_TEXT, mask=mask)
    else:
        ws_send_frame(sock, raw, OP_TEXT, mask=mask)


def ws_recv_frame(sock: socket.socket) -> tuple[int, bytes]:
    b0, b1 = _recv_exact(sock, 2)
    opcode = b0 & 0x0F
    is_masked = bool(b1 & 0x80)
    length = b1 & 0x7F
    if length == 126:
        (length,) = struct.unpack("!H", _recv_exact(sock, 2))
    elif length == 127:
        (length,) = struct.unpack("!Q", _recv_exact(sock, 8))
    if length > MAX_FRAME_BYTES:
        raise ValueError("WebSocket frame too large")
    mkey = _recv_exact(sock, 4) if is_masked else b""
    data = _recv_exact(sock, length) if length else b""
    if is_masked:
        data = bytes(data[i] ^ mkey[i & 3] for i in range(length))
    return opcode, data


def handle_ws_gateway_upgrade(handler, store, node_row: dict[str, Any]) -> None:
    """Upgrade a verified `/api/gateway/ws` HTTP GET request into a live reverse WebSocket session."""
    from .node_mesh import (
        _apply_profile_to_node,
        _now,
        finish_task_for_node,
        poll_task_for_node,
        report_task_progress,
    )

    upgrade = (handler.headers.get("Upgrade") or "").lower()
    key = (handler.headers.get("Sec-WebSocket-Key") or "").strip()
    if upgrade != "websocket" or not key:
        handler._send(426, {"ok": False, "error": "需要 WebSocket Upgrade 请求头"})
        return

    accept = ws_accept_key(key)
    resp = (
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept}\r\n"
        "\r\n"
    ).encode("ascii")
    sock: socket.socket = handler.connection
    sock.sendall(resp)
    handler.close_connection = True

    nid = int(node_row["id"])
    store._exec("UPDATE nodes SET conn_mode='reverse_ws', online=1, last_heartbeat=? WHERE id=?", (_now(), nid))
    send_lock = threading.Lock()
    stop_ev = threading.Event()
    sock.settimeout(25.0)

    def _dispatcher() -> None:
        while not stop_ev.is_set():
            try:
                task = poll_task_for_node(store, nid, wait_s=4.0)
                if task and not stop_ev.is_set():
                    ws_send_json(sock, {"type": "task", "task": task}, mask=False, lock=send_lock)
            except (OSError, ConnectionError, ValueError):
                stop_ev.set()
                return
            except Exception:  # noqa: BLE001
                stop_ev.wait(0.3)

    disp = threading.Thread(target=_dispatcher, daemon=True)
    disp.start()

    try:
        ws_send_json(sock, {"type": "welcome", "node_id": nid, "transport": "reverse_ws"}, mask=False, lock=send_lock)
        while not stop_ev.is_set():
            try:
                op, data = ws_recv_frame(sock)
            except socket.timeout:
                try:
                    with send_lock:
                        ws_send_frame(sock, b"ping", OP_PING, mask=False)
                except OSError:
                    break
                continue
            if op == OP_CLOSE:
                try:
                    with send_lock:
                        ws_send_frame(sock, b"", OP_CLOSE, mask=False)
                except OSError:
                    pass
                break
            if op == OP_PING:
                with send_lock:
                    ws_send_frame(sock, data, OP_PONG, mask=False)
                continue
            if op == OP_PONG:
                continue
            if op != OP_TEXT:
                continue
            try:
                msg = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            mtype = str(msg.get("type") or "").lower()
            if mtype == "heartbeat":
                prof = msg.get("profile") if isinstance(msg.get("profile"), dict) else {}
                _apply_profile_to_node(store, nid, prof, conn_mode="reverse_ws")
                ws_send_json(sock, {"type": "heartbeat_ack", "ok": True, "ts": _now()}, mask=False, lock=send_lock)
            elif mtype == "progress":
                ok = report_task_progress(
                    store, nid, str(msg.get("task_id") or ""),
                    int(msg.get("progress") or 0), str(msg.get("message") or ""),
                )
                ws_send_json(sock, {"type": "progress_ack", "ok": ok, "task_id": msg.get("task_id")}, mask=False, lock=send_lock)
            elif mtype == "result":
                res = finish_task_for_node(
                    store, nid, str(msg.get("task_id") or ""),
                    ok=bool(msg.get("ok")),
                    result=msg.get("result"),
                    evidence=msg.get("evidence") if isinstance(msg.get("evidence"), list) else None,
                    error=str(msg.get("error") or ""),
                    duration_ms=int(msg.get("duration_ms") or 0),
                )
                ws_send_json(sock, {"type": "result_ack", **res}, mask=False, lock=send_lock)
    except (OSError, ConnectionError, ValueError):
        pass
    finally:
        stop_ev.set()
        disp.join(timeout=1.5)


def ws_connect(hub_url: str, credential: str, *, path: str = "/api/gateway/ws", timeout: float = 10.0) -> socket.socket:
    """Open a pure-stdlib RFC 6455 client connection to `ws://` or `wss://` matching `hub_url`."""
    parsed = urllib.parse.urlparse(hub_url.strip().rstrip("/"))
    use_tls = parsed.scheme in ("https", "wss")
    host = parsed.hostname
    if not host:
        raise WSUpgradeRejected("无效的主节点 URL")
    port = parsed.port or (443 if use_tls else 80)

    raw_sock = socket.create_connection((host, port), timeout=timeout)
    sock: socket.socket = raw_sock
    try:
        if use_tls:
            ctx = ssl.create_default_context()
            sock = ctx.wrap_socket(raw_sock, server_hostname=host)
        sec_key = base64.b64encode(os.urandom(16)).decode("ascii")
        host_hdr = f"{host}:{port}" if parsed.port else host
        from .search_providers import worker_user_agent
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host_hdr}\r\n"
            f"User-Agent: {worker_user_agent('LinZe-Worker')}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {sec_key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            f"X-LinZe-Node-Token: {credential}\r\n"
            "\r\n"
        ).encode("ascii")
        sock.sendall(req)

        # Read HTTP response headers cleanly
        header_bytes = bytearray()
        while b"\r\n\r\n" not in header_bytes:
            chunk = sock.recv(1024)
            if not chunk:
                raise WSUpgradeRejected("WebSocket 握手连接被对端关闭")
            header_bytes.extend(chunk)
            if len(header_bytes) > 16384:
                raise WSUpgradeRejected("WebSocket 握手响应头过大")
        head_text = header_bytes.split(b"\r\n\r\n", 1)[0].decode("latin1")
        lines = head_text.split("\r\n")
        status_line = lines[0] if lines else ""
        if " 101 " not in status_line:
            raise WSUpgradeRejected(f"服务端拒绝 Upgrade：{status_line[:80]}")
        hdrs = {}
        for ln in lines[1:]:
            if ":" in ln:
                k, v = ln.split(":", 1)
                hdrs[k.strip().lower()] = v.strip()
        expected = ws_accept_key(sec_key)
        if hdrs.get("sec-websocket-accept") != expected:
            raise WSUpgradeRejected("Sec-WebSocket-Accept 校验不匹配")
        return sock
    except Exception:
        try:
            sock.close()
        except OSError:
            pass
        raise


def run_ws_worker_session(
    hub_url: str,
    credential: str,
    *,
    profile_fn: Callable[[], dict[str, Any]],
    exec_fn: Callable[[str, dict[str, Any]], dict[str, Any]],
    stop_event: threading.Event,
    heartbeat_interval_s: int = 30,
    on_task_done: Callable[[bool, str], None] | None = None,
) -> dict[str, Any]:
    """Run one persistent WS session. Raises WSUpgradeRejected if WS is unsupported."""
    sock = ws_connect(hub_url, credential, timeout=8.0)
    send_lock = threading.Lock()
    local_stop = threading.Event()
    processed = 0
    sock.settimeout(2.0)

    def _hb() -> None:
        while not local_stop.is_set() and not stop_event.is_set():
            try:
                ws_send_json(sock, {"type": "heartbeat", "profile": profile_fn()}, mask=True, lock=send_lock)
            except OSError:
                local_stop.set()
                return
            local_stop.wait(timeout=max(5, heartbeat_interval_s))

    hb_t = threading.Thread(target=_hb, daemon=True)
    hb_t.start()

    pending_acks: dict[str, dict[str, Any]] = {}
    try:
        while not stop_event.is_set() and not local_stop.is_set():
            try:
                op, data = ws_recv_frame(sock)
            except socket.timeout:
                continue
            if op == OP_CLOSE:
                break
            if op == OP_PING:
                with send_lock:
                    ws_send_frame(sock, data, OP_PONG, mask=True)
                continue
            if op != OP_TEXT:
                continue
            try:
                msg = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            mtype = msg.get("type")
            # LZ-06: Only mark delivered & invoke on_task_done AFTER matching server result_ack!
            if mtype == "result_ack":
                ack_tid = str(msg.get("task_id") or "").strip()
                if ack_tid and msg.get("ok") and ack_tid in pending_acks:
                    info = pending_acks.pop(ack_tid)
                    processed += 1
                    if on_task_done:
                        on_task_done(bool(info["ok"]), str(info["error"] or ""))
                continue
            if mtype == "task" and isinstance(msg.get("task"), dict):
                task = msg["task"]
                tid = str(task.get("task_id") or "")
                t0 = time.monotonic()
                out = exec_fn(str(task.get("action") or ""), task.get("payload") or {})
                dur = int((time.monotonic() - t0) * 1000)
                if tid:
                    pending_acks[tid] = {"ok": bool(out.get("ok")), "error": str(out.get("error") or "")}
                ws_send_json(
                    sock,
                    {
                        "type": "result",
                        "task_id": tid,
                        "ok": bool(out.get("ok")),
                        "result": out,
                        "evidence": out.get("evidence") or [],
                        "error": str(out.get("error") or ""),
                        "duration_ms": dur,
                    },
                    mask=True,
                    lock=send_lock,
                )
    finally:
        local_stop.set()
        try:
            with send_lock:
                ws_send_frame(sock, b"", OP_CLOSE, mask=True)
        except OSError:
            pass
        try:
            sock.close()
        except OSError:
            pass
        hb_t.join(timeout=1.0)
    return {"ok": True, "transport": "reverse_ws", "processed": processed}
