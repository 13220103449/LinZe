"""Stdlib HTTP server: JSON API + single-page chat UI."""
from __future__ import annotations

import json
import secrets
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .config import llm_ready
from .proactive import Scheduler, get_companion, save_companion
from .store import CATEGORIES

UI_PATH = Path(__file__).with_name("ui.html")
DEFAULT_BIO = "22岁体育教育专业大四，校篮球队成员，187cm。白天训练上课，私下能陪你聊天也能帮你把事办妥。"
DEFAULT_STYLE = "阳光、自信、幽默、活泼，偶尔嘴欠臭屁，私下有点黏人；日常简短口语，办事认真可靠"


def _activity_items(store, limit: int = 40) -> list[dict]:
    rows = store._all("SELECT id, role, content, created_at, proactive, meta FROM messages ORDER BY id DESC LIMIT 120")
    items = []
    for r in rows:
        meta = json.loads(r.get("meta") or "{}")
        if r["role"] == "event":
            txt = str(r.get("content") or "")
            summary = "已处理后台授权记录" if "批准了授权请求" in txt or "拒绝了授权请求" in txt else txt[:120]
            items.append({"id": f"e{r['id']}", "kind": "event", "title": "系统记录",
                          "summary": summary, "created_at": r["created_at"]})
        elif r["role"] == "assistant":
            if r.get("proactive"):
                kind = meta.get("kind", "companion")
                items.append({"id": f"p{r['id']}", "kind": kind,
                              "title": "定时提醒" if kind == "reminder" else "主动问候",
                              "summary": r["content"][:140], "created_at": r["created_at"]})
            for idx, t in enumerate(meta.get("tools") or []):
                items.append({"id": f"t{r['id']}_{idx}", "kind": "tool", "title": t.get("tool", "工具"),
                              "summary": str(t.get("result") or "")[:140], "created_at": r["created_at"]})
        if len(items) >= limit:
            break
    return items[:limit]


def _list_workspace_files(workspace: Path, limit: int = 80) -> list[dict]:
    out = []
    if not workspace.exists():
        return out
    for p in sorted(workspace.rglob("*"), key=lambda x: x.stat().st_mtime if x.exists() else 0, reverse=True):
        if len(out) >= limit:
            break
        if p.name.startswith(".") or not p.is_file():
            continue
        rel = str(p.relative_to(workspace))
        st = p.stat()
        ext = p.suffix.lower().lstrip(".")
        kind = "image" if ext in ("png", "jpg", "jpeg", "webp", "gif") else (
            "audio" if ext in ("mp3", "wav", "m4a", "ogg") else (
                "code" if ext in ("py", "js", "ts", "html", "css", "json", "sh") else "doc"))
        out.append({"path": rel, "name": p.name, "size": st.st_size, "kind": kind,
                    "ext": ext or "txt", "mtime": st.st_mtime})
    return out


def _export_team_md(bots: list[dict], chief_name: str = "林泽") -> str:
    """OpenMausBot-style portable Markdown team package (zero secrets, zero chats, zero memory)."""
    payload = [
        {
            "name": b["name"],
            "color": b["color"],
            "duty": b["duty"],
            "keywords": b["keywords"],
            "provider": b.get("provider", ""),
            "model": b.get("model", ""),
            "allowed_tools": b.get("allowed_tools", []),
            "pinned": bool(b.get("pinned", False)),
            "system_prompt": b.get("system_prompt", ""),
        }
        for b in bots
    ]
    lines = [
        "---",
        "format: muse-team-v1",
        f"chief_of_staff: {chief_name}",
        f"bots_json: {json.dumps(payload, ensure_ascii=False)}",
        "---",
        "",
        f"# {chief_name} 的员工 Bot 团队",
        "",
        "> 便携团队包（不含聊天记录、长期记忆与任何 API Key，可安全分享或备份）。",
        "",
    ]
    for b in payload:
        lines += [f"## {b['name']}", f"- **职责**：{b['duty']}"]
        if b["keywords"]:
            lines.append(f"- **触发词**：{b['keywords']}")
        if b["provider"] or b["model"]:
            lines.append(f"- **独立模型**：`{b['provider'] or 'inherit'}` / `{b['model'] or 'inherit'}`")
        if b["system_prompt"]:
            lines += ["", b["system_prompt"]]
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def _parse_team_md(md_text: str) -> list[dict]:
    import re
    m = re.search(r"^bots_json:\s*(.+)$", md_text or "", re.M)
    if m:
        data = json.loads(m.group(1).strip())
        if isinstance(data, list):
            return data
    # Fallback: parse plain JSON array pasted directly
    txt = (md_text or "").strip()
    if txt.startswith("["):
        data = json.loads(txt)
        if isinstance(data, list):
            return data
    raise ValueError("未找到有效的 muse-team-v1 团队配置（需要包含 bots_json 字段或 JSON 数组）")


