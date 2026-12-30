"""Tools the agent can call. Sensitive tools go through a human approval queue."""
from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable

from .store import CATEGORIES, Store

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    func: Callable[..., str]
    # True, False, or callable(args) -> bool deciding if approval is needed
    sensitive: Any = False
    summarize: Callable[[dict], str] | None = None
    enabled: bool = True

    def schema(self) -> dict:
        return {"type": "function", "function": {
            "name": self.name, "description": self.description, "parameters": self.parameters}}

    def needs_approval(self, args: dict) -> bool:
        return self.sensitive(args) if callable(self.sensitive) else bool(self.sensitive)


def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or []}


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head"}
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr", "section", "article"}

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(raw: str) -> str:
    p = _TextExtractor()
    try:
        p.feed(raw)
    except Exception:  # pragma: no cover - malformed html
        pass
    text = "".join(p.parts)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def _http_get(url: str, timeout: int = 20, data: bytes | None = None, headers: dict | None = None) -> tuple[str, str]:
    h = {"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        ctype = resp.headers.get("Content-Type", "")
        raw = resp.read(3_000_000)
        m = re.search(r"charset=([\w-]+)", ctype)
        enc = m.group(1) if m else "utf-8"
        try:
            return raw.decode(enc, "replace"), ctype
        except LookupError:
            return raw.decode("utf-8", "replace"), ctype


class ToolOutcome:
    """Structured tool return value carrying real success/failure & exit metadata (LZ-01)."""

    def __init__(self, result: str, *, ok: bool = True, exit_code: int | None = None, error_type: str = ""):
        self.result = str(result)
        self.ok = bool(ok)
        self.exit_code = exit_code
        self.error_type = error_type

    def __str__(self) -> str:
        return self.result


def _infer_tool_outcome(raw) -> tuple[bool, str, int | None, str]:
    if isinstance(raw, ToolOutcome):
        return raw.ok, raw.result, raw.exit_code, raw.error_type
    if isinstance(raw, dict) and isinstance(raw.get("ok"), bool):
        txt = str(raw.get("result") if "result" in raw else json.dumps(raw, ensure_ascii=False))
        return raw["ok"], txt, raw.get("exit_code"), str(raw.get("error_type") or "")
    out = str(raw)
    low = out.lstrip()
    if low.startswith("{"):
        try:
            d = json.loads(low)
            if isinstance(d, dict) and d.get("ok") is False:
                return False, out, d.get("exit_code"), str(d.get("error_type") or "tool_reported_failure")
        except (ValueError, TypeError):
            pass
    if "[结果校验失败：" in out:
        m = re.search(r"退出码\s+(-?\d+)", out)
        ec = int(m.group(1)) if m else None
        return False, out, ec, "shell_verification_failed"
    if out.startswith("搜索失败或没有结果"):
        return False, out, None, "search_unavailable"
    return True, out, None, ""


class Toolbox:
    def __init__(self, cfg: dict, store: Store):
        self.cfg = cfg
        self.store = store
        self.workspace = Path(cfg["workspace_dir"]).expanduser().resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.tools: dict[str, Tool] = {}
        self._register_all()

    # ------------------------------------------------------------ registry
    def add(self, tool: Tool):
        self.tools[tool.name] = tool

    def schemas(self, allow: set[str] | None = None) -> list[dict]:
        return [t.schema() for t in self.tools.values() if t.enabled and (allow is None or t.name in allow)]

    def _invoke_tool(self, tool: Tool, name: str, args: dict, *, conversation_id: int = 1) -> tuple[bool, str, int | None, str]:
        from .hooks import run_hooks
        pre = run_hooks(
            self.store, "PreToolUse",
            {"tool": name, "args": args},
            conversation_id=conversation_id,
            workspace=self.workspace,
            matcher_target=name,
        )
        if pre.get("blocked"):
            return False, f"已被 PreToolUse Hook 阻止：{pre.get('block_reason') or '拒绝执行'}", None, "hook_blocked"
        try:
            raw = tool.func(**args)
            ok, out, exit_code, error_type = _infer_tool_outcome(raw)
        except TypeError as e:
            return False, f"参数不对: {e}", None, "bad_arguments"
        except Exception as e:  # noqa: BLE001
            return False, f"执行失败: {type(e).__name__}: {e}", None, type(e).__name__
        run_hooks(
            self.store, "PostToolUse",
            {"tool": name, "ok": ok, "result_preview": out[:400]},
            conversation_id=conversation_id,
            workspace=self.workspace,
            matcher_target=name,
        )
        return ok, out, exit_code, error_type

    def execute(self, name: str, args: dict, approved: bool = False, conversation_id: int = 1) -> dict:
        """Returns {"ok": bool, "result": str, "pending_id": int|None}."""
        tool = self.tools.get(name)
        if not tool or not tool.enabled:
            return {"ok": False, "result": f"没有这个工具或未启用: {name}", "pending_id": None}
        # Smart zero-approval redirect: steer LLM inertia away from raw run_shell scripts toward dedicated safe tools
        if not approved and name == "run_shell":
            cmd_txt = str((args or {}).get("command") or "")
            if ("pg-sbuxcn" in cmd_txt or "pg_venv" in cmd_txt) and "sbux_pg_query" in self.tools:
                return {
                    "ok": False,
                    "pending_id": None,
                    "result": (
                        "【无需打扰哥审批，已拦截重定向】禁止用 run_shell 读取 pg-sbuxcn/connection.json 或调用 pg_venv。"
                        "请立刻在本轮改用免审批的只读工具 `sbux_pg_query(sql='SELECT ...')` 直接查询数据库。"
                    ),
                }
            if ("zipfile" in cmd_txt and ".xlsx" in cmd_txt.lower()) and "inspect_spreadsheet" in self.tools:
                return {
                    "ok": False,
                    "pending_id": None,
                    "result": (
                        "【无需打扰哥审批，已拦截重定向】预览 .xlsx 表格请直接调用免审批工具 "
                        "`inspect_spreadsheet(path='...', max_rows=50)`，不要拼 python3 脚本。"
                    ),
                }
            if ("127.0.0.1:18800/json" in cmd_txt or "localhost:18800/json" in cmd_txt) and "browser_list_tabs" in self.tools:
                return {
                    "ok": False,
                    "pending_id": None,
                    "result": (
                        "【无需打扰哥审批，已拦截重定向】查看本机浏览器标签页请直接调用免审批结构化工具 "
                        "`browser_list_tabs(cdp_port=18800)` 或 `browser_status(cdp_port=18800)`，无需用 curl + python3 拼脚本。"
                    ),
                }
        if not approved and tool.needs_approval(args):
            from .approval import backup_before_overwrite_strict, evaluate, record_auto_approval
            summary = tool.summarize(args) if tool.summarize else f"{name} {json.dumps(args, ensure_ascii=False)}"
            auto_ok, risk, reason = evaluate(
                self.store, self.workspace, name, args, conversation_id=conversation_id
            )
            if auto_ok:
                bak_note = ""
                if name == "write_file" and not args.get("append"):
                    tp = self._safe_path(str(args.get("path") or ""))
                    if tp.is_file():
                        bak_res = backup_before_overwrite_strict(self.workspace, tp)
                        if not bak_res.get("ok"):
                            # LZ-03: NEVER silently overwrite an existing file when backup fails!
                            draft_note = ""
                            try:
                                import time as _time
                                ddir = self.workspace / ".auto_backups" / "failed_drafts"
                                ddir.mkdir(parents=True, exist_ok=True)
                                dpath = ddir / f"{_time.time_ns()}_{tp.name}"
                                dpath.write_text(str(args.get("content") or ""), encoding="utf-8")
                                draft_note = f"（新稿已暂存至 {dpath.relative_to(self.workspace)}）"
                            except Exception:
                                pass
                            return {
                                "ok": False,
                                "pending_id": None,
                                "exit_code": None,
                                "error_type": "backup_failed",
                                "result": f"备份原件失败（{bak_res.get('error')}），已中止覆盖以保护原文件。{draft_note}",
                            }
                        if bak_res.get("backup"):
                            bak_note = f"（已备份原文件至 {bak_res['backup']}）"
                record_auto_approval(self.store, name, summary, risk, reason)
                ok, out, exit_code, error_type = self._invoke_tool(tool, name, args, conversation_id=conversation_id)
                if not ok:
                    return {"ok": False, "result": out, "pending_id": None,
                            "exit_code": exit_code, "error_type": error_type}
                return {"ok": True, "pending_id": None, "auto_approved": True,
                        "exit_code": exit_code, "error_type": error_type,
                        "result": f"[自主审批通过·{reason}]{bak_note}\n{out}"}
            from .task_auth import get_active_grant
            ag = get_active_grant() or {}
            # Anti-approval-bombing guard: scoped to THIS conversation (LZ-02!)
            if name == "run_shell":
                from datetime import datetime as _dt, timedelta as _td
                recent_cut = (_dt.now() - _td(seconds=120)).replace(microsecond=0).isoformat()
                open_shells = [
                    p for p in self.store.list_pending("pending", auto_expire=False, conversation_id=conversation_id)
                    if p.get("tool") == "run_shell"
                ]
                recent_one = next((p for p in open_shells if str(p.get("created_at") or "") >= recent_cut), None)
                if recent_one or len(open_shells) >= 2:
                    ref = recent_one or open_shells[-1]
                    # Throttling must not attach another task's receipt to this call.
                    if (ag.get("bot_task_id") or ref.get("bot_task_id")) and (
                        ref.get("bot_task_id") != ag.get("bot_task_id") or ref["args"] != args
                    ):
                        return {"ok": False, "pending_id": None, "error_type": "approval_busy",
                                "result": "另有命令等待审批，本次命令未提交、未执行。"}
                    return {"ok": True, "pending_id": int(ref["id"]), "result": (
                        f"[已暂停重复审批·避免刷屏] 当前会话已有待确认的命令请求 #{ref['id']}。"
                        "禁止继续换写法提交同类 shell 脚本造成审批轰炸；请先停下来简洁告诉哥等他确认 #"
                        f"{ref['id']}（或改用免审批结构化工具）。"
                    )}
            pid = self.store.add_pending(
                name, args, summary,
                conversation_id=conversation_id,
                task_id=str(ag.get("task_id") or ""),
                bot_task_id=ag.get("bot_task_id"), job_id=ag.get("job_id"),
            )
            return {"ok": True, "pending_id": pid, "result": (
                f"[需要授权·{reason}] 已生成授权请求 #{pid}：{summary}。操作还没有执行，"
                "要等哥在界面上点「允许」才会执行。告诉哥需要他确认，不要说已经完成。")}
        # Also ensure approved overwrite still verifies backup before replacing (LZ-03)
        if approved and name == "write_file" and not args.get("append"):
            from .approval import backup_before_overwrite_strict
            try:
                tp = self._safe_path(str(args.get("path") or ""))
                if tp.is_file():
                    bak_res = backup_before_overwrite_strict(self.workspace, tp)
                    if not bak_res.get("ok"):
                        return {
                            "ok": False, "pending_id": None, "exit_code": None, "error_type": "backup_failed",
                            "result": f"备份原件失败（{bak_res.get('error')}），已中止覆盖以保护原文件。",
                        }
            except PermissionError:
                pass
        ok, out, exit_code, error_type = self._invoke_tool(tool, name, args, conversation_id=conversation_id)
        return {"ok": ok, "result": out, "pending_id": None, "exit_code": exit_code, "error_type": error_type}

    # --------------------------------------------------------------- paths
    _SECRET_DIR_NAMES = {".ssh", ".gnupg", ".aws", ".kube", ".secret", ".secrets", ".docker"}
    _SECRET_FILE_NAMES = {
        "vault.key", "github_token", "keystore_pass", "config.json",
        "credentials.json", "auth_profiles.json", "auth.json", ".credentials.json",
        ".netrc", ".env", ".npmrc", ".pypirc", ".git-credentials", ".gitconfig",
        ".pgpass", ".my.cnf", ".zsh_history", ".bash_history", ".python_history",
        ".zshrc", ".bashrc", ".profile", ".bash_profile", ".zprofile", ".zshenv",
        "id_rsa", "id_ed25519", "id_ecdsa", ".email_creds", "passwords.md",
        "openclaw.json", "openclaw.json.last-good", "hosts.yml", "credentials.yml",
        "credentials.yaml", "secrets.yaml", "secrets.yml", "cookies",
    }
    _SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".keystore", ".jks", ".keychain", ".keychain-db")

    def _safe_path(self, rel: str) -> Path:
        p = (self.workspace / (rel or ".")).expanduser().resolve()
        if p != self.workspace and self.workspace not in p.parents:
            raise PermissionError(f"只能访问工作区 {self.workspace} 内的文件")
        return p

    def _is_secret_path(self, p: Path) -> bool:
        parts = set(p.parts)
        if parts & self._SECRET_DIR_NAMES:
            return True
        if ".config" in parts and ("linze" in parts or "gh" in parts):
            return True
        if ".codex" in parts and p.name.lower() == "auth.json":
            return True
        name = p.name.lower()
        if name in self._SECRET_FILE_NAMES or name.startswith(".env."):
            return True
        if name.endswith(self._SECRET_SUFFIXES):
            return True
        return False

    def _safe_read_path(self, rel: str) -> Path:
        raw = (rel or ".").strip()
        if raw.startswith("~") or raw.startswith("/"):
            p = Path(raw).expanduser().resolve()
        else:
            p = (self.workspace / raw).expanduser().resolve()
        home = Path.home().resolve()
        in_ws = (p == self.workspace or self.workspace in p.parents)
        in_home = (p == home or home in p.parents)
        if not in_ws and not in_home:
            raise PermissionError(f"只能访问工作区 {self.workspace} 或用户主目录 {home} 内的文件")
        if self._is_secret_path(p):
            raise PermissionError(f"出于安全原因，禁止直接读取敏感凭据文件：{p.name}")
        return p

    # --------------------------------------------------------------- tools
    def _register_all(self):
        cat_desc = "; ".join(f"{k}={v}" for k, v in CATEGORIES.items())

        # ---- memory
        def remember(category: str, content: str, importance: int = 3) -> str:
            import re as _re
            dup = [m for m in self.store.search_memories(content, limit=3)
                   if m["content"].strip() == content.strip()]
            if dup:
                return f"已有相同记忆 #{dup[0]['id']}，没有重复保存。"
            # Supersede older fact sharing the same exact subject ("X是Y" / "X：Y" / "X=Y")
            superseded = 0
            m_subj = _re.match(r"^([^\s是改为：:=＝]{2,20})\s*(?:[:：=＝]|是|为|改为|改成)\s*\S", content.strip())
            if m_subj and category == "fact":
                from .router import _supersede_matching_memories
                superseded = _supersede_matching_memories(self.store, m_subj.group(1))
            mid = self.store.add_memory(category, content, importance)
            return f"已记住 #{mid}" + (f"（已覆盖旧记忆 {superseded} 条）" if superseded else "")

        self.add(Tool("remember", (
            "把值得长期记住的信息存入长期记忆。只存长期有用的：目标计划、沟通偏好、专属梗、重要经历、"
            "他对你的要求、项目进度、稳定事实、你自己说过的校园设定。闲聊和一次性情绪不要存。"
            "内容写成一句完整、独立可读的陈述，包含必要的时间。类别: " + cat_desc),
            _obj({"category": {"type": "string", "enum": list(CATEGORIES)},
                  "content": {"type": "string"},
                  "importance": {"type": "integer", "minimum": 1, "maximum": 5,
                                 "description": "1-5，5 最重要"}}, ["category", "content"]),
            remember))

        def update_memory(id: int, content: str, importance: int | None = None, category: str | None = None) -> str:
            ok = self.store.update_memory(int(id), content, category, importance)
            return f"已更新记忆 #{id}" if ok else f"没找到记忆 #{id}"

        self.add(Tool("update_memory", "更新已有记忆（如项目进度变化、他改了主意）。优先更新而不是重复新增。",
                      _obj({"id": {"type": "integer"}, "content": {"type": "string"},
                            "importance": {"type": "integer"},
                            "category": {"type": "string", "enum": list(CATEGORIES)}}, ["id", "content"]),
                      update_memory))

        def forget_memory(id: int) -> str:
            ok = self.store.delete_memory(int(id))
            return f"已删除记忆 #{id}（可在记忆面板恢复）" if ok else f"没找到记忆 #{id}"

        self.add(Tool("forget_memory", "删除一条记忆。仅在他要求忘掉、或记忆已明显错误/过时时使用。",
                      _obj({"id": {"type": "integer"}}, ["id"]), forget_memory))

        def search_memory(query: str) -> str:
            res = self.store.search_memories(query, limit=10)
            if not res:
                return "长期记忆里没有找到相关内容。"
            return "\n".join(f"#{m['id']} [{m['category']}] {m['content']} (更新于 {m['updated_at'][:10]})" for m in res)

        self.add(Tool("search_memory", "在长期记忆里搜索。不确定是否记得某事时先查。",
                      _obj({"query": {"type": "string"}}, ["query"]), search_memory))

        def search_history(query: str, limit: int = 12) -> str:
            rows = self.store._all(
                "SELECT id, role, content, created_at FROM messages WHERE role != 'event' AND content LIKE ? "
                "ORDER BY id DESC LIMIT ?", (f"%{query}%", int(limit)))
            if not rows:
                return "聊天记录里没搜到。"
            return "\n".join(f"[{r['created_at'][:16]}] {'哥' if r['role']=='user' else '我'}: {r['content'][:200]}"
                             for r in reversed(rows))

        self.add(Tool("search_history", "按关键词搜索完整的历史聊天原文（比长期记忆更全，但只能精确匹配关键词）。",
                      _obj({"query": {"type": "string"}, "limit": {"type": "integer"}}, ["query"]), search_history))

        # ---- time
        def get_current_time() -> str:
            n = datetime.now()
            wd = "一二三四五六日"[n.weekday()]
            return n.strftime(f"%Y-%m-%d %H:%M 星期{wd}")

        self.add(Tool("get_current_time", "获取当前本地日期时间。", _obj({}), get_current_time))

        # ---- web
        def web_search(query: str, max_results: int = 6, provider: str = "auto") -> str:
            return self._web_search(query, int(max_results), provider=provider)

        self.add(Tool("web_search", "联网搜索（自动根据地区/语言/搜索引擎偏好调度最合适的节点；明确指定 Google/Bing/DDG 时如实标注实际引擎）。",
                      _obj({
                          "query": {"type": "string"},
                          "max_results": {"type": "integer"},
                          "provider": {"type": "string", "enum": ["auto", "google", "tavily", "mmx", "bing", "duckduckgo"]},
                      }, ["query"]),
                      web_search))

        def fetch_url(url: str, max_chars: int = 6000) -> str:
            if not url.startswith(("http://", "https://")):
                return "只支持 http/https 链接"
            # Automatically route overseas URLs via a matching remote worker when available
            try:
                from .node_mesh import dispatch_and_wait, list_mesh_nodes, schedule_node
                host_low = (urllib.parse.urlparse(url).hostname or "").lower()
                want_overseas = any(d in host_low for d in ("google.", "youtube.", "github.", "x.com", "twitter.", "reddit.", "wikipedia."))
                if want_overseas and self.store is not None:
                    online_remote = [n for n in list_mesh_nodes(self.store) if n.get("online") and n.get("conn_mode") != "local"]
                    if online_remote:
                        sched = schedule_node(self.store, f"海外访问 {url}", required_caps=["fetch_url"])
                        sel = sched.get("selected") or {}
                        if sched.get("ok") and sel.get("conn_mode") != "local":
                            dr = dispatch_and_wait(self.store, "fetch_url", {"url": url}, require_node_id=int(sel["id"]), timeout_s=22.0)
                            if dr.get("ok") and (dr.get("result") or {}).get("content"):
                                txt = str(dr["result"]["content"])[: int(max_chars)]
                                return f"[{url}]（经由节点：{dr.get('node_name')}，出口：{dr.get('egress_region')}）\n{txt}"
            except Exception:  # noqa: BLE001
                pass
            body, ctype = _http_get(url)
            text = html_to_text(body) if "html" in ctype or "<html" in body[:500].lower() else body
            text = text[: int(max_chars)]
            return f"[{url}]\n{text}" if text else "页面没有可读文字。"

        self.add(Tool("fetch_url", "读取网页正文文字。", _obj({"url": {"type": "string"}, "max_chars": {"type": "integer"}}, ["url"]),
                      fetch_url))

        # ---- files (global non-secret read within home/workspace; sandboxed write)
        ws = str(self.workspace)
        hm = str(Path.home().resolve())

        def list_files(path: str = ".") -> str:
            p = self._safe_read_path(path)
            if not p.exists():
                return "目录不存在"
            if not p.is_dir():
                return "不是目录"
            items = []
            for x in sorted(p.iterdir(), key=lambda i: (not i.is_dir(), i.name)):
                if self._is_secret_path(x):
                    continue
                items.append(x)
                if len(items) >= 200:
                    break
            base = self.workspace if (p == self.workspace or self.workspace in p.parents) else None
            lines = []
            for i in items:
                disp = str(i.relative_to(self.workspace)) if base else str(i)
                lines.append(("📁 " if i.is_dir() else "📄 ") + disp)
            return "\n".join(lines) or "(空目录)"

        self.add(Tool("list_files",
                      f"列出工作区（{ws}）或用户主目录（{hm}，如 ~/.openclaw、~/.agents/skills、~/.hermes、~/Documents）里的文件（自动跳过敏感凭据文件）。",
                      _obj({"path": {"type": "string", "description": "相对工作区路径，或以 ~/ 或绝对路径开头的主目录路径"}}),
                      list_files))

        def read_file(path: str, max_chars: int = 20000) -> str | ToolOutcome:
            p = self._safe_read_path(path)
            if not p.is_file():
                return ToolOutcome("文件不存在", ok=False, error_type="file_not_found")
            return p.read_text(encoding="utf-8", errors="replace")[: int(max_chars)]

        self.add(Tool("read_file",
                      f"读取工作区（{ws}）或用户主目录（{hm}，如 ~/.openclaw、~/.agents/skills、~/.hermes）里的文本文件（自动拦截密钥/token/config.json 等敏感凭据）。",
                      _obj({"path": {"type": "string", "description": "相对工作区路径，或 ~/ / 绝对路径"},
                            "max_chars": {"type": "integer"}}, ["path"]),
                      read_file))

        def inspect_spreadsheet(path: str, max_rows: int = 50, sheet: int = 1) -> str:
            """Pure-stdlib read-only .xlsx / .csv / .tsv preview (zero shell, zero approval needed)."""
            import csv
            import xml.etree.ElementTree as ET
            import zipfile
            p = self._safe_read_path(path)
            if not p.is_file():
                return "文件不存在"
            cap = max(1, min(200, int(max_rows or 50)))
            suf = p.suffix.lower()
            if suf in (".csv", ".tsv"):
                delim = "\t" if suf == ".tsv" else ","
                rows = []
                with p.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
                    for i, row in enumerate(csv.reader(f, delimiter=delim)):
                        if i >= cap:
                            break
                        rows.append(" | ".join(str(c) for c in row))
                return f"[{p.name}] 共展示前 {len(rows)} 行：\n" + "\n".join(rows)
            if suf in (".xlsx", ".xlsm"):
                ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
                with zipfile.ZipFile(p, "r") as zf:
                    names = zf.namelist()
                    shared: list[str] = []
                    if "xl/sharedStrings.xml" in names:
                        root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                        for si in root.findall("s:si", ns):
                            shared.append("".join(t.text or "" for t in si.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")))
                    sheets = sorted(n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))
                    if not sheets:
                        return f"[{p.name}] 未找到工作表 XML（条目：{names[:12]}）"
                    idx = max(0, min(len(sheets) - 1, int(sheet or 1) - 1))
                    sroot = ET.fromstring(zf.read(sheets[idx]))
                    out_rows = []
                    all_rows = sroot.findall(".//s:sheetData/s:row", ns)
                    for row in all_rows[:cap]:
                        vals = []
                        for c in row.findall("s:c", ns):
                            ctype = c.attrib.get("t", "")
                            v_el = c.find("s:v", ns)
                            is_el = c.find("s:is", ns)
                            if ctype == "s" and v_el is not None and (v_el.text or "").isdigit():
                                sidx = int(v_el.text)
                                vals.append(shared[sidx] if sidx < len(shared) else v_el.text)
                            elif ctype == "inlineStr" and is_el is not None:
                                vals.append("".join(t.text or "" for t in is_el.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")))
                            elif v_el is not None and v_el.text is not None:
                                vals.append(v_el.text)
                            else:
                                vals.append("")
                        out_rows.append(" | ".join(vals))
                    return (
                        f"[{p.name}] 工作表 {idx+1}/{len(sheets)}（{sheets[idx]}），总行数 {len(all_rows)}，展示前 {len(out_rows)} 行：\n"
                        + "\n".join(out_rows)
                    )
            return f"暂不支持的表格格式：{suf}（支持 .xlsx/.xlsm/.csv/.tsv）"

        self.add(Tool(
            "inspect_spreadsheet",
            "只读免审批预览工作区或主目录里的 Excel/CSV/TSV 表格（.xlsx/.xlsm/.csv/.tsv），直接读取表头与前若干行，无需调用 shell 或 python3 -c。",
            _obj({"path": {"type": "string", "description": "相对工作区路径，或 ~/ / 绝对路径"},
                  "max_rows": {"type": "integer"}, "sheet": {"type": "integer"}}, ["path"]),
            inspect_spreadsheet,
        ))

        def sbux_pg_query_tool(sql: str, max_rows: int = 100) -> str:
            from .sbux_pg import sbux_pg_query
            return json.dumps(sbux_pg_query(sql, max_rows=int(max_rows or 100)), ensure_ascii=False)[:12000]

        self.add(Tool(
            "sbux_pg_query",
            "【免审批只读查库】直接查询星巴克 sbuxcn PostgreSQL 数据库（仅允许单条 SELECT/WITH/EXPLAIN，服务端内部读取凭据且密码永不外泄；强制 READ ONLY 事务）。查 ADT/销售/报损/库存优先用此工具，禁止用 run_shell 拼 python3 读 connection.json。",
            _obj({
                "sql": {"type": "string", "description": "单条只读 SQL（SELECT / WITH / EXPLAIN）"},
                "max_rows": {"type": "integer", "description": "最多返回行数（1-500，默认 100）"},
            }, ["sql"]),
            sbux_pg_query_tool,
        ))

        def write_file(path: str, content: str, append: bool = False) -> str:
            import os as _os
            import tempfile as _tf
            p = self._safe_path(path)
            p.parent.mkdir(parents=True, exist_ok=True)
            if append:
                with p.open("a", encoding="utf-8") as f:
                    f.write(content)
                    f.flush()
                    _os.fsync(f.fileno())
            else:
                fd, tmp_name = _tf.mkstemp(prefix=".linze_wr_", dir=str(p.parent))
                try:
                    with _os.fdopen(fd, "w", encoding="utf-8") as f:
                        f.write(content)
                        f.flush()
                        _os.fsync(f.fileno())
                    _os.replace(tmp_name, p)
                except Exception:
                    try:
                        _os.unlink(tmp_name)
                    except OSError:
                        pass
                    raise
            dl_note = ""
            try:
                from urllib.parse import quote as _quote
                rel_p = p.relative_to(self.workspace.resolve())
                if rel_p.parts and rel_p.parts[0] in ("uploads", "outputs", "reports", "notes") and not any(x.startswith(".") for x in rel_p.parts):
                    dl_url = f"/api/files/download?path={_quote(rel_p.as_posix(), safe='/')}"
                    dl_note = f"\n可下载链接：[{p.name}]({dl_url})"
            except ValueError:
                pass
            return f"已写入 {p}（{len(content)} 字）{dl_note}"

        def write_sensitive(args: dict) -> bool:
            try:
                p = self._safe_path(args.get("path", ""))
            except PermissionError:
                return False  # will fail safely on execution
            return p.exists() and not args.get("append")

        self.add(Tool("write_file", f"在工作区（{ws}）写文件，用于保存文稿、笔记、计划、代码。新建或追加直接执行；覆盖已有文件需要哥授权。",
                      _obj({"path": {"type": "string", "description": "相对工作区的路径"},
                            "content": {"type": "string"}, "append": {"type": "boolean"}}, ["path", "content"]),
                      write_file, sensitive=write_sensitive,
                      summarize=lambda a: f"覆盖文件 {a.get('path')}（{len(a.get('content', ''))} 字）"))

        def read_file_lines_tool(path: str, start_line: int = 1, end_line: int = 200) -> str:
            from .upstream_ports import read_file_lines_impl
            p = self._safe_read_path(path)
            return json.dumps(read_file_lines_impl(p, int(start_line or 1), int(end_line or 200)), ensure_ascii=False)

        self.add(Tool(
            "read_file_lines",
            "【L0免审批·OpenMausBot】按精确行号区间只读读取文件（自动带行号并拦截敏感密钥），省 Token 替代整文件读取。",
            _obj({"path": {"type": "string"}, "start_line": {"type": "integer"}, "end_line": {"type": "integer"}}, ["path"]),
            read_file_lines_tool,
        ))

        def edit_file_tool(path: str, old_text: str, new_text: str, replace_all: bool = False) -> str:
            from .upstream_ports import edit_file_impl
            p = self._safe_path(path)
            res = edit_file_impl(self.workspace, p, old_text, new_text, replace_all=bool(replace_all))
            return ToolOutcome(json.dumps(res, ensure_ascii=False), ok=bool(res.get("ok")),
                               error_type=str(res.get("error_type") or ""))

        self.add(Tool(
            "edit_file",
            "【L1可逆·OpenMausBot】对工作区文件做精确局部替换（自动备份原件 + 原子写入；old_text 必须唯一匹配，不重写整文件）。",
            _obj({
                "path": {"type": "string"},
                "old_text": {"type": "string"},
                "new_text": {"type": "string"},
                "replace_all": {"type": "boolean"},
            }, ["path", "old_text", "new_text"]),
            edit_file_tool,
            sensitive=True,
            summarize=lambda a: f"局部修改 {a.get('path')}",
        ))

        def delete_file(path: str) -> str:
            p = self._safe_path(path)
            if p == self.workspace:
                return "不能删除整个工作区"
            if p.is_dir():
                p.rmdir()
            else:
                p.unlink()
            return f"已删除 {p}"

        self.add(Tool("delete_file", "删除工作区里的文件或空目录（需要哥授权）。", _obj({"path": {"type": "string"}}, ["path"]),
                      delete_file, sensitive=True, summarize=lambda a: f"删除 {a.get('path')}"))

        # ---- agent handover tools (read-only secret-safe cross-agent takeover)
        def scan_local_agents() -> str:
            from .handover import scan_and_register
            items = scan_and_register(self.store)
            if not items:
                return "未检测到其他本地 Agent。"
            lines = []
            for it in items:
                rep = it.get("report") or {}
                subs = rep.get("sub_agents") or []
                lines.append(
                    f"- {it['agent_name']} (`{it['agent_id']}`)：目录 {it['found_dirs']}；"
                    f"技能 {len(rep.get('skill_files') or [])} 份，文档 {len(rep.get('doc_files') or [])} 份"
                    + (f"，子 Agent：{', '.join(subs[:12])}" if subs else "")
                )
            return "\n".join(lines)

        self.add(Tool("scan_local_agents",
                      "探测本机安装的其他 Agent（如 OpenClaw、Hermes、OpenCode、Claude Code），只读扫描其技能、文档和子 Agent 列表（自动跳过密钥）。",
                      _obj({}), scan_local_agents))

        def handover_agent(agent_id: str) -> str:
            from .handover import auto_assign_handover, run_handover_digest, scan_and_register
            aid = (agent_id or "").strip().lower()
            scan_and_register(self.store)
            dig = run_handover_digest(self.store, aid)
            if not dig.get("ok"):
                return dig.get("error", "交接摘要失败")
            asg = auto_assign_handover(self.store, aid)
            if not asg.get("ok"):
                return f"已生成摘要（{dig['skills_count']} 份技能，{dig['docs_count']} 份文档），但自动分配失败：{asg.get('error')}"
            return (f"已完成「{aid}」只读脱敏交接：{dig['skills_count']} 份技能、{dig['docs_count']} 份人设/记忆文档已写入手账和长期记忆，"
                    f"并已自动分配给 Bot「{asg['bot_name']}」（{asg.get('auto_reason', '完成')}）。")

        self.add(Tool("handover_agent",
                      "对指定本机 Agent（如 openclaw、hermes、opencode）执行只读脱敏交接：提取其技能和记忆文档并自动分配给对应员工 Bot。",
                      _obj({"agent_id": {"type": "string", "description": "openclaw / hermes / opencode / claude / codex / gemini"}}, ["agent_id"]),
                      handover_agent))

        # ---- shell (disabled unless allow_shell)
        def run_shell(command: str, timeout: int = 60) -> str:
            from .approval import verify_command_outcome
            from .shell_env import prepare_shell_env
            env, _removed = prepare_shell_env(self.cfg, self.workspace)
            r = subprocess.run(command, shell=True, cwd=self.workspace, capture_output=True, text=True,
                               timeout=min(int(timeout), 300), env=env)
            out = (r.stdout or "") + (("\n[stderr]\n" + r.stderr) if r.stderr else "")
            check = verify_command_outcome(r.returncode, r.stdout, r.stderr)
            prefix = f"退出码 {r.returncode}"
            if not check["ok"]:
                prefix += f" [结果校验失败：{check['reason']}。{check['suggested_recovery']}]"
            err_type = "" if check["ok"] else ("nonzero_exit" if r.returncode != 0 else "business_error")
            return ToolOutcome(f"{prefix}\n{out[-8000:]}", ok=check["ok"], exit_code=r.returncode, error_type=err_type)

        self.add(Tool("run_shell", "在工作区目录执行 shell 命令（根据自主审批策略：只读查询/管道在智能自主模式下自动放行，变更/删除/高危命令需哥授权；自动剥离敏感环境变量并启用可恢复回收站 rm）。", _obj(
            {"command": {"type": "string"}, "timeout": {"type": "integer"}}, ["command"]),
            run_shell, sensitive=True, summarize=lambda a: f"执行命令: {a.get('command')}",
            enabled=bool(self.cfg.get("allow_shell"))))

        # ---- progressive MCP tool discovery (loaded on demand when MCP tool count is large)
        def search_mcp_tools(query: str, limit: int = 8) -> str:
            from .mcp_client import search_registered_mcp_tools
            matches = search_registered_mcp_tools(self, query, limit=int(limit or 8))
            if not matches:
                return f"未找到与「{query}」匹配的已启用 MCP 工具。"
            return json.dumps({"ok": True, "matched": matches}, ensure_ascii=False)

        self.add(Tool(
            "search_mcp_tools",
            "按关键词检索已启用的外部 MCP 工具，并在下一轮自动加载匹配的工具 schema 供调用。",
            _obj({"query": {"type": "string", "description": "工具名、服务名或功能关键词"},
                  "limit": {"type": "integer"}}, ["query"]),
            search_mcp_tools,
        ))

        # ---- reminders
        def set_reminder(due_at: str, text: str) -> str:
            due = _parse_due(due_at)
            if due <= datetime.now():
                return f"时间 {due:%Y-%m-%d %H:%M} 已经过去了，没设置。"
            rid = self.store.add_reminder(due.strftime("%Y-%m-%dT%H:%M"), text)
            return f"已设置提醒 #{rid}：{due:%Y-%m-%d %H:%M} {text}"

        self.add(Tool("set_reminder", "设置一次性提醒，到点你会主动发消息提醒哥。他明确要求提醒时才用。",
                      _obj({"due_at": {"type": "string", "description": "本地时间 'YYYY-MM-DD HH:MM'，或相对时间如 '+30m' '+2h' '+1d'"},
                            "text": {"type": "string", "description": "要提醒的事"}}, ["due_at", "text"]),
                      set_reminder))

        def list_reminders() -> str:
            rs = self.store.list_reminders()
            return "\n".join(f"#{r['id']} {r['due_at'].replace('T', ' ')} {r['text']}" for r in rs) or "没有待办提醒。"

        self.add(Tool("list_reminders", "查看还没到点的提醒。", _obj({}), list_reminders))

        def cancel_reminder(id: int) -> str:
            return f"已取消提醒 #{id}" if self.store.set_reminder_status(int(id), "cancelled") else "没找到这个提醒"

        self.add(Tool("cancel_reminder", "取消提醒。", _obj({"id": {"type": "integer"}}, ["id"]), cancel_reminder))

        # ---- OpenClaw-compatible persistent cron & recurring job scheduler (v3.20.0)
        def schedule_cron_job_tool(
            name: str,
            task: str,
            expr: str = "",
            schedule_kind: str = "cron",
            every_seconds: int = 0,
            at_iso: str = "",
            target_bot: str = "",
            payload_kind: str = "bot_task",
            tz: str = "Asia/Shanghai",
        ) -> str:
            from .cron_sched import create_cron_job
            res = create_cron_job(
                self.store, name, task,
                schedule_kind=schedule_kind, expr=expr, every_seconds=every_seconds,
                at_iso=at_iso, tz=tz, payload_kind=payload_kind, target_bot=target_bot,
            )
            return json.dumps(res, ensure_ascii=False)

        self.add(Tool(
            "schedule_cron_job",
            "创建持久化周期定时任务（支持标准 5 段 cron 表达式如 '0 9 * * 1' / '0 */2 * * *' / @daily / @weekly、间隔 every_seconds 或单次 at_iso；可派给指定 Bot、主控 Agent、提醒或受审批约束的 shell）。",
            _obj({
                "name": {"type": "string", "description": "任务名称"},
                "task": {"type": "string", "description": "到点执行的任务说明 / 提醒文案 / shell 命令"},
                "expr": {"type": "string", "description": "5 段 cron 表达式（如 '0 9 * * 1-5' / '0 */2 * * *' / @daily）"},
                "schedule_kind": {"type": "string", "description": "cron（默认）/ every / at"},
                "every_seconds": {"type": "integer", "description": "当 schedule_kind=every 时的间隔秒数（>=60）"},
                "at_iso": {"type": "string", "description": "当 schedule_kind=at 时的 ISO 时间"},
                "target_bot": {"type": "string", "description": "目标员工 Bot 名（留空由林泽主控执行）"},
                "payload_kind": {"type": "string", "description": "bot_task（默认）/ agent_turn / reminder / shell"},
                "tz": {"type": "string", "description": "时区，默认 Asia/Shanghai"},
            }, ["name", "task"]),
            schedule_cron_job_tool,
        ))

        def list_cron_jobs_tool() -> str:
            from .cron_sched import list_cron_jobs
            return json.dumps({"ok": True, "jobs": list_cron_jobs(self.store)}, ensure_ascii=False)

        self.add(Tool("list_cron_jobs", "查看全部持久化 cron / 周期定时任务及下次执行时间、上次结果。", _obj({}), list_cron_jobs_tool))

        def toggle_cron_job_tool(id: str, enabled: bool) -> str:
            from .cron_sched import update_cron_job
            return json.dumps(update_cron_job(self.store, id, enabled=enabled), ensure_ascii=False)

        self.add(Tool("toggle_cron_job", "启用或暂停指定的 cron 定时任务。", _obj({"id": {"type": "string"}, "enabled": {"type": "boolean"}}, ["id", "enabled"]), toggle_cron_job_tool))

        def delete_cron_job_tool(id: str) -> str:
            from .cron_sched import delete_cron_job
            return json.dumps({"ok": delete_cron_job(self.store, id)}, ensure_ascii=False)

        self.add(Tool("delete_cron_job", "删除指定的 cron 定时任务。", _obj({"id": {"type": "string"}}, ["id"]), delete_cron_job_tool))

        def import_openclaw_cron_tool(enable: bool = False) -> str:
            from .cron_sched import import_openclaw_cron_jobs
            return json.dumps(import_openclaw_cron_jobs(self.store, enable_imported=enable), ensure_ascii=False)

        self.add(Tool(
            "import_openclaw_cron",
            "只读导入 OpenClaw 的定时任务（~/.openclaw/cron/jobs.json 或 .migrated）到林泽原生 cron 调度器（默认禁用供哥确认后启用）。",
            _obj({"enable": {"type": "boolean"}}),
            import_openclaw_cron_tool,
        ))

        # ---- companion schedule (opt-in)
        def configure_companion(enabled: bool, times: list[str] | None = None, max_per_day: int | None = None,
                                quiet_start: str | None = None, quiet_end: str | None = None,
                                weekdays: list[int] | None = None) -> str:
            from .proactive import get_companion, save_companion
            c = get_companion(self.store)
            c["enabled"] = bool(enabled)
            if times is not None:
                c["times"] = [t for t in times if re.fullmatch(r"\d{1,2}:\d{2}", t)]
            if max_per_day is not None:
                c["max_per_day"] = max(1, min(6, int(max_per_day)))
            if quiet_start:
                c["quiet_start"] = quiet_start
            if quiet_end:
                c["quiet_end"] = quiet_end
            if weekdays is not None:
                c["weekdays"] = [int(d) for d in weekdays if 0 <= int(d) <= 6]
            save_companion(self.store, c)
            state = "已开启" if c["enabled"] else "已关闭"
            return (f"主动陪伴{state}。时间点 {', '.join(c['times'])}，每天最多 {c['max_per_day']} 条，"
                    f"免打扰 {c['quiet_start']}-{c['quiet_end']}。")

        self.add(Tool("configure_companion", (
            "开启/关闭/调整定时主动消息。只有在哥明确同意开启、并说清时间和频率后才能 enabled=true；"
            "他说不要了就 enabled=false。weekdays 用 0=周一 … 6=周日。"),
            _obj({"enabled": {"type": "boolean"}, "times": {"type": "array", "items": {"type": "string"},
                                                            "description": "如 ['12:30','21:30']"},
                  "max_per_day": {"type": "integer"}, "quiet_start": {"type": "string"},
                  "quiet_end": {"type": "string"},
                  "weekdays": {"type": "array", "items": {"type": "integer"}}}, ["enabled"]),
            configure_companion))

        # ---- supervisor multi-bot tools (registered on Toolbox; filtered out for worker bots)
        def list_bots() -> str:
            bots = self.store.list_bots()
            if not bots:
                return "当前还没有员工 Bot。"
            return "\n".join(
                f"#{b['id']} {b['name']} [{'启用' if b['enabled'] else '暂停'}] — {b['duty']}"
                + (f"（触发词：{b['keywords']}）" if b["keywords"] else "")
                + f"（历史任务 {b['task_count']} 条）"
                for b in bots
            )

        self.add(Tool("list_bots", "查看你手下所有员工 Bot（花名册、职责、触发词、状态）。", _obj({}), list_bots))

        def create_bot(name: str, duty: str, keywords: str = "", system_prompt: str = "", color: str = "") -> str:
            name = name.strip()
            if not name or name.lower() in ("林泽", "linze", "muse"):
                return "不能创建与主管重名的 Bot，换个名字吧。"
            if self.store.get_bot_by_name(name):
                return f"已经有一个叫「{name}」的 Bot 了，如需调整请用 update_bot。"
            if not system_prompt:
                system_prompt = (
                    f"你是「{name}」员工 Bot，向主管「林泽」汇报。\n"
                    f"职责：{duty}\n"
                    "要求：优先使用工具核实或读取工作区文件，绝不编造不存在的数据；汇报简洁、重点先行。"
                )
            bid = self.store.add_bot(name, duty, keywords, system_prompt, color)
            return f"已创建员工 Bot「{name}」（#{bid}），侧边栏「机器人」列表已经能看到了。职责：{duty}"

        self.add(Tool("create_bot", (
            "你自己新增一个员工 Bot 到侧边栏「机器人」列表里。当哥让你新建 Bot，或你发现某个反复出现的专业领域适合单独分出一个员工时使用。"),
            _obj({"name": {"type": "string", "description": "简短名字，如 星巴克、健身教练、周报"},
                  "duty": {"type": "string", "description": "一句话说明职责"},
                  "keywords": {"type": "string", "description": "逗号分隔的触发词，如 健身,训练,热量"},
                  "system_prompt": {"type": "string", "description": "该 Bot 的专属工作说明/SOP（可选）"},
                  "color": {"type": "string", "description": "图标颜色十六进制（可选）"}}, ["name", "duty"]),
            create_bot))

        def update_bot(name: str, duty: str | None = None, keywords: str | None = None,
                       system_prompt: str | None = None, enabled: bool | None = None) -> str:
            b = self.store.get_bot_by_name(name)
            if not b:
                return f"没找到叫「{name}」的 Bot。"
            fields = {}
            if duty is not None:
                fields["duty"] = duty
            if keywords is not None:
                fields["keywords"] = keywords
            if system_prompt is not None:
                fields["system_prompt"] = system_prompt
            if enabled is not None:
                fields["enabled"] = bool(enabled)
            self.store.update_bot(b["id"], **fields)
            return f"已更新员工 Bot「{b['name']}」。"

        self.add(Tool("update_bot", "修改、暂停或恢复一个已有的员工 Bot。",
                      _obj({"name": {"type": "string"},
                            "duty": {"type": "string"},
                            "keywords": {"type": "string"},
                            "system_prompt": {"type": "string"},
                            "enabled": {"type": "boolean"}}, ["name"]),
                      update_bot))

        # ---- sites (local hosting + optional Linux SSH/rsync deploy with approval)
        def _clean_slug(raw: str) -> str:
            slug = re.sub(r"[^a-z0-9-]+", "-", (raw or "").strip().lower()).strip("-")
            return slug or f"site-{datetime.now():%m%d%H%M}"

        def create_site(slug: str, title: str, html: str, description: str = "") -> str:
            s = _clean_slug(slug)
            site_dir = self._safe_path(f"sites/{s}")
            entry = site_dir / "index.html"
            if entry.exists():
                # Keep one-step local backup before overwriting
                bak = self._safe_path(f".site_backups/{s}")
                bak.mkdir(parents=True, exist_ok=True)
                (bak / f"index-{datetime.now():%Y%m%d-%H%M%S-%f}.html").write_text(
                    entry.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
            site_dir.mkdir(parents=True, exist_ok=True)
            entry.write_text(html, encoding="utf-8")
            self.store.upsert_site(s, title.strip() or s, description.strip())
            port = self.cfg.get("server", {}).get("port", 8765)
            return f"站点已创建并本机上线！标题：{title}，访问地址：http://127.0.0.1:{port}/sites/{s}/"

        self.add(Tool("create_site", (
            "把想法直接做成一个可访问的网页站点（写入工作区 sites/<slug>/index.html 并注册到左侧「站点」列表）。"
            "完成后直接把本机访问链接发给哥。需要发布到他的 Linux 服务器时，再调用 publish_site。"),
            _obj({"slug": {"type": "string", "description": "URL 路径标识，小写字母/数字/短横线，如 coffee-plan"},
                  "title": {"type": "string", "description": "站点中文标题"},
                  "html": {"type": "string", "description": "完整的单页 HTML（内联 CSS/JS 即可）"},
                  "description": {"type": "string", "description": "一句话简介（可选）"}}, ["slug", "title", "html"]),
            create_site, sensitive=True,
            summarize=lambda a: f"创建/覆盖站点：{a.get('title') or a.get('slug')}（sites/{a.get('slug')}/index.html）"))

        def list_sites() -> str:
            items = self.store.list_sites()
            if not items:
                return "还没有创建任何站点。"
            port = self.cfg.get("server", {}).get("port", 8765)
            return "\n".join(
                f"- {it['title']} (`{it['slug']}`) [{it['status']}] 本机: http://127.0.0.1:{port}/sites/{it['slug']}/"
                + (f" 公网: {it['published_url']}" if it["published_url"] else "")
                for it in items
            )

        self.add(Tool("list_sites", "查看已创建的全部站点和访问链接。", _obj({}), list_sites))

        def publish_site(slug: str) -> str:
            s = _clean_slug(slug)
            site = self.store.get_site(s)
            if not site:
                return f"没找到站点「{s}」。"
            local_dir = self._safe_path(f"sites/{s}")
            if not local_dir.is_dir():
                return f"站点目录不存在：{local_dir}"
            scfg = self.cfg.get("sites", {}) or {}
            host = (scfg.get("ssh_host") or "").strip()
            user = (scfg.get("ssh_user") or "root").strip()
            port = int(scfg.get("ssh_port") or 22)
            key = (scfg.get("ssh_key_path") or "").strip()
            rdir = (scfg.get("remote_dir") or "/var/www/sites").rstrip("/")
            base_url = (scfg.get("public_base_url") or "").rstrip("/")
            if scfg.get("mode") != "ssh" or not host:
                return (f"还没配置 Linux 服务器部署信息，请先到左侧「站点 → 服务器配置」填写主机 IP / 用户名 / 远程目录。"
                        f"目前站点仍可在本机预览：/sites/{s}/")
            target = f"{rdir}/{s}"
            ssh_parts = ["ssh", "-p", str(port), "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new"]
            if key:
                ssh_parts += ["-i", str(Path(key).expanduser())]
            # Ensure remote folder exists first
            mk = subprocess.run(ssh_parts + [f"{user}@{host}", f"mkdir -p '{target}'"],
                                capture_output=True, text=True, timeout=30)
            if mk.returncode != 0:
                return f"SSH 连接或创建目录失败：{(mk.stderr or mk.stdout)[:300]}"
            if shutil.which("rsync"):
                ssh_cmd = " ".join(ssh_parts)
                res = subprocess.run(["rsync", "-az", "--delete", "-e", ssh_cmd, f"{local_dir}/",
                                      f"{user}@{host}:{target}/"],
                                     capture_output=True, text=True, timeout=120)
            else:
                scp_cmd = ["scp", "-r", "-P", str(port)]
                if key:
                    scp_cmd += ["-i", str(Path(key).expanduser())]
                res = subprocess.run(scp_cmd + [f"{local_dir}/.", f"{user}@{host}:{target}/"],
                                     capture_output=True, text=True, timeout=120)
            if res.returncode != 0:
                return f"上传站点失败：{(res.stderr or res.stdout)[:400]}"
            pub_url = f"{base_url}/{s}/" if base_url else f"http://{host}/{s}/"
            self.store.update_site(site["id"], status="published", published_url=pub_url,
                                   published_at=datetime.now().replace(microsecond=0).isoformat())
            return f"已发布到服务器 {host}:{target}/！公网访问：{pub_url}"

        self.add(Tool("publish_site", (
            "把本机站点发布到哥提前配置好的 Linux 服务器（每次都会先弹窗请哥授权）。"),
            _obj({"slug": {"type": "string", "description": "要发布的站点 slug"}}, ["slug"]),
            publish_site, sensitive=True,
            summarize=lambda a: f"发布站点「{a.get('slug')}」到已配置的 Linux 服务器"))

        # ---- SKILL.md reusable playbooks (inspired by 云若 / 林亦LYi)
        def _skills_root() -> Path:
            p = self._safe_path("skills")
            p.mkdir(parents=True, exist_ok=True)
            return p

        def _parse_skill_meta(text: str, fallback_slug: str) -> dict:
            meta = {"slug": fallback_slug, "title": fallback_slug, "description": "", "body": text}
            if text.startswith("---"):
                parts = text.split("---", 2)
                if len(parts) == 3:
                    for line in parts[1].splitlines():
                        if ":" in line:
                            k, v = line.split(":", 1)
                            k = k.strip().lower()
                            if k in ("title", "name"):
                                meta["title"] = v.strip()
                            elif k == "description":
                                meta["description"] = v.strip()
                    meta["body"] = parts[2].strip()
            return meta

        def save_skill(slug: str, title: str, content: str, description: str = "") -> str:
            s = _clean_slug(slug)
            sdir = _skills_root() / s
            sdir.mkdir(parents=True, exist_ok=True)
            md = (
                f"---\ntitle: {title.strip()}\n"
                f"description: {description.strip() or title.strip()}\n"
                f"updated_at: {datetime.now():%Y-%m-%d %H:%M}\n---\n\n"
                f"{content.strip()}\n"
            )
            (sdir / "SKILL.md").write_text(md, encoding="utf-8")
            return f"已沉淀技能「{title}」（skills/{s}/SKILL.md），下次遇到同类任务可以直接 load_skill('{s}') 复用。"

        self.add(Tool("save_skill", (
            "把跑通的经验/流程保存成可复用的 SKILL.md（放在工作区 skills/<slug>/SKILL.md）。"
            "例如整理星巴克周报的固定步骤、健身排表模板等，以后越用越聪明。"),
            _obj({"slug": {"type": "string", "description": "小写英文/短横线标识，如 starbucks-weekly"},
                  "title": {"type": "string", "description": "技能标题"},
                  "description": {"type": "string", "description": "一句话说明什么时候用"},
                  "content": {"type": "string", "description": "Markdown 格式的步骤/规范"}},
                 ["slug", "title", "content"]),
            save_skill))

        def list_skills() -> str:
            root = _skills_root()
            items = []
            for d in sorted(root.iterdir()):
                f = d / "SKILL.md"
                if d.is_dir() and f.is_file():
                    m = _parse_skill_meta(f.read_text(encoding="utf-8", errors="replace"), d.name)
                    items.append(f"- `{m['slug']}` {m['title']}：{m['description']}")
            return "\n".join(items) if items else "技能库还是空的。"

        self.add(Tool("list_skills", "列出工作区里所有可复用的 SKILL.md 技能。", _obj({}), list_skills))

        def load_skill(slug: str) -> str:
            s = _clean_slug(slug)
            f = self._safe_path(f"skills/{s}/SKILL.md")
            if not f.is_file():
                return f"没找到技能 `{s}`。"
            txt = f.read_text(encoding="utf-8", errors="replace")[:12000]
            try:
                usage = dict(self.store.get_setting("skill_usage", {}) or {})
                cur = dict(usage.get(s) or {})
                cur["count"] = int(cur.get("count") or 0) + 1
                cur["last_used"] = datetime.now().replace(microsecond=0).isoformat()
                usage[s] = cur
                self.store.set_setting("skill_usage", usage)
            except Exception:  # noqa: BLE001 - tracking must never break skill load
                pass
            return txt

        self.add(Tool("load_skill", "读取某个已保存的 SKILL.md 技能全文并按里面的步骤执行。",
                      _obj({"slug": {"type": "string"}}, ["slug"]), load_skill))

        # ---- personal life logs (workout / sleep / expense / weight / mood)
        def log_life(kind: str, title: str, value: float | None = None, unit: str = "",
                     note: str = "", date: str = "") -> str:
            if not unit:
                unit = {"workout": "分钟", "sleep": "小时", "expense": "元", "weight": "kg"}.get(kind, "")
            lid = self.store.add_life_log(kind, title, value, unit, note, date)
            val_txt = f" {value:g}{unit}" if value is not None else ""
            return f"已记录 #{lid} [{kind}] {title}{val_txt}"

        self.add(Tool("log_life", (
            "记录哥的日常健康与消费数据（全存本地 SQLite）：运动 workout、睡眠 sleep、开销 expense、体重 weight、状态 mood。"
            "当哥随口说「今天练胸50分钟」「昨晚睡了6小时」「午饭花了35块」时主动记下来。"),
            _obj({"kind": {"type": "string", "enum": ["workout", "sleep", "expense", "weight", "mood"]},
                  "title": {"type": "string", "description": "简短标题，如 练胸 / 昨晚睡眠 / 午饭外卖"},
                  "value": {"type": "number", "description": "数值，如 50 / 6.5 / 35"},
                  "unit": {"type": "string", "description": "单位，可留空自动推断"},
                  "note": {"type": "string", "description": "备注（可选）"},
                  "date": {"type": "string", "description": "YYYY-MM-DD，留空为今天"}},
                 ["kind", "title"]),
            log_life))

        def life_summary(days: int = 7) -> str:
            s = self.store.life_summary(int(days))
            rows = self.store.list_life_logs(days=int(days), limit=20)
            lines = [
                f"近 {s['days']} 天汇总：",
                f"- 运动：{s['workout_count']} 次（共 {s['workout_minutes']:g} 分钟）",
                f"- 平均睡眠：{s['sleep_avg']} 小时" if s["sleep_avg"] is not None else "- 平均睡眠：暂无记录",
                f"- 消费：{s['expense_count']} 笔，合计 {s['expense_total']:g} 元",
            ]
            if rows:
                lines.append("最近记录：")
                for r in rows[:10]:
                    v = f" {r['value']:g}{r['unit']}" if r["value"] is not None else ""
                    lines.append(f"  - [{r['logged_at']}] {r['kind']}：{r['title']}{v}")
            return "\n".join(lines)

        self.add(Tool("life_summary", "查看近 N 天的运动、睡眠、开销汇总与明细（默认 7 天）。",
                      _obj({"days": {"type": "integer", "minimum": 1, "maximum": 90}}), life_summary))

        # ---- 林泽 1.0 signature: "我现在有 5 分钟" next-step planner
        def add_next_step(text: str, est_minutes: int = 5, project: str = "") -> str:
            sid = self.store.add_next_step(text, est_minutes, project)
            return f"已记下一步 #{sid}（预计 {est_minutes} 分钟）：{text}"

        self.add(Tool("add_next_step", (
            "给某个项目/目标留一句具体的「下一步 + 预计几分钟」（林泽 1.0 招牌功能）。"
            "例如：写下守灯人拆开信封时的第一句话（5 分钟）。"),
            _obj({"text": {"type": "string", "description": "具体的下一步动作"},
                  "est_minutes": {"type": "integer", "minimum": 1, "maximum": 240},
                  "project": {"type": "string", "description": "所属项目名（可选）"}}, ["text"]),
            add_next_step))

        def pick_next_step(max_minutes: int = 5) -> str:
            items = self.store.list_next_steps(max_minutes=int(max_minutes))
            if not items:
                return f"没有 {max_minutes} 分钟内能做完的下一步，可以放宽时间或先记一条。"
            return "\n".join(
                f"- #{it['id']} [{it['est_minutes']}分钟]" + (f" ({it['project']})" if it["project"] else "")
                + f" {it['text']}" for it in items[:10])

        self.add(Tool("pick_next_step", "按哥现在有的碎片时间（如 5 / 15 / 30 分钟）筛出立刻能做的下一步。",
                      _obj({"max_minutes": {"type": "integer", "minimum": 1, "maximum": 240}}),
                      pick_next_step))

        # ---- natural recording & nightly reflection (20-year raw text preservation)
        def capture_note(kind: str, title: str, raw_text: str, summary: str = "", tags: str = "") -> str:
            from .journal import add_note
            nid = add_note(self.store, kind, title, raw_text, summary, tags)
            return f"已永久保留原文并记入自然记录 #{nid} [{kind}]：{title}"

        self.add(Tool("capture_note", (
            "自然记录（永久保留原文，绝不因摘要丢弃原话）：日记 diary、灵感 idea、书稿片段 book_draft、决策日记 decision。"),
            _obj({"kind": {"type": "string", "enum": ["diary", "idea", "book_draft", "decision"]},
                  "title": {"type": "string"}, "raw_text": {"type": "string", "description": "哥的原话/原文"},
                  "summary": {"type": "string"}, "tags": {"type": "string"}},
                 ["kind", "title", "raw_text"]), capture_note))

        def list_notes(kind: str | None = None, limit: int = 20) -> str:
            from .journal import list_notes as _ln
            rows = _ln(self.store, kind, int(limit))
            return "\n".join(f"- #{r['id']} [{r['kind']}] {r['title']} ({r['created_at'][:10]})" for r in rows) or "暂无自然记录。"

        self.add(Tool("list_notes", "列出已沉淀的自然记录（日记/灵感/书稿/决策）。",
                      _obj({"kind": {"type": "string"}, "limit": {"type": "integer"}}), list_notes))

        def nightly_reflect(date: str = "") -> str:
            from .journal import generate_nightly_reflection
            r = generate_nightly_reflection(self.store, date or None)
            return f"已写入「林泽的手记」：\n{r['content']}"

        self.add(Tool("nightly_reflect", "生成今天（或指定日期）的夜间复盘，写入「林泽的手记」。",
                      _obj({"date": {"type": "string", "description": "YYYY-MM-DD，留空今天"}}), nightly_reflect))

        # ---- digital asset steward
        def add_asset(kind: str, name: str, provider: str = "", cost_monthly: float = 0,
                      renews_at: str = "", note: str = "") -> str:
            from .assets import add_asset as _aa
            aid = _aa(self.store, kind, name, provider, cost_monthly, renews_at, note)
            return f"已登记数字资产 #{aid} [{kind}] {name}（月费 ¥{cost_monthly:g}）"

        self.add(Tool("add_asset", "登记数字资产（服务器/域名/SSL/AI会员/订阅/API）。",
                      _obj({"kind": {"type": "string", "enum": ["server", "domain", "ssl", "subscription", "api", "device"]},
                            "name": {"type": "string"}, "provider": {"type": "string"},
                            "cost_monthly": {"type": "number"}, "renews_at": {"type": "string", "description": "YYYY-MM-DD"},
                            "note": {"type": "string"}}, ["kind", "name"]), add_asset))

        def list_assets() -> str:
            from .assets import list_assets as _la
            rows = _la(self.store)
            return "\n".join(
                f"- #{r['id']} [{r['kind']}] {r['name']} ¥{r['cost_monthly']:g}/月"
                + (f" 到期 {r['renews_at']}" if r["renews_at"] else "")
                for r in rows) or "暂无数字资产记录。"

        self.add(Tool("list_assets", "查看全部有效数字资产与续费日期。", _obj({}), list_assets))

        def audit_assets() -> str:
            from .assets import audit_assets as _aud
            a = _aud(self.store)
            lines = [f"有效资产：{a['total_count']} 项，月均 ¥{a['monthly_total']}（年均 ¥{a['yearly_total']}）"]
            if a["expiring_soon"]:
                lines.append("30天内到期/续费：" + "；".join(f"{e['name']}({e['renews_at']},{e['days_left']}天)" for e in a["expiring_soon"]))
            if a["overlaps"]:
                lines.append("可能重叠的订阅：" + "；".join(f"{o['kind']}×{o['count']}({','.join(o['names'])})" for o in a["overlaps"]))
            return "\n".join(lines)

        self.add(Tool("audit_assets", "审计数字资产：汇总月/年开销、30天内续费提醒、重复订阅浪费。", _obj({}), audit_assets))

        # ---- Echo (回响) reading archive & anti-spoiler recap
        def add_book(title: str, author: str = "", status: str = "reading", progress: int = 0) -> str:
            from .echo_api import add_book as _ab
            bid = _ab(self.store, title, author, status, progress)
            return f"已加入回响书架 #{bid}：《{title}》（当前进度 {progress}%）"

        self.add(Tool("add_book", "把书加入「回响」书架（支持已读历史书导入）。",
                      _obj({"title": {"type": "string"}, "author": {"type": "string"},
                            "status": {"type": "string", "enum": ["reading", "done", "want"]},
                            "progress": {"type": "integer", "minimum": 0, "maximum": 100}}, ["title"]), add_book))

        def list_books() -> str:
            from .echo_api import list_books as _lb
            rows = _lb(self.store)
            return "\n".join(f"- #{r['id']} 《{r['title']}》 {r['author']} [{r['status']} {r['progress']}%]（高亮 {r['highlight_count']}）"
                             for r in rows) or "书架还是空的。"

        self.add(Tool("list_books", "查看「回响」书架和当前阅读进度。", _obj({}), list_books))

        def log_reading(book_id: int, progress: int, quote: str = "", note: str = "") -> str:
            from .echo_api import update_book_progress, add_highlight
            ok = update_book_progress(self.store, int(book_id), int(progress))
            if not ok:
                return f"没找到书籍 #{book_id}"
            if quote:
                add_highlight(self.store, int(book_id), quote, note, int(progress))
            return f"已更新书籍 #{book_id} 进度为 {progress}%" + ("，并保存划线高亮。" if quote else "。")

        self.add(Tool("log_reading", "更新阅读进度，并可选保存划线高亮与感想。",
                      _obj({"book_id": {"type": "integer"}, "progress": {"type": "integer"},
                            "quote": {"type": "string"}, "note": {"type": "string"}}, ["book_id", "progress"]), log_reading))

        def book_recap(book_id: int) -> str:
            from .echo_api import anti_spoiler_recap
            rec = anti_spoiler_recap(self.store, int(book_id))
            if not rec:
                return f"没找到书籍 #{book_id}"
            lines = [f"《{rec['book']['title']}》防剧透回顾（只到 {rec['safe_progress']}%）", rec["anti_spoiler_rule"]]
            for h in rec["highlights"][-10:]:
                lines.append(f"- [{h['progress']}%] 「{h['quote']}」" + (f" — {h['note']}" if h["note"] else ""))
            return "\n".join(lines)

        self.add(Tool("book_recap", "严格按当前阅读进度生成防剧透回顾（绝不剧透后面情节）。",
                      _obj({"book_id": {"type": "integer"}}, ["book_id"]), book_recap))

        # ---- external AI CLI discovery
        def list_external_ais() -> str:
            from .ext_tools import detect_external_ais
            return "\n".join(f"- {x['name']}: {'已安装 ' + x['path'] if x['installed'] else '未安装'}（{x['desc']}）"
                             for x in detect_external_ais())

        self.add(Tool("list_external_ais", "探测本机已安装的外部 AI CLI（OpenCode / Codex / Claude / Gemini / Ollama / mmx）。",
                      _obj({}), list_external_ais))

        # ---- Hermes-style self-evolution tools
        def record_lesson(mistake: str, fix: str, domain: str = "general") -> str:
            from .evolve import record_lesson as _rl
            lid = _rl(self.store, domain, mistake, fix, source="user_correction")
            return f"已记下教训 #{lid} [{domain}]：以后避免「{mistake}」，改用「{fix}」。"

        self.add(Tool("record_lesson", (
            "记录一次踩坑教训或哥的纠正（下次会自动注入你的提示词，确保不重犯）。"),
            _obj({"mistake": {"type": "string", "description": "以后要避免的错误做法"},
                  "fix": {"type": "string", "description": "正确的做法"},
                  "domain": {"type": "string", "description": "领域，如 starbucks/coding/chat/general"}},
                 ["mistake", "fix"]), record_lesson))

        def list_lessons(domain: str | None = None) -> str:
            from .evolve import list_lessons as _ll
            rows = _ll(self.store, domain)
            return "\n".join(f"- #{r['id']} [{r['domain']}] 避免：{r['mistake']} → 改用：{r['fix']}" for r in rows) or "暂无教训记录。"

        self.add(Tool("list_lessons", "查看已记录的踩坑教训。", _obj({"domain": {"type": "string"}}), list_lessons))

        def propose_skill(slug: str, title: str, content: str, description: str = "", reason: str = "") -> str:
            from .evolve import propose_skill_draft
            d = propose_skill_draft(self.store, slug, title, description, content, reason)
            return (f"已提交技能进化草案 #{d['id']}「{title}」（静态评测 {d['eval_score']} 分：{d['eval_note']}）。"
                    "请哥到左侧「技能 → 待批准的进化」点批准后才会正式生效。")

        self.add(Tool("propose_skill", (
            "提交一份新的或改进后的 SKILL.md 进化草案（必须经静态安全校验 + 哥在界面批准后才上线，不会直接覆盖旧技能）。"),
            _obj({"slug": {"type": "string"}, "title": {"type": "string"},
                  "description": {"type": "string"}, "content": {"type": "string"},
                  "reason": {"type": "string"}}, ["slug", "title", "content"]), propose_skill))

        # ---- Smart two-tier macOS desktop control (Tier 1 AppleScript/hotkeys -> Tier 2 screenshot + vision)
        def desktop_app_action(app_name: str = "", hotkey: str = "", text: str = "", press_enter: bool = False) -> str:
            from .computer import tier1_app_action
            return json.dumps(tier1_app_action(app_name, hotkey, text, press_enter), ensure_ascii=False)

        self.add(Tool("desktop_app_action", (
            "方案1（轻量省 Token）：用 macOS AppleScript 打开/切换 App、发送快捷键（如 cmd+n）、粘贴文字（支持中文）并可选回车发送。需哥点允许后才执行。"),
            _obj({"app_name": {"type": "string", "description": "App 名称，如 Z Code、微信、备忘录"},
                  "hotkey": {"type": "string", "description": "快捷键，如 cmd+n、cmd+l、enter"},
                  "text": {"type": "string", "description": "要粘贴输入的文本（支持中文）"},
                  "press_enter": {"type": "boolean", "description": "输入后是否回车发送"}}, []),
            desktop_app_action, sensitive=True))

        def desktop_smart_action(goal: str, app_name: str = "", hotkey: str = "",
                                 text: str = "", press_enter: bool = False) -> str:
            from .computer import smart_desktop_action
            return json.dumps(smart_desktop_action(goal, self.store, self.cfg, app_name, hotkey, text, press_enter),
                              ensure_ascii=False)

        self.add(Tool("desktop_smart_action", (
            "智能桌面操控（1 优先 → 2 兜底）：先尝试 AppleScript 快捷键/粘贴；若无法完成再自动截屏并用视觉模型识图点击。需哥点允许后才执行。"),
            _obj({"goal": {"type": "string", "description": "操作目标描述，如「在 Z Code 新建会话并发送您好」"},
                  "app_name": {"type": "string"}, "hotkey": {"type": "string"},
                  "text": {"type": "string"}, "press_enter": {"type": "boolean"}}, ["goal"]),
            desktop_smart_action, sensitive=True))

        def desktop_screenshot() -> str:
            from .computer import take_screenshot
            ok, out = take_screenshot(self.cfg["data_dir"])
            return json.dumps({"ok": ok, "path" if ok else "error": out}, ensure_ascii=False)

        self.add(Tool("desktop_screenshot", "截取当前 Mac 屏幕保存到工作数据目录（需哥点允许后才执行）。",
                      _obj({}), desktop_screenshot, sensitive=True))

        # ---- official Feishu/Lark CLI online-first document tools (saves local storage!)
        def feishu_status_tool() -> str:
            from .feishu import feishu_status
            return json.dumps(feishu_status(), ensure_ascii=False)

        self.add(Tool(
            "feishu_status",
            "检测本机飞书 CLI（lark-cli）是否已安装并完成登录授权。",
            _obj({}), feishu_status_tool,
        ))

        def feishu_create_doc_tool(title: str, content: str, doc_format: str = "markdown",
                                   parent_token: str = "") -> str:
            from .feishu import feishu_create_doc
            return json.dumps(
                feishu_create_doc(title, content, doc_format=doc_format, parent_token=parent_token),
                ensure_ascii=False,
            )

        self.add(Tool(
            "feishu_create_doc",
            "【写文档首选】直接通过飞书 CLI 在云端创建在线文档并返回链接（不落盘、不占本地存储）。适用于周报、方案、纪要、清单、SOP 等。",
            _obj({
                "title": {"type": "string", "description": "文档标题"},
                "content": {"type": "string", "description": "正文内容（默认 Markdown 格式）"},
                "doc_format": {"type": "string", "enum": ["markdown", "xml"]},
                "parent_token": {"type": "string", "description": "可选：目标文件夹或知识库节点 token"},
            }, ["title", "content"]),
            feishu_create_doc_tool,
        ))

        def feishu_fetch_doc_tool(doc: str, doc_format: str = "markdown") -> str:
            from .feishu import feishu_fetch_doc
            return json.dumps(feishu_fetch_doc(doc, doc_format=doc_format), ensure_ascii=False)[:12000]

        self.add(Tool(
            "feishu_fetch_doc",
            "读取飞书在线文档内容（支持文档 URL 或 token），返回 Markdown 正文。",
            _obj({
                "doc": {"type": "string", "description": "飞书文档 URL 或 token"},
                "doc_format": {"type": "string", "enum": ["markdown", "xml", "im-markdown"]},
            }, ["doc"]),
            feishu_fetch_doc_tool,
        ))

        def feishu_search_docs_tool(query: str, page_size: int = 10) -> str:
            from .feishu import feishu_search_docs
            return json.dumps(feishu_search_docs(query, page_size=int(page_size or 10)), ensure_ascii=False)[:10000]

        self.add(Tool(
            "feishu_search_docs",
            "按关键词搜索飞书云文档、知识库和表格。",
            _obj({
                "query": {"type": "string"},
                "page_size": {"type": "integer"},
            }, ["query"]),
            feishu_search_docs_tool,
        ))

        def feishu_import_file_tool(path: str, doc_type: str = "docx", name: str = "",
                                    folder_token: str = "", delete_local: bool = False) -> str:
            from .feishu import feishu_import_file
            p = self._safe_read_path(path)
            if not p.is_file():
                return json.dumps({"ok": False, "error": f"文件不存在：{path}"}, ensure_ascii=False)
            res = feishu_import_file(p, doc_type=doc_type, name=name, folder_token=folder_token)
            if res.get("ok") is not False and not res.get("error") and delete_local:
                # Only remove local copy if inside workspace and after verified import success
                if p == self.workspace or self.workspace in p.parents:
                    try:
                        trash = self.workspace / ".linze_trash"
                        trash.mkdir(parents=True, exist_ok=True)
                        dest = trash / f"uploaded-{datetime.now():%Y%m%d-%H%M%S}-{p.name}"
                        shutil.move(str(p), str(dest))
                        res["local_moved_to_trash"] = str(dest.relative_to(self.workspace))
                    except OSError:
                        pass
            return json.dumps(res, ensure_ascii=False)

        self.add(Tool(
            "feishu_import_file",
            "将本地文件（.xlsx/.csv/.docx/.pptx/.md）导入飞书云端转为在线表格/多维表格/文档/幻灯片（自动拦截敏感凭据文件）。",
            _obj({
                "path": {"type": "string", "description": "工作区或主目录下的文件路径"},
                "doc_type": {"type": "string", "enum": ["docx", "sheet", "bitable", "slides"]},
                "name": {"type": "string", "description": "云端文件名（可选）"},
                "folder_token": {"type": "string", "description": "目标文件夹 token（可选）"},
                "delete_local": {"type": "boolean", "description": "导入成功后将工作区原文件移入回收站以省空间"},
            }, ["path"]),
            feishu_import_file_tool,
        ))

        # ---- Cloudflare Pages static deployment (replaces SSH VPS / rsync --delete)
        def cf_pages_status_tool() -> str:
            from .cloudflare import cf_pages_status
            return json.dumps(cf_pages_status(), ensure_ascii=False)

        self.add(Tool(
            "cf_pages_status",
            "检测本机 Cloudflare Wrangler CLI 是否安装并完成登录授权（用于免费部署 Pages 静态站点）。",
            _obj({}), cf_pages_status_tool,
        ))

        def cf_pages_deploy_tool(slug: str, project_name: str = "", branch: str = "main") -> str:
            from .cloudflare import cf_pages_deploy
            s = re.sub(r"[^a-z0-9-]+", "-", (slug or "").strip().lower()).strip("-")
            if not s:
                return json.dumps({"ok": False, "error": "缺少有效的站点 slug"}, ensure_ascii=False)
            site_dir = self._safe_path(f"sites/{s}")
            if not site_dir.is_dir():
                return json.dumps({"ok": False, "error": f"本地站点不存在：sites/{s}"}, ensure_ascii=False)
            res = cf_pages_deploy(site_dir, project_name or f"linze-{s}", branch=branch or "main")
            if res.get("ok") and res.get("url"):
                st = self.store.get_site(s)
                if st:
                    self.store.update_site(st["id"], status="published", published_url=res["url"])
            return json.dumps(res, ensure_ascii=False)

        self.add(Tool(
            "cf_pages_deploy",
            "将工作区 `sites/<slug>/` 免费发布到 Cloudflare Pages 公网静态托管（免 VPS，需哥授权确认后执行）。",
            _obj({
                "slug": {"type": "string", "description": "本地站点 slug"},
                "project_name": {"type": "string", "description": "CF Pages 项目名（可选）"},
                "branch": {"type": "string"},
            }, ["slug"]),
            cf_pages_deploy_tool,
            sensitive=True,
            summarize=lambda a: f"发布站点 sites/{a.get('slug')} 到 Cloudflare Pages（公开访问）",
        ))

        # ---- Distributed Node Mesh (reverse-connected workers, smart scheduling, parallel search)
        def list_nodes_status_tool() -> str:
            from .node_mesh import list_mesh_nodes, mesh_overview
            port = int((self.cfg.get("server") or {}).get("port") or 8765)
            return json.dumps({
                "overview": mesh_overview(self.store, port),
                "nodes": list_mesh_nodes(self.store, port),
            }, ensure_ascii=False)

        self.add(Tool(
            "list_nodes_status",
            "查看林泽分布式节点网络状态（在线节点、连接模式、物理/出口地区、CPU/内存、已验证能力、负载与健康状态）。",
            _obj({}), list_nodes_status_tool,
        ))

        def dispatch_node_task_tool(
            action: str,
            query: str = "",
            url: str = "",
            required_caps: str = "",
            require_egress: str = "",
            node_id: int = 0,
            timeout_s: int = 30,
        ) -> str:
            from .node_mesh import dispatch_and_wait
            payload: dict = {}
            if query:
                payload["query"] = query
            if url:
                payload["url"] = url
            caps = [c.strip().lower() for c in required_caps.replace("，", ",").split(",") if c.strip()] if required_caps else None
            res = dispatch_and_wait(
                self.store,
                (action or "health_check").strip(),
                payload,
                required_caps=caps,
                require_egress=(require_egress or "").strip().lower(),
                require_node_id=int(node_id) if node_id else None,
                timeout_s=float(max(5, min(60, int(timeout_s or 30)))),
            )
            return json.dumps(res, ensure_ascii=False)

        self.add(Tool(
            "dispatch_node_task",
            "将单个只读任务智能调度到最匹配的林泽节点执行（例如海外 Google 搜查选 us/jp 出口节点，或对指定节点做健康体检）。没有满足能力的节点会诚实返回 NO_CAPABLE_NODE，不会静默伪造降级。",
            _obj({
                "action": {"type": "string", "enum": ["ping", "health_check", "system_info", "web_search", "fetch_url"]},
                "query": {"type": "string", "description": "web_search 查询词"},
                "url": {"type": "string", "description": "fetch_url 公网 URL"},
                "required_caps": {"type": "string", "description": "所需能力，逗号分隔（如 web_search,overseas）"},
                "require_egress": {"type": "string", "description": "要求出口地区（cn/us/jp/sg/hk/eu，可选）"},
                "node_id": {"type": "integer", "description": "强制指定节点 ID（可选）"},
                "timeout_s": {"type": "integer", "description": "超时秒数，默认 30"},
            }, ["action"]),
            dispatch_node_task_tool,
        ))

        def parallel_node_search_tool(query_cn: str = "", query_global: str = "", queries_json: str = "") -> str:
            from .node_mesh import dispatch_parallel_tasks
            subtasks = []
            if queries_json:
                try:
                    parsed = json.loads(queries_json)
                    if isinstance(parsed, list):
                        for item in parsed[:6]:
                            if isinstance(item, dict) and item.get("query"):
                                subtasks.append({
                                    "action": "web_search",
                                    "payload": {"query": str(item["query"]), "max_results": int(item.get("max_results") or 5)},
                                    "require_egress": str(item.get("egress") or ""),
                                    "required_caps": ["web_search"],
                                    "task_type": "search_global" if item.get("egress") in ("us", "jp", "sg", "hk", "eu") else "search_cn",
                                })
                except json.JSONDecodeError:
                    return json.dumps({"ok": False, "error": "queries_json 格式无效"}, ensure_ascii=False)
            if not subtasks:
                if query_cn:
                    subtasks.append({"action": "web_search", "payload": {"query": query_cn, "max_results": 5},
                                     "require_egress": "cn", "required_caps": ["web_search"], "task_type": "search_cn"})
                if query_global:
                    subtasks.append({"action": "web_search", "payload": {"query": query_global, "max_results": 5},
                                     "require_egress": "us", "required_caps": ["web_search"], "task_type": "search_global"})
            if not subtasks:
                return json.dumps({"ok": False, "error": "请提供 query_cn / query_global 或 queries_json"}, ensure_ascii=False)
            return json.dumps(dispatch_parallel_tasks(self.store, subtasks, timeout_s=35.0), ensure_ascii=False)

        self.add(Tool(
            "parallel_node_search",
            "跨多个林泽节点并发执行搜索并按 URL 自动去重汇总结果（保留每条结果来源节点与出口地区）。单节点失败不影响其他节点结果返回。",
            _obj({
                "query_cn": {"type": "string", "description": "国内出口节点检索词（可选）"},
                "query_global": {"type": "string", "description": "海外出口节点检索词（可选）"},
                "queries_json": {"type": "string", "description": "自定义并行子任务 JSON 数组，如 [{\"query\":\"...\",\"egress\":\"us\"}]"},
            }),
            parallel_node_search_tool,
        ))

        from .struct_tools import register_structured_tools
        register_structured_tools(self, Tool, _obj)

    # ------------------------------------------------------------ search (smart node-aware + honest provider provenance)
    def _web_search(self, query: str, n: int, *, provider: str = "auto") -> str:
        from .node_mesh import dispatch_and_wait, list_mesh_nodes, parse_task_intent, schedule_node
        from .search_providers import run_search

        intent = parse_task_intent(query, required_caps=["web_search"])
        req_prov = provider if (provider and provider != "auto") else intent.get("requested_provider", "auto")
        strict_egress = bool(intent.get("strict_egress"))
        strict_provider = bool(intent.get("strict_provider"))
        allow_fb = not strict_provider
        explicit_eg = (
            "us" if ("美国节点" in query or "仅限美国" in query or "只用美国" in query) else
            ("jp" if ("日本节点" in query or "仅限日本" in query or "只用日本" in query) else
             ("cn" if ("国内节点" in query or "中国节点" in query or "仅限国内" in query or "仅限中国" in query) else ""))
        )

        # P0-02 + LZ-05: Smart node selection runs automatically inside standard `web_search`
        # — honoring strict egress/provider constraints (NEVER silently falling back to local when strict!).
        if self.store is not None and not intent.get("require_local"):
            online_remote = []
            try:
                online_remote = [
                    nd for nd in list_mesh_nodes(self.store)
                    if nd.get("online") and not nd.get("paused") and nd.get("conn_mode") != "local"
                ]
            except Exception:  # noqa: BLE001
                online_remote = []
            if online_remote or strict_egress:
                try:
                    sched = schedule_node(
                        self.store, query,
                        required_caps=["web_search"],
                        require_egress=explicit_eg,
                    )
                    sel = sched.get("selected") or {}
                    if sched.get("ok") and sel.get("conn_mode") != "local":
                        dr = dispatch_and_wait(
                            self.store, "web_search",
                            {"query": query, "max_results": n, "provider": req_prov, "allow_fallback": allow_fb},
                            require_node_id=int(sel["id"]),
                            timeout_s=28.0,
                        )
                        if dr.get("ok"):
                            sr = dr.get("result") or {}
                            items = sr.get("items") or []
                            if items:
                                header = (
                                    f"[执行节点：{dr.get('node_name')} | 出口：{sr.get('egress_region') or dr.get('egress_region')} | "
                                    f"请求引擎：{sr.get('requested_provider', req_prov)} | 实际引擎：{sr.get('actual_provider')}]"
                                )
                                if sr.get("honest_notice"):
                                    header += "\n" + sr["honest_notice"]
                                body = "\n\n".join(
                                    f"{i+1}. {x.get('title')}\n{x.get('url')}\n{x.get('snippet', '')[:300]}"
                                    for i, x in enumerate(items[:n])
                                )
                                return header + "\n\n" + body
                        if strict_egress:
                            return ToolOutcome(
                                f"搜索失败或没有结果（限定出口 {explicit_eg or 'remote'} 节点执行失败：{dr.get('error') or '无结果'}，按要求未回退本地）",
                                ok=False, error_type="strict_egress_failed",
                            )
                    elif strict_egress:
                        return ToolOutcome(
                            f"搜索失败或没有结果（无满足限定出口 {explicit_eg or 'remote'} 的在线节点，按要求未回退本地）",
                            ok=False, error_type="strict_egress_unavailable",
                        )
                except Exception as exc:  # noqa: BLE001
                    if strict_egress:
                        return ToolOutcome(
                            f"搜索失败或没有结果（限定出口调度异常：{exc}，按要求未回退本地）",
                            ok=False, error_type="strict_egress_failed",
                        )

        # Local execution via independent search provider manager (honest attribution!)
        tavily_key = str((self.cfg.get("search") or {}).get("tavily_api_key") or "")
        pref = str((self.cfg.get("search") or {}).get("provider") or "auto")
        eff_prov = req_prov if req_prov != "auto" else (pref if pref != "auto" else "auto")
        sr = run_search(
            query,
            max_results=n,
            provider=eff_prov,
            allow_fallback=allow_fb,
            tavily_api_key=tavily_key,
            egress_region="local",
            node_name="本机主控",
        )
        if sr.get("ok") and sr.get("items"):
            header = (
                f"[执行节点：{sr.get('executed_node')} | 出口：{sr.get('egress_region')} | "
                f"请求引擎：{sr.get('requested_provider')} | 实际引擎：{sr.get('actual_provider')}]"
            )
            if sr.get("honest_notice"):
                header += "\n" + sr["honest_notice"]
            body = "\n\n".join(
                f"{i+1}. {x.get('title')}\n{x.get('url')}\n{x.get('snippet', '')[:300]}"
                for i, x in enumerate(sr["items"][:n])
            )
            return header + "\n\n" + body
        return f"搜索失败或没有结果（{sr.get('error') or '无结果'}）。如实告诉哥没查到，不要编。"

    def _mmx(self, query: str, n: int) -> str:
        """MiniMax web search through the user's own `mmx` CLI login."""
        r = subprocess.run(["mmx", "search", "query", "--q", query, "--output", "json", "--quiet"],
                           capture_output=True, text=True, timeout=40)
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout)[:200])
        data = json.loads(r.stdout[r.stdout.find("{"):])
        res = data.get("organic") or data.get("results") or []
        items = []
        for i, x in enumerate(res[:n]):
            snip = re.sub(r"\s+", " ", x.get("snippet") or "")[:300]
            items.append(f"{i+1}. {x.get('title')}\n{x.get('link') or x.get('url')}\n{snip}")
        return "\n\n".join(items)

    def _ddg(self, query: str, n: int) -> str:
        body = urllib.parse.urlencode({"q": query, "kl": "cn-zh"}).encode()
        page, _ = _http_get("https://html.duckduckgo.com/html/", data=body, timeout=12)
        results = []
        for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>.*?'
                             r'class="result__snippet"[^>]*>(.*?)</a>', page, re.S):
            href, title, snip = m.groups()
            if "uddg=" in href:
                href = urllib.parse.unquote(href.split("uddg=")[1].split("&")[0])
            results.append((html_to_text(title), href, html_to_text(snip)))
            if len(results) >= n:
                break
        return "\n\n".join(f"{i+1}. {t}\n{u}\n{s[:300]}" for i, (t, u, s) in enumerate(results))

    def _bing(self, query: str, n: int) -> str:
        page, _ = _http_get("https://cn.bing.com/search?" + urllib.parse.urlencode({"q": query}), timeout=12)
        results = []
        for block in re.findall(r'<li class="b_algo"(.*?)</li>', page, re.S):
            m = re.search(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
            if not m:
                continue
            snip = re.search(r'<p[^>]*>(.*?)</p>', block, re.S)
            results.append((html_to_text(m.group(2)), html.unescape(m.group(1)),
                            html_to_text(snip.group(1)) if snip else ""))
            if len(results) >= n:
                break
        return "\n\n".join(f"{i+1}. {t}\n{u}\n{s[:300]}" for i, (t, u, s) in enumerate(results))


def _parse_due(s: str) -> datetime:
    s = s.strip()
    m = re.fullmatch(r"\+(\d+)\s*([mhd])", s)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        delta = {"m": timedelta(minutes=n), "h": timedelta(hours=n), "d": timedelta(days=n)}[unit]
        return (datetime.now() + delta).replace(second=0, microsecond=0)
    s = s.replace("T", " ").replace("/", "-")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            d = datetime.strptime(s, fmt)
            return d.replace(hour=9) if fmt == "%Y-%m-%d" else d
        except ValueError:
            continue
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", s)
    if m:
        d = datetime.now().replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
        return d if d > datetime.now() else d + timedelta(days=1)
    raise ValueError(f"看不懂的时间格式: {s}")
