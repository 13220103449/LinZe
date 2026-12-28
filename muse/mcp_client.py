"""Zero-dependency MCP (Model Context Protocol) client for stdio and Streamable HTTP servers.

Supports JSON-RPC 2.0 `initialize` -> `notifications/initialized` -> `tools/list` -> `tools/call`.
Dynamically registers discovered tools into LinZe's `Toolbox` as `mcp__<server>__<tool>` while
masking secrets in configs, honoring `allow_tools` / `tool_whitelist`, and defaulting external
MCP tool calls to require user approval (revocable via `always_allow`).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.error
import urllib.request
import uuid
from datetime import datetime

from .redact import redact_secrets, redact_url

PROTOCOL_VERSION = "2024-11-05"
MAX_SERVERS = 30
MAX_TOOLS_PER_SERVER = 60
MCP_TOOL_PREFIX = "mcp__"


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def _slug(raw: str, max_len: int = 20) -> str:
    s = re.sub(r"[^a-z0-9_]+", "_", (raw or "").strip().lower()).strip("_")
    return (s or "srv")[:max_len]


def _tool_name(server_slug: str, raw_tool: str) -> str:
    t = re.sub(r"[^a-zA-Z0-9_-]+", "_", (raw_tool or "tool").strip()).strip("_")
    full = f"{MCP_TOOL_PREFIX}{server_slug}__{t}"
    return full[:64]


def _mask_secret_map(m: dict | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in (m or {}).items():
        s = str(v or "")
        if not s:
            out[str(k)] = ""
        elif len(s) <= 8:
            out[str(k)] = "•••"
        else:
            out[str(k)] = s[:4] + "••••" + s[-4:]
    return out


# ------------------------------------------------------------------ storage
def get_servers(store) -> list[dict]:
    raw = store.get_setting("mcp_servers", [])
    return list(raw) if isinstance(raw, list) else []


def save_servers(store, servers: list[dict]) -> None:
    store.set_setting("mcp_servers", servers)


def public_servers(store) -> list[dict]:
    """Return server list with secrets redacted/masked for UI display."""
    out = []
    for s in get_servers(store):
        tools = s.get("tools") or []
        out.append({
            "id": s["id"],
            "name": s["name"],
            "slug": s.get("slug") or _slug(s["name"]),
            "transport": s.get("transport", "http"),
            "command": s.get("command", ""),
            "args": list(s.get("args") or []),
            "env_keys": sorted((s.get("env") or {}).keys()),
            "env_masked": _mask_secret_map(s.get("env")),
            "url": redact_url(s.get("url", "")),
            "header_keys": sorted((s.get("headers") or {}).keys()),
            "has_auth": bool((s.get("headers") or {}).get("Authorization")),
            "enabled": bool(s.get("enabled", True)),
            "require_approval": bool(s.get("require_approval", True)),
            "tool_count": len(tools),
            "tools": [
                {"name": t.get("name", ""), "registered": _tool_name(s.get("slug") or _slug(s["name"]), t.get("name", "")),
                 "description": (t.get("description") or "")[:160]}
                for t in tools[:MAX_TOOLS_PER_SERVER]
            ],
            "last_synced": s.get("last_synced") or "",
            "last_error": redact_secrets(s.get("last_error") or ""),
        })
    return out


def add_server(store, name: str, transport: str, *, command: str = "", args=None,
               env: dict | None = None, url: str = "", headers: dict | None = None,
               auth_token: str = "", require_approval: bool = True) -> dict:
    name = (name or "").strip()
    if not name:
        return {"ok": False, "error": "服务名称不能为空"}
    tp = (transport or "http").strip().lower()
    if tp not in ("stdio", "http"):
        return {"ok": False, "error": "transport 仅支持 stdio 或 http"}
    servers = get_servers(store)
    if len(servers) >= MAX_SERVERS:
        return {"ok": False, "error": f"MCP 服务数量已达上限（{MAX_SERVERS}）"}
    if tp == "stdio" and not (command or "").strip():
        return {"ok": False, "error": "stdio 模式必须填写启动命令（command）"}
    if tp == "http":
        u = (url or "").strip()
        if not u.startswith(("http://", "https://")):
            return {"ok": False, "error": "http 模式 URL 必须以 http:// 或 https:// 开头"}
    arg_list: list[str] = []
    if isinstance(args, list):
        arg_list = [str(a) for a in args]
    elif isinstance(args, str) and args.strip():
        import shlex
        try:
            arg_list = shlex.split(args)
        except ValueError:
            arg_list = args.split()
    hdrs = {str(k): str(v) for k, v in (headers or {}).items() if str(k).strip()}
    if (auth_token or "").strip() and "Authorization" not in hdrs:
        tok = auth_token.strip()
        hdrs["Authorization"] = tok if tok.lower().startswith("bearer ") else f"Bearer {tok}"
    envs = {str(k): str(v) for k, v in (env or {}).items() if str(k).strip()}
    sid = "mcp_" + uuid.uuid4().hex[:8]
    used_slugs = {s.get("slug") for s in servers}
    base_slug = _slug(name)
    slug = base_slug if base_slug not in used_slugs else f"{base_slug[:14]}_{sid[-4:]}"
    servers.append({
        "id": sid,
        "name": name,
        "slug": slug,
        "transport": tp,
        "command": (command or "").strip(),
        "args": arg_list,
        "env": envs,
        "url": (url or "").strip(),
        "headers": hdrs,
        "enabled": True,
        "require_approval": bool(require_approval),
        "tools": [],
        "last_synced": "",
        "last_error": "",
    })
    save_servers(store, servers)
    return {"ok": True, "id": sid, "servers": public_servers(store)}


def update_server(store, server_id: str, **fields) -> dict:
    servers = get_servers(store)
    for s in servers:
        if s["id"] == server_id:
            if fields.get("name"):
                s["name"] = str(fields["name"]).strip()
            if "enabled" in fields and fields["enabled"] is not None:
                s["enabled"] = bool(fields["enabled"])
            if "require_approval" in fields and fields["require_approval"] is not None:
                s["require_approval"] = bool(fields["require_approval"])
            if "url" in fields and fields["url"]:
                s["url"] = str(fields["url"]).strip()
            if "auth_token" in fields and str(fields["auth_token"] or "").strip():
                tok = str(fields["auth_token"]).strip()
                s.setdefault("headers", {})["Authorization"] = (
                    tok if tok.lower().startswith("bearer ") else f"Bearer {tok}"
                )
            save_servers(store, servers)
            return {"ok": True, "servers": public_servers(store)}
    return {"ok": False, "error": "未找到该 MCP 服务"}


def delete_server(store, server_id: str) -> dict:
    servers = [s for s in get_servers(store) if s["id"] != server_id]
    save_servers(store, servers)
    return {"ok": True, "servers": public_servers(store)}


# ------------------------------------------------------- JSON-RPC transports
def _extract_sse_json(body: str, want_id: int) -> dict:
    """Parse Streamable HTTP SSE response frames and locate matching JSON-RPC id."""
    last_obj: dict | None = None
    for line in body.splitlines():
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            obj = json.loads(payload)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            last_obj = obj
            if obj.get("id") == want_id:
                return obj
    if last_obj is not None:
        return last_obj
    raise RuntimeError("MCP SSE 响应中未找到有效 JSON-RPC 数据")


def _http_rpc(url: str, headers: dict, method: str, params: dict | None,
              req_id: int | None, session_id: str = "", timeout: int = 20) -> tuple[dict | None, str]:
    body: dict = {"jsonrpc": "2.0", "method": method}
    if req_id is not None:
        body["id"] = req_id
    if params is not None:
        body["params"] = params
    req_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    req_headers.update(headers or {})
    if session_id:
        req_headers["Mcp-Session-Id"] = session_id
    req = urllib.request.Request(
        url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers=req_headers, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            new_sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id") or session_id
            raw = resp.read().decode("utf-8", errors="replace").strip()
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if req_id is None or not raw:
                return None, new_sid
            if "event-stream" in ctype or raw.startswith("data:") or "\ndata:" in raw:
                return _extract_sse_json(raw, req_id), new_sid
            return json.loads(raw), new_sid
    except urllib.error.HTTPError as e:
        detail = redact_secrets(e.read().decode("utf-8", errors="replace")[:300])
        raise RuntimeError(f"MCP HTTP {e.code}: {detail}") from e
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"MCP HTTP 连接失败: {redact_secrets(str(e))}") from e


_SAFE_STDIO_ENV_KEYS = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "TMPDIR", "TERM", "NODE_PATH", "VIRTUAL_ENV")


def _stdio_session_call(srv: dict, calls: list[tuple[str, dict | None, int | None]], timeout: int = 25) -> list[dict | None]:
    """Run a bounded sequence of JSON-RPC messages over a stdio MCP subprocess with minimal allowlisted env."""
    env = {k: os.environ[k] for k in _SAFE_STDIO_ENV_KEYS if k in os.environ}
    env.update(srv.get("env") or {})
    cmd = [srv["command"]] + list(srv.get("args") or [])
    proc = subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", env=env,
    )
    results: list[dict | None] = []
    try:
        assert proc.stdin is not None and proc.stdout is not None
        for method, params, req_id in calls:
            msg: dict = {"jsonrpc": "2.0", "method": method}
            if req_id is not None:
                msg["id"] = req_id
            if params is not None:
                msg["params"] = params
            proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            proc.stdin.flush()
            if req_id is None:
                results.append(None)
                continue
            matched = None
            # Read lines skipping server notifications until matching id returns
            for _ in range(200):
                line = proc.stdout.readline()
                if not line:
                    err_txt = (proc.stderr.read() if proc.stderr else "")[:300]
                    raise RuntimeError(f"MCP 进程提前退出：{redact_secrets(err_txt)}")
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(obj, dict) and obj.get("id") == req_id:
                    matched = obj
                    break
            if matched is None:
                raise RuntimeError(f"MCP {method} 未收到匹配响应")
            if matched.get("error"):
                raise RuntimeError(f"MCP {method} 错误: {redact_secrets(str(matched['error'])[:300])}")
            results.append(matched)
    finally:
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if pipe:
                    pipe.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
                proc.wait(timeout=2)
            except Exception:  # noqa: BLE001
                pass
    return results


def _init_params() -> dict:
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "capabilities": {},
        "clientInfo": {"name": "LinZe", "version": "3.10.0"},
    }


def _format_tool_result(res: dict) -> str:
    content = (res.get("result") or {}).get("content")
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                if item.get("type") == "text":
                    parts.append(str(item.get("text") or ""))
                else:
                    parts.append(json.dumps(item, ensure_ascii=False))
            else:
                parts.append(str(item))
        out = "\n".join(p for p in parts if p)
    elif content is not None:
        out = json.dumps(content, ensure_ascii=False)
    else:
        out = json.dumps(res.get("result") or res, ensure_ascii=False)
    if (res.get("result") or {}).get("isError"):
        return f"[MCP 工具报错] {redact_secrets(out[:12000])}"
    return out[:12000]


def discover_tools(srv: dict, timeout: int = 20) -> list[dict]:
    """Connect to an MCP server, negotiate initialize, and return normalized tools/list."""
    tp = srv.get("transport", "http")
    if tp == "stdio":
        res = _stdio_session_call(srv, [
            ("initialize", _init_params(), 1),
            ("notifications/initialized", None, None),
            ("tools/list", {}, 2),
        ], timeout=timeout)
        tools_raw = ((res[2] or {}).get("result") or {}).get("tools") or []
    else:
        _, sid = _http_rpc(srv["url"], srv.get("headers") or {}, "initialize", _init_params(), 1, timeout=timeout)
        try:
            _http_rpc(srv["url"], srv.get("headers") or {}, "notifications/initialized", None, None, sid, timeout=10)
        except Exception:  # noqa: BLE001
            pass
        listed, _ = _http_rpc(srv["url"], srv.get("headers") or {}, "tools/list", {}, 2, sid, timeout=timeout)
        if listed and listed.get("error"):
            raise RuntimeError(f"tools/list 错误: {redact_secrets(str(listed['error'])[:300])}")
        tools_raw = ((listed or {}).get("result") or {}).get("tools") or []
    normalized = []
    for t in tools_raw[:MAX_TOOLS_PER_SERVER]:
        if not isinstance(t, dict) or not t.get("name"):
            continue
        schema = t.get("inputSchema") or {"type": "object", "properties": {}}
        if not isinstance(schema, dict):
            schema = {"type": "object", "properties": {}}
        normalized.append({
            "name": str(t["name"]),
            "description": str(t.get("description") or f"MCP 工具：{t['name']}")[:500],
            "inputSchema": schema,
        })
    return normalized


def call_mcp_tool(srv: dict, tool_name: str, arguments: dict, timeout: int = 30) -> str:
    """Invoke a remote/local MCP tool over stdio or Streamable HTTP."""
    tp = srv.get("transport", "http")
    params = {"name": tool_name, "arguments": arguments if isinstance(arguments, dict) else {}}
    if tp == "stdio":
        res = _stdio_session_call(srv, [
            ("initialize", _init_params(), 1),
            ("notifications/initialized", None, None),
            ("tools/call", params, 2),
        ], timeout=timeout)
        return _format_tool_result(res[2] or {})
    _, sid = _http_rpc(srv["url"], srv.get("headers") or {}, "initialize", _init_params(), 1, timeout=timeout)
    try:
        _http_rpc(srv["url"], srv.get("headers") or {}, "notifications/initialized", None, None, sid, timeout=10)
    except Exception:  # noqa: BLE001
        pass
    out, _ = _http_rpc(srv["url"], srv.get("headers") or {}, "tools/call", params, 2, sid, timeout=timeout)
    if out and out.get("error"):
        raise RuntimeError(f"tools/call 错误: {redact_secrets(str(out['error'])[:300])}")
    return _format_tool_result(out or {})


def refresh_server(store, server_id: str, toolbox=None, timeout: int = 20) -> dict:
    """Refresh discovered tools for one MCP server and sync Toolbox."""
    servers = get_servers(store)
    target = next((s for s in servers if s["id"] == server_id), None)
    if not target:
        return {"ok": False, "error": "未找到该 MCP 服务"}
    try:
        tools = discover_tools(target, timeout=timeout)
        target["tools"] = tools
        target["last_synced"] = _now()
        target["last_error"] = ""
        save_servers(store, servers)
        if toolbox is not None:
            sync_mcp_tools(toolbox, store)
        return {"ok": True, "tool_count": len(tools), "servers": public_servers(store)}
    except Exception as e:  # noqa: BLE001
        target["last_error"] = redact_secrets(str(e))[:300]
        save_servers(store, servers)
        return {"ok": False, "error": target["last_error"], "servers": public_servers(store)}


def sync_mcp_tools(toolbox, store) -> int:
    """Register all enabled cached MCP tools into Toolbox and drop stale ones."""
    from .tools import Tool

    for old_name in [k for k in list(toolbox.tools.keys()) if k.startswith(MCP_TOOL_PREFIX)]:
        del toolbox.tools[old_name]
    count = 0
    for srv in get_servers(store):
        if not srv.get("enabled", True):
            continue
        slug = srv.get("slug") or _slug(srv["name"])
        require_ap = bool(srv.get("require_approval", True))
        srv_snapshot = dict(srv)
        for t in (srv.get("tools") or [])[:MAX_TOOLS_PER_SERVER]:
            raw_name = str(t.get("name") or "")
            if not raw_name:
                continue
            reg_name = _tool_name(slug, raw_name)
            desc = f"[MCP:{srv['name']}] {t.get('description') or raw_name}"
            params = t.get("inputSchema") or {"type": "object", "properties": {}}

            def _make_fn(s_copy: dict, tn: str):
                def _fn(**kwargs) -> str:
                    return call_mcp_tool(s_copy, tn, kwargs)
                return _fn

            def _make_sum(sn: str, tn: str):
                return lambda a: f"调用 MCP 工具 {sn} / {tn}（参数：{redact_secrets(json.dumps(a, ensure_ascii=False))[:140]}）"

            toolbox.add(Tool(
                name=reg_name,
                description=desc,
                parameters=params,
                func=_make_fn(srv_snapshot, raw_name),
                sensitive=require_ap,
                summarize=_make_sum(srv["name"], raw_name),
            ))
            count += 1
    return count


def search_registered_mcp_tools(toolbox, query: str, limit: int = 8) -> list[dict]:
    """Search enabled `mcp__*` tools registered on `toolbox` for progressive disclosure."""
    q = (query or "").strip().lower()
    tokens = [tok for tok in re.split(r"[\s,，、/]+", q) if tok]
    scored: list[tuple[int, dict]] = []
    for name, tool in toolbox.tools.items():
        if not name.startswith(MCP_TOOL_PREFIX) or not tool.enabled:
            continue
        hay = f"{name} {tool.description}".lower()
        score = 0
        if not tokens:
            score = 1
        else:
            for tok in tokens:
                if tok in name.lower():
                    score += 3
                elif tok in hay:
                    score += 1
        if score > 0:
            scored.append((score, {
                "name": name,
                "description": tool.description[:220],
                "parameters": tool.parameters,
            }))
    scored.sort(key=lambda x: (-x[0], x[1]["name"]))
    return [item for _, item in scored[: max(1, min(20, int(limit or 8)))]]