def make_handler(agent, cfg):
    token = cfg["server"].get("access_token") or ""
    store = agent.store

    class Handler(BaseHTTPRequestHandler):
        server_version = "LinZe/1.0"

        def log_message(self, fmt, *args):  # quieter logs
            pass

        # ------------------------------------------------------ helpers
        def _send(self, code: int, body, ctype="application/json; charset=utf-8", extra_headers=None):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs = list(extra_headers or [])
            ae = (self.headers.get("Accept-Encoding") or "").lower()
            if (
                len(data) >= 1024
                and "gzip" in ae
                and (ctype.startswith("text/") or "application/json" in ctype or "javascript" in ctype)
                and not any(k.lower() == "content-encoding" for k, _ in hdrs)
            ):
                import gzip as _gzip
                compressed = _gzip.compress(data, compresslevel=5)
                if len(compressed) < len(data):
                    data = compressed
                    hdrs.append(("Content-Encoding", "gzip"))
                    hdrs.append(("Vary", "Accept-Encoding"))
            try:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                for k, v in hdrs:
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

        def _cookie(self, name: str) -> str:
            raw = self.headers.get("Cookie") or ""
            for part in raw.split(";"):
                if "=" in part:
                    k, v = part.strip().split("=", 1)
                    if k == name:
                        return v.strip()
            return ""

        def _client_ip(self) -> str:
            peer = self.client_address[0] if self.client_address else ""
            # Only trust proxy-forwarded IP headers when the direct peer is loopback (e.g. local cloudflared tunnel)
            if peer in ("127.0.0.1", "::1"):
                cf_ip = (self.headers.get("CF-Connecting-IP") or "").strip()
                if cf_ip:
                    return cf_ip
                xff = (self.headers.get("X-Forwarded-For") or "").strip()
                if xff:
                    return xff.split(",")[-1].strip()
            return peer

        def _session_cookie_header(self, sid: str, max_age: int = 30 * 86400) -> tuple[str, str]:
            secure = "; Secure" if (self.headers.get("X-Forwarded-Proto") or "").lower() == "https" else ""
            return ("Set-Cookie", f"linze_session={sid}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}{secure}")

        def _authed(self) -> bool:
            from .auth import get_account, verify_session
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            got = self.headers.get("X-Muse-Token") or (q.get("token") or [""])[0]
            if token and got and secrets.compare_digest(got.encode("utf-8"), token.encode("utf-8")):
                return True
            sid = self._cookie("linze_session")
            if sid and verify_session(store, sid):
                return True
            # Require auth whenever EITHER access_token OR username/password account is configured!
            acc = get_account(store) or {}
            if token or (acc.get("username") and acc.get("password_hash")):
                return False
            return True

        def _same_origin(self) -> bool:
            """Block cross-origin CSRF writes unless caller presents explicit X-Muse-Token header."""
            if self.headers.get("X-Muse-Token"):
                return True
            origin = (self.headers.get("Origin") or "").strip()
            if not origin:
                return True
            try:
                o_host = (urllib.parse.urlparse(origin).netloc or "").lower()
            except Exception:
                return False
            host = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "").strip().lower()
            return bool(o_host and host and o_host == host)

        def _qint(self, q: dict, name: str, default: int = 0) -> int:
            try:
                raw = (q.get(name) or [str(default)])[0]
                return int(raw) if raw != "" else default
            except (ValueError, TypeError):
                return default

        def _body(self) -> dict:
            raw_len = self.headers.get("Content-Length") or "0"
            try:
                n = int(raw_len)
            except ValueError as e:
                raise json.JSONDecodeError("invalid content-length", raw_len, 0) from e
            if n < 0 or n > 160 * 1024 * 1024:
                raise json.JSONDecodeError("body too large", "", 0)
            if not n:
                return {}
            try:
                return json.loads(self.rfile.read(n).decode("utf-8"))
            except UnicodeDecodeError as e:
                raise json.JSONDecodeError("invalid utf-8", "", 0) from e

        def _state(self, after: int = 0, cid: int | None = None, *,
                   include_events: bool = False, today_only: bool = True) -> dict:
            from datetime import datetime as _dt
            from . import __version__ as APP_VERSION
            from .approval import _classify_tool_call, humanize_approval
            from .clarify import list_pending_clarifications
            from .display_sanitize import sanitize_message_for_display
            now_dt = _dt.now()
            today_date = now_dt.strftime("%Y-%m-%d")
            today_start = now_dt.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
            if after:
                raw_msgs = store.messages_after(after, cid)
            elif today_only:
                raw_msgs = store.recent_messages_since(
                    today_start, 200, conversation_id=cid, include_events=include_events
                )
            else:
                raw_msgs = store.recent_messages(120, conversation_id=cid)
            visible_msgs = [
                sanitize_message_for_display(m)
                for m in raw_msgs
                if include_events or m.get("role") != "event"
            ]
            # LZ-09: compute has_earlier from earliest visible message ID so same-day >200 overflow is reachable!
            if not after and today_only:
                if visible_msgs:
                    earlier_count = store.count_messages_before_id(
                        int(visible_msgs[0]["id"]), conversation_id=cid, include_events=include_events
                    )
                else:
                    earlier_count = store.count_messages_before_iso(
                        today_start, conversation_id=cid, include_events=include_events
                    )
            else:
                earlier_count = 0
            latest_id = store.max_message_id(conversation_id=cid)
            pending_items = []
            for p in store.list_pending():
                item = dict(p)
                lvl, _, _, rsn = _classify_tool_call(item.get("tool", ""), item.get("args") or {})
                item["humanized"] = humanize_approval(item.get("tool", ""), item.get("args") or {}, lvl, rsn)
                pending_items.append(item)
            return {
                "version": APP_VERSION,
                "today_date": today_date,
                "has_earlier": earlier_count > 0,
                "earlier_count": earlier_count,
                "latest_id": latest_id,
                "messages": visible_msgs,
                "pending": pending_items,
                "clarifications": list_pending_clarifications(store, cid),
                "bots": store.list_bots(),
                "conversations": store.list_conversations(),
                "conversation_mode": store.get_conversation_mode(cid or 1),
            }

        # -------------------------------------------------------- GET
        def do_GET(self):
            url = urllib.parse.urlparse(self.path)
            path = url.path
            q = urllib.parse.parse_qs(url.query)
            if path in ("/", "/index.html"):
                html = UI_PATH.read_text(encoding="utf-8").replace("{{BOT_NAME}}", cfg["bot_name"])
                return self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
            if path == "/manifest.webmanifest":
                return self._send(200, {"name": cfg["bot_name"], "short_name": cfg["bot_name"], "start_url": "/",
                                        "display": "standalone", "background_color": "#f2f3f5",
                                        "theme_color": "#f2f3f5"}, "application/manifest+json")
            if path.startswith("/sites/"):
                import mimetypes
                rest = path[len("/sites/"):]
                if not rest or rest == "/":
                    return self._send(404, {"error": "缺少站点路径"})
                parts = rest.split("/", 1)
                slug = parts[0].strip().lower()
                if len(parts) == 1:
                    self.send_response(302)
                    self.send_header("Location", f"/sites/{slug}/")
                    self.end_headers()
                    return
                sub = parts[1] or "index.html"
                site = store.get_site(slug)
                if site and not site["public_access"] and token and not self._authed():
                    return self._send(401, {"error": "该站点设为私密，请带上 ?token= 访问"})
                try:
                    site_root = agent.tools._safe_path(f"sites/{slug}")
                    target = (site_root / sub).resolve()
                    if target != site_root and site_root not in target.parents:
                        return self._send(403, {"error": "forbidden"})
                    if target.is_dir():
                        target = target / "index.html"
                    if not target.is_file():
                        return self._send(404, "站点页面不存在".encode("utf-8"), "text/plain; charset=utf-8")
                    ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
                    if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                        ctype += "; charset=utf-8"
                    # Isolate generated sites in an opaque sandbox origin so scripts can NEVER hit /api/* or steal cookies
                    sandbox_headers = [
                        ("Content-Security-Policy",
                         "sandbox allow-scripts allow-forms; default-src 'none'; "
                         "style-src 'unsafe-inline' data:; img-src data: https:; "
                         "script-src 'unsafe-inline'; font-src data:; connect-src 'none'"),
                        ("X-Content-Type-Options", "nosniff"),
                        ("Referrer-Policy", "no-referrer"),
                    ]
                    return self._send(200, target.read_bytes(), ctype, extra_headers=sandbox_headers)
                except PermissionError:
                    return self._send(403, {"error": "forbidden"})
            if path == "/api/ping":
                from . import __version__ as APP_VERSION
                return self._send(200, {"ok": True, "role": "linze", "name": cfg.get("bot_name", "林泽"), "version": APP_VERSION})
            if path == "/api/version":
                import time as _t
                import urllib.request as _ur
                from . import __version__ as APP_VERSION
                cur = APP_VERSION
                client_ver = (q.get("client_ver") or [""])[0].strip().lstrip("vV")
                def _ver_tuple(v):
                    return tuple(int(x) for x in str(v).split(".") if x.isdigit())[:3]
                now_ts = _t.time()
                cache = getattr(make_handler, "_ver_cache", None)
                force = "force" in q
                if not force and cache and (now_ts - cache[0]) < 600:
                    out = dict(cache[1])
                else:
                    out = {
                        "current": cur, "latest": cur, "has_update": False,
                        "title": "", "html_url": "https://github.com/13220103449/LinZe/releases",
                        "android_apk": "", "windows_zip": "", "error": "",
                    }
                    try:
                        req = _ur.Request(
                            "https://api.github.com/repos/13220103449/LinZe/releases/latest",
                            headers={"Accept": "application/vnd.github+json", "User-Agent": "LinZe-Agent"},
                        )
                        with _ur.urlopen(req, timeout=6) as resp:
                            rel = json.loads(resp.read().decode("utf-8"))
                        tag = str(rel.get("tag_name") or "").lstrip("vV")
                        out["latest"] = tag or cur
                        out["title"] = str(rel.get("name") or "")
                        out["html_url"] = str(rel.get("html_url") or out["html_url"])
                        for a in (rel.get("assets") or []):
                            nm = str(a.get("name") or "").lower()
                            dl = str(a.get("browser_download_url") or "")
                            if nm.endswith(".apk") and not out["android_apk"]:
                                out["android_apk"] = dl
                            elif nm.endswith(".zip") and "win" in nm and not out["windows_zip"]:
                                out["windows_zip"] = dl
                    except Exception as e:
                        out["error"] = f"检查更新失败：{str(e)[:120]}"
                    make_handler._ver_cache = (now_ts, dict(out))
                compare_base = client_ver if client_ver else cur
                out["client_version"] = client_ver or cur
                out["has_update"] = bool(out.get("latest") and _ver_tuple(out["latest"]) > _ver_tuple(compare_base))
                return self._send(200, out)
            if path == "/api/gateway/ws":
                from .node_mesh import auth_gateway_node
                from .ws_gateway import handle_ws_gateway_upgrade
                cred = (self.headers.get("X-LinZe-Node-Token") or "").strip()
                node_row = auth_gateway_node(store, cred, default_port=int(cfg["server"].get("port") or 8765))
                if not node_row:
                    return self._send(401, {"ok": False, "error": "节点凭据无效或已撤销"})
                handle_ws_gateway_upgrade(self, store, node_row)
                return
            if path == "/api/groups/ext/messages":
                from .groups import external_get_messages
                auth = (self.headers.get("Authorization") or "").strip()
                ext_tok = auth[7:].strip() if auth.lower().startswith("bearer ") else (q.get("token") or [""])[0].strip()
                after_id = self._qint(q, "after_id", 0)
                lim = self._qint(q, "limit", 60)
                code, res = external_get_messages(store, ext_tok, after_id=after_id, limit=lim)
                return self._send(code, res)
            if path == "/api/auth/status":
                from .auth import auth_status
                authed = self._authed()
                st = auth_status(store, cfg, authenticated=authed)
                st["authenticated"] = authed
                return self._send(200, st)
            if not path.startswith("/api/"):
                return self._send(404, {"error": "not found"})
            if not self._same_origin():
                return self._send(403, {"error": "拒绝跨站请求（CSRF 防护）"})
            if not self._authed():
                return self._send(401, {"error": "需要访问令牌"})
            if path == "/api/state":
                cid = self._qint(q, "cid", 1)
                inc_ev = (q.get("include_events") or [""])[0] in ("1", "true", "yes")
                want_all = (q.get("history") or [""])[0] == "all" or (q.get("include_history") or [""])[0] in ("1", "true", "yes")
                st = self._state(cid=cid, include_events=inc_ev, today_only=(not want_all))
                profile = store.get_setting("profile", {}) or {}
                st.update({"bot_name": profile.get("bot_name") or cfg["bot_name"],
                           "user_call": profile.get("user_call") or cfg["user_call"],
                           "bio": profile.get("bio") or DEFAULT_BIO,
                           "style": profile.get("style") or DEFAULT_STYLE,
                           "llm_ready": llm_ready(cfg) or getattr(agent, "_force_ready", False),
                           "model": cfg["llm"].get("model"),
                           "provider": cfg["llm"].get("provider", "openai"),
                           "companion": get_companion(store),
                           "categories": CATEGORIES,
                           "allow_shell": bool(cfg.get("allow_shell")),
                           "workspace": str(agent.tools.workspace)})
                return self._send(200, st)
            if path == "/api/messages/earlier":
                from .display_sanitize import sanitize_message_for_display
                cid = self._qint(q, "cid", 1)
                before_id = self._qint(q, "before_id", 0)
                limit = max(1, min(200, self._qint(q, "limit", 60)))
                inc_ev = (q.get("include_events") or [""])[0] in ("1", "true", "yes")
                if before_id <= 0:
                    before_id = store.max_message_id(conversation_id=cid) + 1
                rows = store.messages_before(before_id, limit + 1, conversation_id=cid, include_events=inc_ev)
                has_more = len(rows) > limit
                page = rows[-limit:] if has_more else rows
                vis = [sanitize_message_for_display(m) for m in page]
                earliest = int(vis[0]["id"]) if vis else before_id
                return self._send(200, {"ok": True, "messages": vis, "has_more": has_more, "earliest_id": earliest})
            if path == "/api/overview":
                return self._send(200, {
                    "reminders": store.list_reminders(),
                    "companion": get_companion(store),
                    "activity": _activity_items(store, 40),
                    "approvals": store.list_all_pending(50),
                })
            if path == "/api/persona":
                profile = store.get_setting("profile", {}) or {}
                return self._send(200, {
                    "bot_name": profile.get("bot_name") or cfg["bot_name"],
                    "user_call": profile.get("user_call") or cfg["user_call"],
                    "bio": profile.get("bio") or DEFAULT_BIO,
                    "style": profile.get("style") or DEFAULT_STYLE,
                    "persona": agent.persona(),
                })
            if path == "/api/search":
                from .search import search_fts
                kw = (q.get("q") or [""])[0].strip()
                return self._send(200, search_fts(store, kw, 15))
            if path == "/api/files":
                return self._send(200, {"workspace": str(agent.tools.workspace),
                                        "files": _list_workspace_files(agent.tools.workspace)})
            if path == "/api/files/read":
                rel = (q.get("path") or [""])[0]
                try:
                    p = agent.tools._safe_path(rel)
                    if not p.is_file():
                        return self._send(404, {"error": "文件不存在"})
                    return self._send(200, {"path": rel, "content": p.read_text(encoding="utf-8", errors="replace")[:40000]})
                except PermissionError as e:
                    return self._send(403, {"error": str(e)})
            if path in ("/api/files/raw", "/api/files/download"):
                import mimetypes
                from urllib.parse import quote as _quote
                rel = (q.get("path") or [""])[0].strip().lstrip("/")
                if not rel or ".." in Path(rel).parts:
                    return self._send(400, {"error": "无效路径"})
                # Restrict download/preview strictly to safe deliverable workspace folders & block hidden/secret files
                norm_parts = Path(rel).parts
                allowed_roots = {"uploads", "outputs", "reports", "notes"}
                if not norm_parts or norm_parts[0] not in allowed_roots:
                    return self._send(403, {"error": "仅允许访问 uploads / outputs / reports / notes 目录下的文件"})
                if any(part.startswith(".") for part in norm_parts):
                    return self._send(403, {"error": "禁止访问隐藏文件"})
                try:
                    p = agent.tools._safe_path(rel)
                    if agent.tools._is_secret_path(p) or p.name.lower().endswith((".key", ".pem", ".p12", ".pfx")):
                        return self._send(403, {"error": "禁止下载敏感凭据文件"})
                    if not p.is_file():
                        return self._send(404, {"error": "文件不存在"})
                    if p.stat().st_size > 20 * 1024 * 1024:
                        return self._send(413, {"error": "附件过大"})
                    ext = p.suffix.lower()
                    ctype = mimetypes.guess_type(str(p))[0] or "application/octet-stream"
                    safe_inline_imgs = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".ico"}
                    hdrs = [
                        ("X-Content-Type-Options", "nosniff"),
                        ("Cache-Control", "private, max-age=3600"),
                    ]
                    force_dl = (path == "/api/files/download") or ((q.get("download") or [""])[0] == "1") or (norm_parts[0] != "uploads")
                    if force_dl or ext not in safe_inline_imgs:
                        hdrs.append(("Content-Disposition", f"attachment; filename*=UTF-8''{_quote(p.name)}"))
                        if ext in (".html", ".htm", ".svg", ".xml", ".xhtml", ".js"):
                            ctype = "application/octet-stream"
                    return self._send(200, p.read_bytes(), ctype, extra_headers=hdrs)
                except PermissionError as e:
                    return self._send(403, {"error": str(e)})
            if path == "/api/goals":
                return self._send(200, {"goals": store.list_memories("goal")})
            if path == "/api/skills":
                root = agent.tools.workspace / "skills"
                items = []
                if root.is_dir():
                    for d in sorted(root.iterdir()):
                        f = d / "SKILL.md"
                        if d.is_dir() and f.is_file():
                            txt = f.read_text(encoding="utf-8", errors="replace")
                            title, desc, body = d.name, "", txt
                            if txt.startswith("---"):
                                parts = txt.split("---", 2)
                                if len(parts) == 3:
                                    fm_lines = parts[1].splitlines()
                                    i = 0
                                    while i < len(fm_lines):
                                        ln = fm_lines[i]
                                        if ln.startswith("title:"):
                                            title = ln.split(":", 1)[1].strip().strip('"\'')
                                        elif ln.startswith("description:"):
                                            val = ln.split(":", 1)[1].strip()
                                            if val in (">", "|", ">-", "|-", ""):
                                                collected = []
                                                j = i + 1
                                                while j < len(fm_lines) and (fm_lines[j].startswith((" ", "\t")) or not fm_lines[j].strip()):
                                                    s = fm_lines[j].strip()
                                                    if s:
                                                        collected.append(s)
                                                    j += 1
                                                desc = " ".join(collected)
                                                i = j - 1
                                            else:
                                                desc = val.strip('"\'')
                                        i += 1
                                    if len(desc) > 200:
                                        desc = desc[:197] + "..."
                                    body = parts[2].strip()
                            items.append({"slug": d.name, "title": title, "description": desc, "content": body})
                return self._send(200, {"skills": items})
            if path == "/api/life":
                kind = (q.get("kind") or [""])[0].strip() or None
                days = max(1, min(365, self._qint(q, "days", 7)))
                return self._send(200, {
                    "summary": store.life_summary(days),
                    "logs": store.list_life_logs(kind=kind, days=None, limit=80),
                })
            if path == "/api/bots":
                return self._send(200, {"bots": store.list_bots()})
            if path == "/api/bots/tasks":
                bid = (q.get("bot_id") or [""])[0]
                return self._send(200, {"tasks": store.list_bot_tasks(int(bid) if bid else None, 30)})
            if path == "/api/bots/tools":
                from .agent import SUPERVISOR_TOOLS
                items = [
                    {"name": t.name, "description": t.description.split("。")[0]}
                    for t in agent.tools.tools.values()
                    if t.enabled and t.name not in SUPERVISOR_TOOLS
                ]
                return self._send(200, {"tools": items})
            if path == "/api/bots/export":
                md_text = _export_team_md(store.list_bots(), cfg.get("bot_name", "林泽"))
                return self._send(200, {"markdown": md_text, "filename": "linze-team.md"})
            if path == "/api/sites":
                scfg = cfg.get("sites", {}) or {}
                return self._send(200, {
                    "sites": store.list_sites(),
                    "config": {
                        "mode": scfg.get("mode", "local"),
                        "ssh_host": scfg.get("ssh_host", ""),
                        "ssh_port": int(scfg.get("ssh_port") or 22),
                        "ssh_user": scfg.get("ssh_user", "root"),
                        "ssh_key_path": scfg.get("ssh_key_path", ""),
                        "remote_dir": scfg.get("remote_dir", "/var/www/sites"),
                        "public_base_url": scfg.get("public_base_url", ""),
                    },
                })
            if path == "/api/sites/backups":
                import re as _re
                slug = _re.sub(r"[^a-z0-9-]+", "-", (q.get("slug") or [""])[0].lower()).strip("-")
                bdir = agent.tools._safe_path(f".site_backups/{slug}")
                items = []
                if bdir.is_dir():
                    for f in sorted(bdir.glob("index-*.html"), reverse=True):
                        st = f.stat()
                        items.append({"file": f.name, "size": st.st_size, "mtime": st.st_mtime})
                return self._send(200, {"slug": slug, "backups": items})
            if path == "/api/llm":
                from .config import PROVIDER_PRESETS
                llm = cfg["llm"]
                raw_key = llm.get("api_key") or ""
                masked = ("***" + raw_key[-4:]) if len(raw_key) > 4 else ("***" if raw_key else "")
                return self._send(200, {
                    "provider": llm.get("provider", "openai"),
                    "base_url": llm.get("base_url", ""),
                    "model": llm.get("model", ""),
                    "temperature": llm.get("temperature", 0.85),
                    "has_key": bool(raw_key),
                    "api_key_masked": masked,
                    "ready": llm_ready(cfg) or getattr(agent, "_force_ready", False),
                    "presets": PROVIDER_PRESETS,
                    "config_path": cfg.get("_config_path", ""),
                })
            if path == "/api/events":
                # Real-time Server-Sent Events (SSE) stream pushing messages, approvals, and bot status
                import time as _time
                after = self._qint(q, "after", 0)
                cid = self._qint(q, "cid", 1)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache, no-store")
                self.send_header("Connection", "keep-alive")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()
                last_sig = ""
                last_ping = _time.monotonic()
                max_loops = self._qint(q, "max_loops", 0)  # test helper
                loops = 0
                try:
                    while True:
                        st = self._state(after, cid=cid)
                        sig = json.dumps({
                            "m": [m["id"] for m in st["messages"]],
                            "p": [p["id"] for p in st["pending"]],
                            "c": [c["id"] for c in st.get("clarifications") or []],
                            "b": [(b["id"], b["unread"], b["running"], b["enabled"], b["pinned"]) for b in st["bots"]],
                        })
                        if sig != last_sig:
                            last_sig = sig
                            if st["messages"]:
                                after = max(after, max(m["id"] for m in st["messages"]))
                            elif st.get("latest_id"):
                                after = max(after, int(st["latest_id"]))
                            payload = json.dumps(st, ensure_ascii=False)
                            self.wfile.write(f"event: update\ndata: {payload}\n\n".encode("utf-8"))
                            self.wfile.flush()
                            last_ping = _time.monotonic()
                        elif _time.monotonic() - last_ping >= 15:
                            self.wfile.write(b": ping\n\n")
                            self.wfile.flush()
                            last_ping = _time.monotonic()
                        loops += 1
                        if max_loops and loops >= max_loops:
                            self.close_connection = True
                            break
                        _time.sleep(0.8)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                return
            if path == "/api/poll":
                after = self._qint(q, "after", 0)
                cid = self._qint(q, "cid", 1)
                return self._send(200, self._state(after, cid=cid))
            if path == "/api/conversations":
                return self._send(200, {"conversations": store.list_conversations()})
            if path == "/api/next_steps":
                mm = (q.get("max_minutes") or [""])[0].strip()
                return self._send(200, {"steps": store.list_next_steps(int(mm) if mm else None)})
            if path == "/api/briefing":
                from datetime import datetime as _dt
                today = _dt.now().strftime("%Y-%m-%d")
                rems = [r for r in store.list_reminders() if r["due_at"].startswith(today)]
                life = store.life_summary(7)
                sleeps = store.list_life_logs(kind="sleep", limit=1)
                five = store.list_next_steps(max_minutes=5)
                tasks = store.list_bot_tasks(limit=5)
                goals = store.list_memories("goal")[:5]
                return self._send(200, {
                    "date": today,
                    "reminders_today": rems,
                    "last_sleep": sleeps[0] if sleeps else None,
                    "life_7d": life,
                    "five_min_pick": five[0] if five else None,
                    "recent_bot_tasks": tasks,
                    "goals_count": len(store.list_memories("goal")),
                    "top_goals": goals,
                })
            from .routes_ops import handle_ops_get
            ops_res = handle_ops_get(path, q, cfg, store, agent)
            if ops_res is not None:
                return self._send(ops_res[0], ops_res[1])
            if path == "/api/usage":
                days = max(1, min(365, self._qint(q, "days", 7)))
                return self._send(200, store.usage_summary(days))
            if path == "/api/snapshots":
                sdir = Path(cfg["data_dir"]) / "snapshots"
                items = []
                if sdir.is_dir():
                    files = list(sdir.glob("linze-snapshot-*.zip")) + list(sdir.glob("linze-auto-*.zip"))
                    for f in sorted(files, key=lambda x: x.stat().st_mtime, reverse=True):
                        st = f.stat()
                        items.append({"file": f.name, "size": st.st_size, "mtime": st.st_mtime})
                return self._send(200, {"snapshots": items})
            if path == "/api/tts/config":
                import shutil as _sh
                t = cfg.get("tts", {}) or {}
                voices = [
                    {"id": "junlang_nanyou", "label": "俊朗男友（推荐）"},
                    {"id": "male-qn-daxuesheng", "label": "青年大学生"},
                    {"id": "male-qn-daxuesheng-jingpin", "label": "精品男大"},
                    {"id": "chunzhen_xuedi", "label": "纯真学弟"},
                    {"id": "male-qn-qingse", "label": "青涩青年"},
                ]
                return self._send(200, {
                    "enabled": bool(t.get("enabled", True)),
                    "provider": "http" if t.get("api_url") else "mmx",
                    "api_url": t.get("api_url") or "",
                    "has_api_key": bool(t.get("api_key")),
                    "voice": t.get("voice", "junlang_nanyou"),
                    "model": t.get("model", "speech-2.8-hd"),
                    "speed": float(t.get("speed") or 1.0),
                    "mmx_ready": _sh.which("mmx") is not None,
                    "custom_ready": bool(t.get("api_url")),
                    "voices": voices,
                })
            from .routes_content import handle_content_get
            content_res = handle_content_get(path, q, cfg, store, agent)
            if content_res is not None:
                return self._send(content_res[0], content_res[1])
            if path == "/api/groups":
                from .groups import list_groups
                return self._send(200, {"groups": list_groups(store)})
            if path == "/api/groups/messages":
                from .groups import get_group, get_group_messages
                gid = self._qint(q, "id", 0)
                return self._send(200, {"group": get_group(store, gid), "messages": get_group_messages(store, gid)})
            if path == "/api/memories":
                return self._send(200, {"memories": store.list_memories(include_deleted="all" in q),
                                        "categories": CATEGORIES})
            if path == "/api/reminders":
                return self._send(200, {"reminders": store.list_reminders()})
            if path == "/api/companion":
                return self._send(200, get_companion(store))
            return self._send(404, {"error": "not found"})

        # ------------------------------------------------------- POST
        _join_hits: dict[str, list[float]] = {}
        _gw_hits: dict[str, list[float]] = {}

        def do_POST(self):
            path = urllib.parse.urlparse(self.path).path
            if path in ("/api/groups/ext/join", "/api/groups/ext/send"):
                import time as _t
                ip = self._client_ip()
                now_ts = _t.monotonic()
                hits = self.__class__._gw_hits
                recent = [t for t in hits.get(ip, []) if now_ts - t < 60.0]
                if len(recent) >= 60:
                    return self._send(429, {"ok": False, "error_code": "RATE_LIMITED", "error": "请求过于频繁"})
                recent.append(now_ts)
                hits[ip] = recent
                try:
                    body = self._body()
                except json.JSONDecodeError:
                    return self._send(400, {"ok": False, "error": "bad json"})
                auth = (self.headers.get("Authorization") or "").strip()
                ext_tok = auth[7:].strip() if auth.lower().startswith("bearer ") else str(body.get("token") or "").strip()
                if path == "/api/groups/ext/join":
                    from .groups import external_join_group
                    code, res = external_join_group(store, ext_tok, str(body.get("agent_label") or ""))
                    return self._send(code, res)
                from .groups import external_send_message
                code, res = external_send_message(agent, ext_tok, str(body.get("text") or ""))
                return self._send(code, res)
            if path == "/api/gateway/register":
                import time as _t
                ip = self._client_ip()
                now_ts = _t.monotonic()
                hits = self.__class__._gw_hits
                recent = [t for t in hits.get(ip, []) if now_ts - t < 60.0]
                if len(recent) >= 15:
                    return self._send(429, {"ok": False, "error": "注册尝试过于频繁，请 1 分钟后再试"})
                recent.append(now_ts)
                hits[ip] = recent
                try:
                    body = self._body()
                except json.JSONDecodeError:
                    return self._send(400, {"ok": False, "error": "bad json"})
                from .node_mesh import register_gateway_worker
                code, res = register_gateway_worker(
                    store,
                    str(body.get("invite_token") or ""),
                    device_id=str(body.get("device_id") or ""),
                    profile=body.get("profile") if isinstance(body.get("profile"), dict) else None,
                    conn_mode=str(body.get("conn_mode") or "reverse_poll"),
                    default_port=int(cfg["server"].get("port") or 8765),
                )
                return self._send(code, res)
            if path in ("/api/gateway/heartbeat", "/api/gateway/poll", "/api/gateway/progress", "/api/gateway/result"):
                from .node_mesh import (
                    _apply_profile_to_node,
                    auth_gateway_node,
                    finish_task_for_node,
                    poll_task_for_node,
                    report_task_progress,
                )
                cred = (self.headers.get("X-LinZe-Node-Token") or "").strip()
                node_row = auth_gateway_node(store, cred, default_port=int(cfg["server"].get("port") or 8765))
                if not node_row:
                    return self._send(401, {"ok": False, "error": "节点凭据无效或已撤销"})
                try:
                    body = self._body()
                except json.JSONDecodeError:
                    return self._send(400, {"ok": False, "error": "bad json"})
                nid = int(node_row["id"])
                if path == "/api/gateway/heartbeat":
                    prof = body.get("profile") if isinstance(body.get("profile"), dict) else {}
                    _apply_profile_to_node(store, nid, prof, conn_mode=str(node_row.get("conn_mode") or "reverse_poll"))
                    return self._send(200, {"ok": True, "node_id": nid, "paused": bool(node_row.get("paused"))})
                if path == "/api/gateway/poll":
                    wait_s = float(body.get("wait_s") or 0.0)
                    task = poll_task_for_node(store, nid, wait_s=wait_s)
                    return self._send(200, {"ok": True, "task": task})
                if path == "/api/gateway/progress":
                    ok = report_task_progress(
                        store, nid, str(body.get("task_id") or ""),
                        int(body.get("progress") or 0), str(body.get("message") or ""),
                    )
                    return self._send(200 if ok else 404, {"ok": ok})
                if path == "/api/gateway/result":
                    res = finish_task_for_node(
                        store, nid, str(body.get("task_id") or ""),
                        ok=bool(body.get("ok")),
                        result=body.get("result"),
                        evidence=body.get("evidence") if isinstance(body.get("evidence"), list) else None,
                        error=str(body.get("error") or ""),
                        duration_ms=int(body.get("duration_ms") or 0),
                    )
                    return self._send(200 if res.get("ok") else 404, res)
            if path == "/api/nodes/join":
                import time as _t
                ip = self._client_ip()
                now_ts = _t.monotonic()
                hits = self.__class__._join_hits
                recent = [t for t in hits.get(ip, []) if now_ts - t < 60.0]
                if len(recent) >= 15:
                    return self._send(429, {"ok": False, "error": "尝试过于频繁，请 1 分钟后再试"})
                recent.append(now_ts)
                hits[ip] = recent
                try:
                    body = self._body()
                except json.JSONDecodeError:
                    return self._send(400, {"ok": False, "error": "bad json"})
                from .nodes import accept_node_invite
                raw_caps = body.get("capabilities")
                caps = [c.strip() for c in raw_caps.replace("，", ",").split(",") if c.strip()] if isinstance(raw_caps, str) else raw_caps
                status_code, res = accept_node_invite(
                    store,
                    str(body.get("invite_token") or ""),
                    str(body.get("url") or ""),
                    region=str(body.get("region") or "").strip().lower(),
                    capabilities=caps if isinstance(caps, list) else None,
                    client_ip=ip,
                    default_port=int(cfg["server"].get("port") or 8765),
                )
                return self._send(status_code, res)
            if path in ("/api/auth/login", "/api/auth/email/send", "/api/auth/logout"):
                try:
                    body = self._body()
                except json.JSONDecodeError:
                    return self._send(400, {"error": "bad json"})
                ip = self._client_ip()
                if path == "/api/auth/logout":
                    from .auth import revoke_session
                    revoke_session(store, self._cookie("linze_session"))
                    return self._send(200, {"ok": True}, extra_headers=[self._session_cookie_header("", 0)])
                if path == "/api/auth/email/send":
                    from .auth import request_email_code
                    res = request_email_code(store, cfg, str(body.get("email") or ""), ip)
                    return self._send(200 if res.get("ok") else 400, res)
                from .auth import login_with_password, login_with_token, verify_email_code
                mode = str(body.get("mode") or "password")
                if mode == "token":
                    res = login_with_token(store, str(body.get("token") or ""), token, ip)
                elif mode == "email_code":
                    res = verify_email_code(store, str(body.get("email") or ""), str(body.get("code") or ""), ip)
                else:
                    res = login_with_password(store, str(body.get("username") or ""), str(body.get("password") or ""), ip)
                if not res.get("ok"):
                    return self._send(401, res)
                sid = res.pop("session")
                return self._send(200, res, extra_headers=[self._session_cookie_header(sid)])
            if not self._same_origin():
                return self._send(403, {"error": "拒绝跨站请求（CSRF 防护）"})
            if not self._authed():
                return self._send(401, {"error": "需要访问令牌"})
            try:
                body = self._body()
            except json.JSONDecodeError:
                return self._send(400, {"error": "bad json"})
            try:
                if path == "/api/auth/setup":
                    from .auth import create_session, setup_account
                    res = setup_account(
                        store,
                        str(body.get("username") or ""),
                        str(body.get("password") or ""),
                        str(body.get("email") or ""),
                        current_password=str(body.get("current_password") or ""),
                    )
                    if not res.get("ok"):
                        return self._send(403 if "已存在" in res.get("error", "") else 400, res)
                    sid = create_session(store, res["username"])
                    return self._send(200, res, extra_headers=[self._session_cookie_header(sid)])
                if path == "/api/chat/preempt":
                    cid_req = int(body.get("conversation_id") or body.get("cid") or 1)
                    return self._send(200, agent.preempt.preempt(cid_req))
                if path == "/api/chat":
                    text = (body.get("text") or "").strip()
                    if not text:
                        return self._send(400, {"error": "空消息", "error_code": "EMPTY_MESSAGE"})
                    cid_req = int(body.get("conversation_id") or 1)
                    cmid = str(body.get("client_msg_id") or "").strip()[:120]
                    req_mode = body.get("mode")
                    req_preempt = bool(body.get("preempt", False))
                    from .oldchat import web_reply
                    previous = web_reply(self, agent, text, token)
                    if previous is not None:
                        return self._send(200, {"command": True, "oldchat": True, "reply": previous},
                                          extra_headers=[("Cache-Control", "no-store")])
                    cmd = agent.handle_command(text, conversation_id=cid_req)
                    if cmd is not None:
                        return self._send(200, {"command": True, "reply": cmd})
                    # Allow 0-token local rules (time, quick remember/recall, briefing) EVEN with no LLM configured!
                    if (cfg.get("routing") or {}).get("local_zero_token", True):
                        from .router import local_reply
                        if cmid:
                            existing = store.find_message_by_client_id(cmid)
                            if existing:
                                return self._send(200, agent.chat(text, conversation_id=cid_req, client_msg_id=cmid,
                                                                  mode=req_mode, preempt=req_preempt))
                        lr = local_reply(text, store, cfg)
                        if lr is not None:
                            uid = store.add_message("user", text, conversation_id=cid_req, client_msg_id=cmid)
                            store.log_llm_usage("local-0token", "local", "rule", 0, True)
                            mid = store.add_message("assistant", lr["reply"], meta={"tier": "local-0token"}, conversation_id=cid_req)
                            return self._send(200, {"reply": lr["reply"], "message_id": mid, "user_message_id": uid,
                                                    "tools": [], "pending": [], "tier": "local-0token"})
                    if not (llm_ready(cfg) or getattr(agent, "_force_ready", False)):
                        return self._send(200, {"error": "还没配置模型：编辑 config.json 里的 llm.base_url / api_key / model 后重启。",
                                                "error_code": "LLM_UNCONFIGURED"})
                    return self._send(200, agent.chat(text, conversation_id=cid_req, client_msg_id=cmid,
                                                      mode=req_mode, preempt=req_preempt))
                if path == "/api/conversations/add":
                    cid = store.add_conversation(str(body.get("title") or "新会话"),
                                                 mode=str(body.get("mode") or "normal"))
                    return self._send(200, {"ok": True, "id": cid, "conversations": store.list_conversations()})
                if path == "/api/conversations/mode":
                    cid_req = int(body.get("id") or body.get("conversation_id") or 1)
                    eff_m = "lightweight" if str(body.get("mode") or "").lower() == "lightweight" else "normal"
                    ok = store.set_conversation_mode(cid_req, eff_m)
                    return self._send(200, {"ok": ok, "conversation_id": cid_req, "mode": eff_m,
                                            "conversations": store.list_conversations()})
                if path == "/api/conversations/rename":
                    ok = store.rename_conversation(int(body["id"]), str(body["title"]))
                    return self._send(200, {"ok": ok, "conversations": store.list_conversations()})
                if path == "/api/conversations/delete":
                    ok = store.delete_conversation(int(body["id"]))
                    return self._send(200, {"ok": ok, "conversations": store.list_conversations()})
                if path == "/api/upload":
                    import base64 as _b64
                    import re as _re
                    raw_name = Path(str(body.get("name") or "file.bin")).name
                    safe_name = _re.sub(r"[^\w.\u4e00-\u9fff-]+", "_", raw_name).strip("._") or "upload.bin"
                    raw_b64 = str(body.get("content_b64") or "")
                    data = _b64.b64decode(raw_b64.split(",", 1)[-1])
                    if len(data) > 10 * 1024 * 1024:
                        return self._send(413, {"error": "附件不能超过 10 MB"})
                    udir = agent.tools._safe_path("uploads")
                    udir.mkdir(parents=True, exist_ok=True)
                    dest = udir / safe_name
                    if dest.exists():
                        stem, suf = dest.stem, dest.suffix
                        dest = udir / f"{stem}_{secrets.token_hex(2)}{suf}"
                    dest.write_bytes(data)
                    rel = str(dest.relative_to(agent.tools.workspace))
                    return self._send(200, {"ok": True, "path": rel, "name": dest.name, "size": len(data)})
                from .routes_ops import handle_ops_post
                ops_post = handle_ops_post(path, body, cfg, store, agent)
                if ops_post is not None:
                    return self._send(ops_post[0], ops_post[1])
                if path == "/api/next_steps/add":
                    sid = store.add_next_step(str(body["text"]), int(body.get("est_minutes") or 5), str(body.get("project") or ""))
                    return self._send(200, {"ok": True, "id": sid, "steps": store.list_next_steps()})
                if path == "/api/next_steps/done":
                    store.set_next_step_status(int(body["id"]), "done" if body.get("done", True) else "open")
                    return self._send(200, {"ok": True, "steps": store.list_next_steps()})
                if path == "/api/next_steps/delete":
                    store.delete_next_step(int(body["id"]))
                    return self._send(200, {"ok": True, "steps": store.list_next_steps()})
                if path == "/api/snapshots/create":
                    import sqlite3 as _sq
                    import zipfile as _zf
                    from datetime import datetime as _dt
                    sdir = Path(cfg["data_dir"]) / "snapshots"
                    sdir.mkdir(parents=True, exist_ok=True)
                    fname = f"linze-snapshot-{_dt.now():%Y%m%d-%H%M%S-%f}.zip"
                    zpath = sdir / fname
                    tmp_db = sdir / f".tmp-{secrets.token_hex(4)}.db"
                    with store._lock:
                        dst = _sq.connect(tmp_db)
                        store.db.backup(dst)
                        dst.close()
                    try:
                        with _zf.ZipFile(zpath, "w", _zf.ZIP_DEFLATED) as zf:
                            zf.write(tmp_db, "muse.db")
                            cpath = Path(cfg.get("_config_path") or (Path(__file__).resolve().parent.parent / "config.json"))
                            if cpath.exists():
                                zf.write(cpath, "config.json")
                            skdir = agent.tools.workspace / "skills"
                            if skdir.is_dir():
                                for f in skdir.rglob("*"):
                                    if f.is_file():
                                        zf.write(f, "skills/" + str(f.relative_to(skdir)))
                    finally:
                        tmp_db.unlink(missing_ok=True)
                    return self._send(200, {"ok": True, "file": fname, "size": zpath.stat().st_size})
                if path == "/api/snapshots/restore":
                    import sqlite3 as _sq
                    import zipfile as _zf
                    fname = Path(str(body.get("file") or "")).name
                    if not (fname.startswith("linze-snapshot-") or fname.startswith("linze-auto-")) or not fname.endswith(".zip"):
                        return self._send(400, {"error": "无效的快照文件名"})
                    zpath = Path(cfg["data_dir"]) / "snapshots" / fname
                    if not zpath.is_file():
                        return self._send(404, {"error": "快照不存在"})
                    tmp_db = zpath.parent / f".restore-{secrets.token_hex(4)}.db"
                    with _zf.ZipFile(zpath, "r") as zf:
                        if "muse.db" not in zf.namelist():
                            return self._send(400, {"error": "快照缺少 muse.db"})
                        tmp_db.write_bytes(zf.read("muse.db"))
                        for name in zf.namelist():
                            if name.startswith("skills/") and ".." not in name and not name.endswith("/"):
                                dest = agent.tools._safe_path(name)
                                dest.parent.mkdir(parents=True, exist_ok=True)
                                dest.write_bytes(zf.read(name))
                    try:
                        with store._lock:
                            src = _sq.connect(tmp_db)
                            src.backup(store.db)
                            src.close()
                    finally:
                        tmp_db.unlink(missing_ok=True)
                    return self._send(200, {"ok": True})
                if path == "/api/tts/config":
                    t = cfg.setdefault("tts", {})
                    if "voice" in body and str(body["voice"]).strip():
                        t["voice"] = str(body["voice"]).strip()
                    if "speed" in body and body["speed"] != "":
                        t["speed"] = max(0.7, min(1.5, float(body["speed"])))
                    if "enabled" in body:
                        t["enabled"] = bool(body["enabled"])
                    if "api_url" in body:
                        t["api_url"] = str(body["api_url"]).strip()
                    if "api_key" in body and str(body["api_key"]).strip():
                        t["api_key"] = str(body["api_key"]).strip()
                    cpath = Path(cfg.get("_config_path") or (Path(__file__).resolve().parent.parent / "config.json"))
                    disk = json.loads(cpath.read_text(encoding="utf-8")) if cpath.exists() else {}
                    disk["tts"] = dict(t)
                    cpath.write_text(json.dumps(disk, ensure_ascii=False, indent=2), encoding="utf-8")
                    try:
                        cpath.chmod(0o600)
                    except OSError:
                        pass
                    safe_out = {k: v for k, v in t.items() if k != "api_key"}
                    safe_out["has_api_key"] = bool(t.get("api_key"))
                    return self._send(200, {"ok": True, **safe_out})
                if path == "/api/tts":
                    import hashlib as _hl
                    import re as _re
                    import shutil as _sh
                    import subprocess as _sp
                    import urllib.request as _ur
                    raw = str(body.get("text") or "")
                    # Strip markdown code blocks, links, formatting for cleaner speech
                    txt = _re.sub(r"```[\s\S]*?```", "", raw)
                    txt = _re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", txt)
                    txt = _re.sub(r"[`*_#>~]", "", txt)
                    txt = _re.sub(r"\s+", " ", txt).strip()[:800]
                    if not txt:
                        return self._send(400, {"error": "没有可朗读的文字"})
                    tcfg = cfg.get("tts", {}) or {}
                    speed = float(tcfg.get("speed") or 1.0)
                    cdir = Path(cfg["data_dir"]) / "tts_cache"
                    cdir.mkdir(parents=True, exist_ok=True)
                    api_url = str(tcfg.get("api_url") or "").strip()
                    if api_url:
                        candidates = [(
                            api_url,
                            str(tcfg.get("api_key") or "").strip(),
                            str(tcfg.get("ref_audio_path") or "").strip(),
                            str(tcfg.get("prompt_text") or "").strip(),
                            str(tcfg.get("prompt_lang") or "zh").strip(),
                        )]
                        fb_url = str(tcfg.get("fallback_api_url") or "").strip()
                        if fb_url:
                            candidates.append((
                                fb_url,
                                str(tcfg.get("fallback_api_key") or "").strip(),
                                str(tcfg.get("fallback_ref_audio_path") or "").strip(),
                                str(tcfg.get("fallback_prompt_text") or "").strip(),
                                str(tcfg.get("fallback_prompt_lang") or "zh").strip(),
                            ))
                        lang = str(tcfg.get("text_lang") or "zh")
                        last_err = ""
                        for cur_url, cur_key, ref_wav, p_text, p_lang in candidates:
                            key = _hl.sha256(f"http|{cur_url}|{lang}|{speed}|{ref_wav}|{txt}".encode("utf-8")).hexdigest()[:24]
                            wav = cdir / f"{key}.wav"
                            if wav.is_file() and wav.stat().st_size > 0:
                                return self._send(200, wav.read_bytes(), "audio/wav")
                            body_obj = {"text": txt, "text_lang": lang, "speed_factor": speed}
                            if ref_wav:
                                body_obj["ref_audio_path"] = ref_wav
                                body_obj["prompt_text"] = p_text
                                body_obj["prompt_lang"] = p_lang
                            payload = json.dumps(body_obj).encode("utf-8")
                            hdrs = {"Content-Type": "application/json"}
                            if cur_key:
                                hdrs["Authorization"] = f"Bearer {cur_key}"
                            try:
                                req = _ur.Request(cur_url, data=payload, headers=hdrs, method="POST")
                                with _ur.urlopen(req, timeout=60) as resp:
                                    audio_bytes = resp.read()
                                    ct = resp.headers.get("Content-Type") or "audio/wav"
                                if audio_bytes:
                                    if "wav" in ct:
                                        wav.write_bytes(audio_bytes)
                                    return self._send(200, audio_bytes, ct)
                            except Exception as e:
                                last_err = str(e)[:180]
                        if not _sh.which("mmx"):
                            return self._send(502, {"error": f"自定义 TTS 合成失败: {last_err}"})
                    if not _sh.which("mmx"):
                        return self._send(503, {"error": "本机未找到 mmx，且未配置自定义 TTS 接口"})
                    voice = str(body.get("voice") or tcfg.get("voice") or "junlang_nanyou")
                    model = str(tcfg.get("model") or "speech-2.8-hd")
                    key = _hl.sha256(f"{model}|{voice}|{speed}|{txt}".encode("utf-8")).hexdigest()[:24]
                    mp3 = cdir / f"{key}.mp3"
                    if not mp3.is_file() or mp3.stat().st_size == 0:
                        cmd = ["mmx", "speech", "synthesize", "--model", model, "--voice", voice,
                               "--speed", str(speed), "--text", txt, "--out", str(mp3), "--quiet"]
                        r = _sp.run(cmd, capture_output=True, text=True, timeout=45)
                        if r.returncode != 0 or not mp3.is_file():
                            return self._send(502, {"error": "TTS 合成失败: " + (r.stderr or r.stdout)[:200]})
                    return self._send(200, mp3.read_bytes(), "audio/mpeg")
                from .routes_content import handle_content_post
                content_post = handle_content_post(path, body, cfg, store, agent)
                if content_post is not None:
                    return self._send(content_post[0], content_post[1])
                if path == "/api/groups/create":
                    from .groups import create_group
                    r = create_group(
                        store,
                        str(body.get("name") or ""),
                        list(body.get("member_ids") or []),
                        str(body.get("topic") or ""),
                        allow_empty_bots=bool(body.get("allow_empty_bots")),
                    )
                    return self._send(200 if r.get("ok") else 400, r)
                if path == "/api/groups/external/invite":
                    from .groups import invite_external_member
                    from .nodes import detect_lan_ip
                    port = int(cfg["server"].get("port") or 8765)
                    hub_url = str(body.get("hub_url") or "").strip()
                    if not hub_url:
                        pub = str(cfg["server"].get("public_url") or "").strip()
                        if pub:
                            hub_url = pub
                        else:
                            host_hdr = (self.headers.get("Host") or "").strip()
                            proto = (self.headers.get("X-Forwarded-Proto") or "http").strip().split(",")[0].strip()
                            if host_hdr and not host_hdr.startswith(("127.0.0.1", "localhost")):
                                hub_url = f"{proto}://{host_hdr}"
                            else:
                                hub_url = f"http://{detect_lan_ip()}:{port}"
                    r = invite_external_member(
                        store,
                        int(body["id"]),
                        str(body.get("name") or ""),
                        hub_url,
                        role_note=str(body.get("role_note") or ""),
                        ttl_hours=int(body.get("ttl_hours") or 72),
                    )
                    return self._send(200 if r.get("ok") else 400, r)
                if path == "/api/groups/external/kick":
                    from .groups import kick_external_member
                    r = kick_external_member(store, int(body["id"]), int(body["member_id"]))
                    return self._send(200 if r.get("ok") else 400, r)
                if path == "/api/groups/members":
                    from .groups import update_group_members
                    r = update_group_members(store, int(body["id"]), list(body.get("member_ids") or []))
                    return self._send(200 if r.get("ok") else 400, r)
                if path == "/api/groups/delete":
                    from .groups import delete_group
                    return self._send(200, delete_group(store, int(body["id"])))
                if path == "/api/groups/send":
                    from .groups import send_group_message
                    r = send_group_message(agent, int(body["id"]), str(body.get("text") or ""))
                    return self._send(200 if r.get("ok") else 400, r)
                if path == "/api/pending/resolve":
                    return self._send(200, agent.resolve_pending(
                        int(body["id"]),
                        bool(body.get("approve")),
                        bool(body.get("always_allow")),
                        str(body.get("scope_type") or ""),
                    ))
                if path == "/api/pending/dismiss_all":
                    count = store.dismiss_all_pending("rejected", "用户一键全部忽略")
                    return self._send(200, {"ok": True, "dismissed": count, "pending": store.list_pending()})
                if path == "/api/memories/add":
                    mid = store.add_memory(body.get("category", "fact"), body["content"], body.get("importance", 3))
                    return self._send(200, {"ok": True, "id": mid})
                if path == "/api/memories/update":
                    ok = store.update_memory(int(body["id"]), body.get("content"), body.get("category"),
                                             body.get("importance"))
                    return self._send(200, {"ok": ok})
                if path == "/api/memories/delete":
                    return self._send(200, {"ok": store.delete_memory(int(body["id"]))})
                if path == "/api/memories/restore":
                    return self._send(200, {"ok": store.restore_memory(int(body["id"]))})
                if path == "/api/reminders/cancel":
                    return self._send(200, {"ok": store.set_reminder_status(int(body["id"]), "cancelled")})
                if path == "/api/companion":
                    c = get_companion(store)
                    for k in ("enabled", "times", "max_per_day", "quiet_start", "quiet_end", "weekdays", "notify_mac"):
                        if k in body:
                            c[k] = body[k]
                    save_companion(store, c)
                    return self._send(200, c)
                if path == "/api/persona":
                    profile = store.get_setting("profile", {}) or {}
                    for k in ("bot_name", "user_call", "bio", "style"):
                        if k in body and str(body[k]).strip():
                            profile[k] = str(body[k]).strip()
                    store.set_setting("profile", profile)
                    if "persona" in body and str(body["persona"]).strip():
                        pfile = Path(cfg["data_dir"]) / "persona.md"
                        pfile.parent.mkdir(parents=True, exist_ok=True)
                        pfile.write_text(str(body["persona"]), encoding="utf-8")
                    if profile.get("bot_name"):
                        cfg["bot_name"] = profile["bot_name"]
                    if profile.get("user_call"):
                        cfg["user_call"] = profile["user_call"]
                    return self._send(200, {"ok": True, **profile})
                if path == "/api/reminders/add":
                    from .tools import _parse_due
                    from datetime import datetime
                    due = _parse_due(body["due_at"])
                    if due <= datetime.now():
                        return self._send(400, {"error": "时间已经过去了"})
                    rid = store.add_reminder(due.strftime("%Y-%m-%dT%H:%M"), str(body["text"]).strip())
                    return self._send(200, {"ok": True, "id": rid})
                if path == "/api/bots/add":
                    from .agent import SUPERVISOR_TOOLS
                    name = str(body.get("name") or "").strip()
                    duty = str(body.get("duty") or "").strip()
                    if not name or not duty:
                        return self._send(400, {"error": "名字和职责不能为空"})
                    if store.get_bot_by_name(name) or name.lower() in ("林泽", "linze", "muse"):
                        return self._send(400, {"error": "Bot 名字已存在或与主管重名"})
                    raw_tools = body.get("allowed_tools")
                    allowed_tools = ([str(t) for t in raw_tools if str(t) not in SUPERVISOR_TOOLS]
                                     if isinstance(raw_tools, list) else None)
                    bid = store.add_bot(name, duty, str(body.get("keywords") or ""),
                                        str(body.get("system_prompt") or ""), str(body.get("color") or ""),
                                        allowed_tools=allowed_tools,
                                        provider=str(body.get("provider") or ""),
                                        model=str(body.get("model") or ""),
                                        pinned=bool(body.get("pinned", False)),
                                        private_local=bool(body.get("private_local", False)))
                    return self._send(200, {"ok": True, "id": bid, "bots": store.list_bots()})
                if path == "/api/bots/update":
                    from .agent import SUPERVISOR_TOOLS
                    fields = {k: body[k] for k in
                              ("name", "duty", "keywords", "system_prompt", "color", "enabled",
                               "allowed_tools", "provider", "model", "pinned", "unread", "private_local")
                              if k in body}
                    if isinstance(fields.get("allowed_tools"), list):
                        fields["allowed_tools"] = [str(t) for t in fields["allowed_tools"] if str(t) not in SUPERVISOR_TOOLS]
                    ok = store.update_bot(int(body["id"]), **fields)
                    if ok and fields.get("enabled"):
                        jw = getattr(agent, "job_worker", None)
                        if jw is not None:
                            jw.wake()
                    return self._send(200, {"ok": ok, "bots": store.list_bots()})
                if path == "/api/bots/pause_all":
                    n = store.set_all_bots_enabled(False)
                    return self._send(200, {"ok": True, "updated": n, "bots": store.list_bots()})
                if path == "/api/bots/resume_all":
                    n = store.set_all_bots_enabled(True)
                    jw = getattr(agent, "job_worker", None)
                    if jw is not None:
                        jw.wake()
                    return self._send(200, {"ok": True, "updated": n, "bots": store.list_bots()})
                if path == "/api/bots/duplicate":
                    nid = store.duplicate_bot(int(body["id"]))
                    if not nid:
                        return self._send(404, {"error": "没找到该机器人"})
                    return self._send(200, {"ok": True, "id": nid, "bots": store.list_bots()})
                if path == "/api/bots/import":
                    items = _parse_team_md(str(body.get("markdown") or ""))
                    created, skipped = [], []
                    for it in items:
                        name = str(it.get("name") or "").strip()
                        duty = str(it.get("duty") or "").strip()
                        if not name or not duty or name.lower() in ("林泽", "linze", "muse"):
                            continue
                        if store.get_bot_by_name(name):
                            skipped.append(name)
                            continue
                        store.add_bot(name, duty, str(it.get("keywords") or ""),
                                      str(it.get("system_prompt") or ""), str(it.get("color") or ""),
                                      it.get("allowed_tools") if isinstance(it.get("allowed_tools"), list) else None,
                                      provider=str(it.get("provider") or ""),
                                      model=str(it.get("model") or ""),
                                      pinned=bool(it.get("pinned", False)))
                        created.append(name)
                    return self._send(200, {"ok": True, "created": created, "skipped": skipped, "bots": store.list_bots()})
                if path == "/api/sites/config":
                    scfg = cfg.setdefault("sites", {})
                    for k in ("mode", "ssh_host", "ssh_user", "ssh_key_path", "remote_dir", "public_base_url"):
                        if k in body:
                            scfg[k] = str(body[k]).strip()
                    if "ssh_port" in body and str(body["ssh_port"]).strip():
                        scfg["ssh_port"] = max(1, min(65535, int(body["ssh_port"])))
                    if scfg.get("mode") not in ("local", "ssh"):
                        scfg["mode"] = "local"
                    cpath = Path(cfg.get("_config_path") or (Path(__file__).resolve().parent.parent / "config.json"))
                    disk = json.loads(cpath.read_text(encoding="utf-8")) if cpath.exists() else {}
                    disk["sites"] = dict(scfg)
                    cpath.write_text(json.dumps(disk, ensure_ascii=False, indent=2), encoding="utf-8")
                    try:
                        cpath.chmod(0o600)
                    except OSError:
                        pass
                    return self._send(200, {"ok": True, "config": scfg})
                if path == "/api/sites/add":
                    import re as _re
                    title = str(body.get("title") or "").strip()
                    slug = _re.sub(r"[^a-z0-9-]+", "-", str(body.get("slug") or title).strip().lower()).strip("-")
                    if not slug:
                        return self._send(400, {"error": "请填写英文/数字标识（slug）"})
                    title = title or slug
                    html = str(body.get("html") or "")
                    if not html.strip():
                        import html as _h
                        et = _h.escape(title)
                        ed = _h.escape(str(body.get("description") or "站点已就绪，可以直接让林泽帮你填充内容和交互。"))
                        html = (f"<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
                                f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
                                f"<title>{et}</title><style>body{{font-family:-apple-system,sans-serif;max-width:720px;margin:60px auto;padding:0 20px;color:#111}}h1{{font-size:28px}}p{{color:#555;line-height:1.6}}</style></head>"
                                f"<body><h1>{et}</h1><p>{ed}</p></body></html>")
                    agent.tools.execute("create_site", {"slug": slug, "title": title, "html": html,
                                                        "description": str(body.get("description") or "")}, approved=True)
                    return self._send(200, {"ok": True, "sites": store.list_sites(), "slug": slug})
                if path == "/api/sites/update":
                    ok = store.update_site(int(body["id"]), **{k: body[k] for k in ("title", "description", "public_access") if k in body})
                    return self._send(200, {"ok": ok, "sites": store.list_sites()})
                if path == "/api/sites/publish":
                    site = store.get_site(int(body["id"]))
                    if not site:
                        return self._send(404, {"error": "站点不存在"})
                    out = agent.tools.execute("publish_site", {"slug": site["slug"]})
                    return self._send(200, {"ok": out["ok"], "pending_id": out.get("pending_id"),
                                            "message": out["result"], "pending": store.list_pending()})
                if path == "/api/sites/delete":
                    import shutil as _sh
                    site = store.get_site(int(body["id"]))
                    if site:
                        if body.get("remove_files"):
                            try:
                                d = agent.tools._safe_path(f"sites/{site['slug']}")
                                if d.is_dir():
                                    _sh.rmtree(d)
                            except PermissionError:
                                pass
                        store.delete_site(site["id"])
                    return self._send(200, {"ok": True, "sites": store.list_sites()})
                if path == "/api/sites/rollback":
                    import re as _re
                    from datetime import datetime as _dt
                    slug = _re.sub(r"[^a-z0-9-]+", "-", str(body.get("slug") or "").lower()).strip("-")
                    fname = Path(str(body.get("file") or "")).name
                    if not slug or not fname.startswith("index-") or not fname.endswith(".html"):
                        return self._send(400, {"error": "无效的备份文件名"})
                    bak_file = agent.tools._safe_path(f".site_backups/{slug}/{fname}")
                    if not bak_file.is_file():
                        return self._send(404, {"error": "备份文件不存在"})
                    restore_html = bak_file.read_text(encoding="utf-8", errors="replace")
                    site_dir = agent.tools._safe_path(f"sites/{slug}")
                    site_dir.mkdir(parents=True, exist_ok=True)
                    entry = site_dir / "index.html"
                    if entry.exists():
                        cur_bak = agent.tools._safe_path(f".site_backups/{slug}/index-{_dt.now():%Y%m%d-%H%M%S-%f}.html")
                        cur_bak.write_text(entry.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
                    entry.write_text(restore_html, encoding="utf-8")
                    site = store.get_site(slug)
                    if site:
                        store.update_site(site["id"], status="local")
                    return self._send(200, {"ok": True, "sites": store.list_sites()})
                if path == "/api/life/import_csv":
                    import csv as _csv
                    import io as _io
                    import re as _re
                    text = str(body.get("csv") or "").lstrip("\ufeff")
                    if not text.strip():
                        return self._send(400, {"error": "CSV 内容为空"})
                    lines = text.splitlines()
                    # Skip preamble lines (WeChat/Alipay export headers) until a column header row is found
                    hdr_idx = 0
                    for i, ln in enumerate(lines[:30]):
                        if any(k in ln for k in ("金额", "amount", "交易时间", "date", "商品", "title")):
                            hdr_idx = i
                            break
                    reader = _csv.DictReader(_io.StringIO("\n".join(lines[hdr_idx:])))
                    existing = {(r["logged_at"], r["title"], r["value"]) for r in store.list_life_logs(kind="expense", limit=2000)}
                    imported, skipped = 0, 0
                    for row in reader:
                        if not row:
                            continue
                        norm = {str(k or "").strip().lower(): str(v or "").strip() for k, v in row.items()}
                        # Skip non-expense / refunded / closed / neutral rows (WeChat & Alipay CSV exports)
                        direction = norm.get("收/支") or norm.get("direction") or norm.get("type") or ""
                        status_col = norm.get("当前状态") or norm.get("交易状态") or norm.get("status") or ""
                        if (
                            ("收入" in direction and "支出" not in direction)
                            or any(k in direction for k in ("不计收支", "中性", "/", "退款"))
                            or any(k in status_col for k in ("已退款", "退款成功", "全额退款", "交易关闭", "已关闭", "撤销", "支付失败"))
                        ):
                            skipped += 1
                            continue
                        raw_amt = (norm.get("金额(元)") or norm.get("金额") or norm.get("amount") or norm.get("value") or "")
                        m_amt = _re.search(r"-?\d+(?:\.\d+)?", raw_amt.replace(",", ""))
                        if not m_amt:
                            continue
                        amt = abs(float(m_amt.group(0)))
                        if amt <= 0:
                            continue
                        title = (norm.get("商品说明") or norm.get("商品") or norm.get("交易对方") or
                                 norm.get("title") or norm.get("description") or norm.get("备注") or "消费")[:60]
                        raw_date = (norm.get("交易时间") or norm.get("日期") or norm.get("date") or norm.get("logged_at") or "")
                        m_date = _re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", raw_date)
                        day = f"{m_date.group(1)}-{int(m_date.group(2)):02d}-{int(m_date.group(3)):02d}" if m_date else ""
                        note = (norm.get("备注") or norm.get("note") or "")[:120]
                        from datetime import datetime as _dt
                        key = (day or _dt.now().strftime("%Y-%m-%d"), title, amt)
                        if key in existing:
                            skipped += 1
                            continue
                        store.add_life_log("expense", title, amt, "元", note, day)
                        existing.add(key)
                        imported += 1
                    return self._send(200, {"ok": True, "imported": imported, "skipped": skipped,
                                            "summary": store.life_summary(7), "logs": store.list_life_logs(limit=80)})
                if path == "/api/skills/save":
                    out = agent.tools.execute("save_skill", {
                        "slug": str(body.get("slug") or ""),
                        "title": str(body.get("title") or ""),
                        "description": str(body.get("description") or ""),
                        "content": str(body.get("content") or ""),
                    })
                    return self._send(200, {"ok": out["ok"], "message": out["result"]})
                if path == "/api/skills/delete":
                    import shutil as _sh
                    import re as _re
                    slug = _re.sub(r"[^a-z0-9-]+", "-", str(body.get("slug") or "").lower()).strip("-")
                    if slug:
                        d = agent.tools._safe_path(f"skills/{slug}")
                        if d.is_dir():
                            _sh.rmtree(d)
                    return self._send(200, {"ok": True})
                if path == "/api/life/add":
                    lid = store.add_life_log(
                        str(body.get("kind") or "workout"),
                        str(body.get("title") or "").strip(),
                        body.get("value"),
                        str(body.get("unit") or ""),
                        str(body.get("note") or ""),
                        str(body.get("logged_at") or ""),
                    )
                    return self._send(200, {"ok": True, "id": lid, "summary": store.life_summary(7),
                                            "logs": store.list_life_logs(limit=80)})
                if path == "/api/life/delete":
                    return self._send(200, {"ok": store.delete_life_log(int(body["id"])),
                                            "summary": store.life_summary(7),
                                            "logs": store.list_life_logs(limit=80)})
                if path == "/api/bots/delete":
                    return self._send(200, {"ok": store.delete_bot(int(body["id"])), "bots": store.list_bots()})
                if path == "/api/bots/read":
                    store.clear_bot_unread(int(body["id"]))
                    return self._send(200, {"ok": True, "bots": store.list_bots()})
                if path == "/api/bots/dispatch":
                    task = str(body.get("task") or "").strip()
                    if not task:
                        return self._send(400, {"error": "任务不能为空"})
                    if not (llm_ready(cfg) or getattr(agent, "_force_ready", False)):
                        return self._send(200, {"ok": False, "error": "还没配置模型"})
                    with agent.lock:
                        wr = agent.run_worker_bot(int(body["id"]), task, str(body.get("context") or ""),
                                                  source="direct", conversation_id=int(body.get("conversation_id") or 1))
                    return self._send(200, {**wr, "bots": store.list_bots()})
                if path == "/api/llm":
                    from .llm import make_llm
                    llm = cfg.setdefault("llm", {})
                    old_url = (llm.get("base_url") or "").strip().rstrip("/")
                    prov = str(body.get("provider") or llm.get("provider") or "openai").strip().lower()
                    llm["provider"] = "mmx" if prov == "mmx" else "openai"
                    url_changed = False
                    if "base_url" in body:
                        new_url = str(body["base_url"]).strip()
                        oh = (urllib.parse.urlparse(old_url).scheme, urllib.parse.urlparse(old_url).netloc.lower())
                        nh = (urllib.parse.urlparse(new_url).scheme, urllib.parse.urlparse(new_url).netloc.lower())
                        if nh != oh:
                            url_changed = True
                        llm["base_url"] = new_url
                    if "model" in body and str(body["model"]).strip():
                        llm["model"] = str(body["model"]).strip()
                    if "temperature" in body and body["temperature"] != "":
                        llm["temperature"] = max(0.0, min(1.5, float(body["temperature"])))
                    if "api_key" in body and str(body["api_key"]).strip():
                        llm["api_key"] = str(body["api_key"]).strip()
                    elif body.get("clear_key") or url_changed:
                        # Never leak old API key to a newly changed endpoint host
                        llm["api_key"] = ""
                    # Save back to config.json (chmod 600)
                    cpath = Path(cfg.get("_config_path") or (Path(__file__).resolve().parent.parent / "config.json"))
                    disk = json.loads(cpath.read_text(encoding="utf-8")) if cpath.exists() else {}
                    disk_llm = disk.setdefault("llm", {})
                    for k in ("provider", "base_url", "model", "temperature", "api_key"):
                        if k in llm:
                            disk_llm[k] = llm[k]
                    cpath.write_text(json.dumps(disk, ensure_ascii=False, indent=2), encoding="utf-8")
                    try:
                        cpath.chmod(0o600)
                    except OSError:
                        pass
                    # Hot-reload agent LLM immediately (no restart required)
                    agent.llm = make_llm(cfg["llm"])
                    if not cfg.get("aux_llm", {}).get("model"):
                        agent.aux_llm = agent.llm
                    return self._send(200, {
                        "ok": True,
                        "provider": llm["provider"],
                        "model": llm.get("model", ""),
                        "ready": llm_ready(cfg),
                    })
            except (KeyError, ValueError, TypeError, AttributeError, json.JSONDecodeError) as e:
                from .redact import redact_secrets
                return self._send(400, {"error": f"参数错误: {redact_secrets(str(e))}"})
            except Exception as e:  # noqa: BLE001 - never drop socket on malformed input
                return self._send(400, {"error": f"请求处理失败: {type(e).__name__}"})
            return self._send(404, {"error": "not found"})

    return Handler


def serve(agent, cfg, scheduler: bool = True):
    host, port = cfg["server"]["host"], int(cfg["server"]["port"])
    if host not in ("127.0.0.1", "localhost") and not cfg["server"].get("access_token"):
        raise SystemExit("监听非本机地址时必须设置 server.access_token（或环境变量 MUSE_TOKEN），否则谁都能和他聊天、读你的记忆。")
    from .jobs import JobWorker
    job_worker = JobWorker(agent)
    agent.job_worker = job_worker
    rec = job_worker.start()
    if rec.get("requeued") or rec.get("failed"):
        print(f"♻️  任务队列恢复：重排 {rec['requeued']} 个，标记中断失败 {rec['failed']} 个")
    sched = None
    if scheduler:
        sched = Scheduler(agent)
        sched.start()
    feishu_bridge = None
    try:
        from .feishu_bot import FeishuBotBridge
        feishu_bridge = FeishuBotBridge(agent, cfg)
        agent.feishu_bridge = feishu_bridge
        if feishu_bridge.start():
            print("💬 飞书 IM 自动回复桥已启动（仅响应授权主人消息）")
    except Exception as exc:  # noqa: BLE001
        print(f"⚠️  飞书 IM 桥启动跳过：{exc}")
    try:
        from .mesh_ha import init_ha_schema, try_acquire_leader
        from .node_mesh import refresh_local_controller_node
        refresh_local_controller_node(agent.store, port)
        pub = (cfg["server"].get("public_url") or f"http://127.0.0.1:{port}").rstrip("/")
        init_ha_schema(agent.store, default_gateway_url=pub)
        try_acquire_leader(agent.store, f"controller:{host}:{port}", priority=100, ttl_s=60)
    except Exception as exc:  # noqa: BLE001
        print(f"⚠️  本地节点画像采集跳过：{exc}")
    httpd = ThreadingHTTPServer((host, port), make_handler(agent, cfg))
    tok = cfg["server"].get("access_token")
    print(f"✅ {cfg['bot_name']} 已启动: http://{host}:{port}/" + ("（已启用 access_token 保护）" if tok else ""))
    if not llm_ready(cfg):
        print("⚠️  还没配置模型，先运行 `python3 -m muse init` 或编辑 config.json")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if feishu_bridge:
            feishu_bridge.stop()
        job_worker.stop()
        if sched:
            sched.stop()
        httpd.server_close()


def serve_in_thread(agent, cfg, scheduler=False):
    """For tests."""
    httpd = ThreadingHTTPServer((cfg["server"]["host"], int(cfg["server"]["port"])), make_handler(agent, cfg))
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd
