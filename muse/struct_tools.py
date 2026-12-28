"""Structured, range-controlled read-only diagnostic tools (LinZe v3.19.0).

Replaces fragile ad-hoc shell commands (`ls | grep`, `openclaw browser --help | head`,
`curl 127.0.0.1:18800/json | python3 -c ...`, `tail logs`) with safe, zero-approval,
structured tools returning clean JSON.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import urllib.request
from pathlib import Path
from typing import Any

from .approval import _touches_secret, verify_command_outcome

ALLOWED_HELP_CLIS = frozenset({
    "openclaw", "hermes", "mmx", "git", "python3", "node", "npm", "ffmpeg", "ollama", "docker", "lark-cli",
})

_LOG_ROOTS = (
    Path.home() / "Library" / "Logs",
    Path.home() / ".linze",
    Path.home() / ".openclaw" / "logs",
    Path.home() / ".openclaw" / "workspace",
)


def register_structured_tools(toolbox, Tool, _obj) -> None:
    """Register all 9 structured L0 read-only diagnostic tools on a Toolbox instance."""

    def search_files(pattern: str, directory: str = ".", content_query: str = "", max_results: int = 40) -> str:
        base = toolbox._safe_read_path(directory)
        if not base.is_dir():
            return json.dumps({"ok": False, "error": f"目录不存在：{directory}"}, ensure_ascii=False)
        if base in (Path.home().resolve(), Path("/")):
            return json.dumps({"ok": False, "error": "请指定具体子目录，禁止对主目录或根目录全盘扫描"}, ensure_ascii=False)
        pat = (pattern or "*").strip()
        cq = (content_query or "").strip().lower()
        hits: list[dict[str, Any]] = []
        cap = max(1, min(100, int(max_results or 40)))
        for p in base.rglob(pat):
            if len(hits) >= cap:
                break
            if not p.is_file() or toolbox._is_secret_path(p) or _touches_secret(str(p)):
                continue
            item: dict[str, Any] = {"path": str(p), "name": p.name, "size": p.stat().st_size}
            if cq:
                try:
                    txt = p.read_text(encoding="utf-8", errors="ignore")
                    if cq not in txt.lower():
                        continue
                    for ln_no, ln in enumerate(txt.splitlines(), 1):
                        if cq in ln.lower():
                            item["match_line"] = ln_no
                            item["snippet"] = ln.strip()[:160]
                            break
                except OSError:
                    continue
            hits.append(item)
        return json.dumps({"ok": True, "directory": str(base), "count": len(hits), "hits": hits}, ensure_ascii=False)

    toolbox.add(Tool(
        "search_files",
        "【L0免审批】在授权工作区或指定子目录内按文件名通配符或文本内容安全检索（自动拦截密钥文件）。",
        _obj({
            "pattern": {"type": "string", "description": "文件名模式，如 '*.py' / '*adt*' / '*'"},
            "directory": {"type": "string", "description": "起始目录（相对工作区或 ~/.openclaw/...）"},
            "content_query": {"type": "string", "description": "可选：同时按文本内容筛选"},
            "max_results": {"type": "integer"},
        }, ["pattern"]),
        search_files,
    ))

    def inspect_process(keyword: str = "", limit: int = 30) -> str:
        kw = (keyword or "").strip().lower()
        try:
            r = subprocess.run(["ps", "-axo", "pid,pcpu,pmem,comm,args"], capture_output=True, text=True, timeout=8)
            rows = []
            for ln in r.stdout.splitlines()[1:]:
                if kw and kw not in ln.lower():
                    continue
                rows.append(ln.strip()[:220])
                if len(rows) >= max(1, min(80, int(limit or 30))):
                    break
            return json.dumps({"ok": True, "count": len(rows), "processes": rows}, ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001
            return json.dumps({"ok": False, "error": str(exc)[:160]}, ensure_ascii=False)

    toolbox.add(Tool(
        "inspect_process",
        "【L0免审批】只读查询当前本机进程列表（可按关键词筛选，如 openclaw / chrome / linze）。",
        _obj({"keyword": {"type": "string"}, "limit": {"type": "integer"}}),
        inspect_process,
    ))

    def check_service(name: str = "", port: int = 0) -> str:
        res: dict[str, Any] = {"ok": True}
        if port:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(1.5)
            try:
                res["port"] = int(port)
                res["tcp_listening"] = (s.connect_ex(("127.0.0.1", int(port))) == 0)
            finally:
                s.close()
        if name and shutil.which("launchctl"):
            r = subprocess.run(["launchctl", "list"], capture_output=True, text=True, timeout=6)
            matched = [ln.strip() for ln in r.stdout.splitlines() if name.lower() in ln.lower()][:15]
            res["launchd_matches"] = matched
        return json.dumps(res, ensure_ascii=False)

    toolbox.add(Tool(
        "check_service",
        "【L0免审批】只读检查本机端口是否监听或 launchd 服务状态。",
        _obj({"name": {"type": "string"}, "port": {"type": "integer"}}),
        check_service,
    ))

    def get_cli_help(cli: str, subcommand: str = "", flag: str = "--help") -> str:
        c = (cli or "").strip().lower()
        if c not in ALLOWED_HELP_CLIS:
            return json.dumps({"ok": False, "error": f"CLI「{c}」不在安全帮助白名单"}, ensure_ascii=False)
        if not shutil.which(c):
            return json.dumps({"ok": False, "error": f"未安装 CLI：{c}"}, ensure_ascii=False)
        fl = flag if flag in ("--help", "-h", "--version", "-V") else "--help"
        argv = [c]
        for tok in (subcommand or "").split()[:3]:
            if re.fullmatch(r"[a-zA-Z0-9_-]+", tok):
                argv.append(tok)
        argv.append(fl)
        r = subprocess.run(argv, capture_output=True, text=True, timeout=10)
        out = (r.stdout + ("\n" + r.stderr if r.stderr else "")).strip()[:4000]
        check = verify_command_outcome(r.returncode, r.stdout, r.stderr)
        return json.dumps({"ok": check["ok"], "cmd": " ".join(argv), "check": check, "output": out}, ensure_ascii=False)

    toolbox.add(Tool(
        "get_cli_help",
        "【L0免审批】查看已安装工具（openclaw/hermes/mmx/git/python3/node/lark-cli 等）当前版本的真实 --help 或 --version。",
        _obj({"cli": {"type": "string"}, "subcommand": {"type": "string"}, "flag": {"type": "string"}}, ["cli"]),
        get_cli_help,
    ))

    def browser_status(cdp_port: int = 18800) -> str:
        info: dict[str, Any] = {"ok": True, "cdp_port": int(cdp_port), "cdp_online": False}
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{int(cdp_port)}/json/version", timeout=2.5) as resp:
                info["cdp_online"] = (resp.status == 200)
                info["cdp_version"] = json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception as exc:  # noqa: BLE001
            info["cdp_error"] = f"{type(exc).__name__}: {str(exc)[:100]}"
        if shutil.which("openclaw"):
            r = subprocess.run(["openclaw", "browser", "status"], capture_output=True, text=True, timeout=8)
            info["openclaw_browser_status"] = (r.stdout + r.stderr).strip()[:1200]
        return json.dumps(info, ensure_ascii=False)

    toolbox.add(Tool(
        "browser_status",
        "【L0免审批】只读检查已授权本机浏览器 CDP（默认 18800 端口）及 OpenClaw 浏览器状态。",
        _obj({"cdp_port": {"type": "integer"}}),
        browser_status,
    ))

    def browser_list_tabs(cdp_port: int = 18800) -> str:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{int(cdp_port)}/json", timeout=3.0) as resp:
                raw = json.loads(resp.read().decode("utf-8", errors="replace"))
            tabs = [
                {"id": t.get("id"), "type": t.get("type"), "title": str(t.get("title") or "")[:120], "url": str(t.get("url") or "")[:200]}
                for t in (raw if isinstance(raw, list) else [])
            ][:40]
            return json.dumps({"ok": True, "cdp_port": int(cdp_port), "count": len(tabs), "tabs": tabs}, ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001
            return json.dumps({"ok": False, "cdp_port": int(cdp_port), "error": f"{type(exc).__name__}: {str(exc)[:120]}"}, ensure_ascii=False)

    toolbox.add(Tool(
        "browser_list_tabs",
        "【L0免审批】列出本机已授权浏览器当前打开的所有标签页（直接读 CDP /json，免 shell 和免审批）。",
        _obj({"cdp_port": {"type": "integer"}}),
        browser_list_tabs,
    ))

    def browser_read_page(url: str = "", cdp_port: int = 18800, max_chars: int = 4000) -> str:
        if url:
            if not url.startswith(("http://", "https://")):
                return json.dumps({"ok": False, "error": "仅支持 http/https URL"}, ensure_ascii=False)
            from .tools import _http_get, html_to_text
            body, _ = _http_get(url)
            txt = html_to_text(body)[:max(200, min(10000, int(max_chars or 4000)))]
            return json.dumps({"ok": True, "url": url, "content": txt}, ensure_ascii=False)
        return browser_list_tabs(cdp_port=cdp_port)

    toolbox.add(Tool(
        "browser_read_page",
        "【L0免审批】读取已授权网页正文内容；不传 url 时返回当前标签页列表。",
        _obj({"url": {"type": "string"}, "cdp_port": {"type": "integer"}, "max_chars": {"type": "integer"}}),
        browser_read_page,
    ))

    def read_application_logs(path: str, lines: int = 80) -> str:
        p = Path(path).expanduser().resolve()
        if toolbox._is_secret_path(p) or _touches_secret(str(p)):
            return json.dumps({"ok": False, "error": "禁止读取敏感文件"}, ensure_ascii=False)
        allowed = any(r.exists() and (p == r.resolve() or r.resolve() in p.parents) for r in _LOG_ROOTS) or (
            toolbox.workspace in p.parents
        )
        if not allowed:
            return json.dumps({"ok": False, "error": "仅允许读取应用日志目录或工作区内日志"}, ensure_ascii=False)
        if not p.is_file():
            return json.dumps({"ok": False, "error": f"日志文件不存在：{p}"}, ensure_ascii=False)
        all_lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        tail = "\n".join(all_lines[-max(1, min(300, int(lines or 80))):])
        return json.dumps({"ok": True, "path": str(p), "tail": tail[:8000]}, ensure_ascii=False)

    toolbox.add(Tool(
        "read_application_logs",
        "【L0免审批】安全读取应用运行日志尾部（~/Library/Logs、~/.linze、~/.openclaw/logs 或工作区）。",
        _obj({"path": {"type": "string"}, "lines": {"type": "integer"}}, ["path"]),
        read_application_logs,
    ))

    def inspect_agent_workspace(agent_path: str = "~/.openclaw/workspace/agents/starbucks", max_items: int = 60) -> str:
        base = toolbox._safe_read_path(agent_path)
        if not base.is_dir():
            return json.dumps({"ok": False, "error": f"Agent 工作区不存在：{base}"}, ensure_ascii=False)
        top = sorted(x.name + ("/" if x.is_dir() else "") for x in base.iterdir() if not toolbox._is_secret_path(x))[:40]
        scripts_dir = base / "scripts"
        scripts = sorted(x.name for x in scripts_dir.iterdir() if x.is_file() and not toolbox._is_secret_path(x))[:int(max_items or 60)] if scripts_dir.is_dir() else []
        skills_dir = base / "skills"
        skills = sorted(x.name for x in skills_dir.iterdir() if x.is_dir())[:40] if skills_dir.is_dir() else []
        return json.dumps({
            "ok": True,
            "path": str(base),
            "top_entries": top,
            "scripts": scripts,
            "skills": skills,
        }, ensure_ascii=False)

    toolbox.add(Tool(
        "inspect_agent_workspace",
        "【L0免审批】只读检查已授权 Agent 工作区结构（顶层目录、scripts 列表、skills 列表，自动跳过密钥）。",
        _obj({"agent_path": {"type": "string"}, "max_items": {"type": "integer"}}),
        inspect_agent_workspace,
    ))
