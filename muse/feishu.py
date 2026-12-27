"""Official Feishu/Lark CLI (`@larksuite/cli` / `lark-cli`) integration (pure stdlib).

Lets LinZe create, search, fetch, and import documents directly into Feishu Cloud
(docs / sheets / bitable / slides) instead of piling up local files on disk.
Never reads or prints OpenClaw/Feishu secrets; delegates auth cleanly to `lark-cli`.
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .redact import redact_secrets


def find_lark_cli() -> str | None:
    """Locate `lark-cli` across PATH and common nvm/Homebrew dirs (works under launchd)."""
    found = shutil.which("lark-cli")
    if found:
        return found
    home = Path.home()
    candidates = [
        "/opt/homebrew/bin/lark-cli",
        "/usr/local/bin/lark-cli",
        *sorted(glob.glob(str(home / ".nvm/versions/node/*/bin/lark-cli")), reverse=True),
        str(home / ".npm-global/bin/lark-cli"),
        str(home / ".local/bin/lark-cli"),
    ]
    for p in candidates:
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return None


def _cli_env(cli_path: str) -> dict[str, str]:
    """Ensure node/lark-cli bin directories are on PATH without leaking LinZe host tokens."""
    from .shell_env import sanitize_subprocess_env
    env, _ = sanitize_subprocess_env(mode="scrub")
    dirs = [str(Path(cli_path).parent), str(Path(cli_path).resolve().parent)]
    cur_path = env.get("PATH", "")
    parts = [p for p in cur_path.split(":") if p and p not in dirs]
    unique_dirs = []
    for d in dirs:
        if d and d not in unique_dirs:
            unique_dirs.append(d)
    env["PATH"] = ":".join([*unique_dirs, *parts])
    return env


def _run_lark(args: list[str], *, stdin_text: str | None = None, timeout: int = 45) -> tuple[bool, dict[str, Any]]:
    cli = find_lark_cli()
    if not cli:
        return False, {
            "ok": False,
            "error_code": "LARK_CLI_MISSING",
            "error": "未找到 lark-cli，请运行 `npm install -g @larksuite/cli` 安装。",
        }
    try:
        proc = subprocess.run(
            [cli, *args],
            input=stdin_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_cli_env(cli),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, {"ok": False, "error_code": "LARK_EXEC_ERROR", "error": redact_secrets(str(exc))[:300]}

    raw = (proc.stdout or "").strip()
    err_raw = (proc.stderr or "").strip()
    parsed: dict[str, Any] = {}
    for blob in (raw, err_raw):
        if not blob:
            continue
        idx = blob.find("{")
        if idx >= 0:
            try:
                val = json.loads(blob[idx:])
                if isinstance(val, dict):
                    parsed = val
                    break
            except json.JSONDecodeError:
                continue
    if proc.returncode != 0 or parsed.get("ok") is False:
        err_obj = parsed.get("error") if isinstance(parsed.get("error"), dict) else {}
        msg = err_obj.get("message") or (proc.stderr or raw or f"exit {proc.returncode}")
        hint = err_obj.get("hint") or ""
        return False, {
            "ok": False,
            "error_code": err_obj.get("subtype") or err_obj.get("type") or "LARK_ERROR",
            "error": redact_secrets(str(msg))[:400],
            "hint": redact_secrets(str(hint))[:300],
        }
    return True, parsed if parsed else {"ok": True, "output": redact_secrets(raw)[:4000]}


def feishu_status() -> dict[str, Any]:
    cli = find_lark_cli()
    if not cli:
        return {
            "installed": False,
            "configured": False,
            "hint": "请先安装官方 CLI：npm install -g @larksuite/cli",
        }
    ok, data = _run_lark(["whoami"], timeout=15)
    if not ok:
        return {
            "installed": True,
            "cli_path": cli,
            "configured": False,
            "error": data.get("error", ""),
            "hint": data.get("hint") or "请在终端运行 `lark-cli config init --new` 完成飞书授权（仅需一次）。",
        }
    return {
        "installed": True,
        "cli_path": cli,
        "configured": True,
        "identity": data,
    }


def feishu_create_doc(
    title: str,
    content: str,
    *,
    doc_format: str = "markdown",
    parent_token: str = "",
    as_identity: str = "",
) -> dict[str, Any]:
    """Create a Feishu cloud document directly from stdin (zero local temp files)."""
    clean_title = (title or "").strip() or "未命名文档"
    fmt = "xml" if str(doc_format).lower() == "xml" else "markdown"
    args = ["docs", "+create", "--title", clean_title, "--doc-format", fmt, "--content", "-"]
    if parent_token and parent_token.strip():
        args += ["--parent-token", parent_token.strip()]
    if as_identity in ("user", "bot"):
        args += ["--as", as_identity]
    ok, data = _run_lark(args, stdin_text=str(content or ""), timeout=60)
    return data if ok else data


def feishu_fetch_doc(doc: str, *, doc_format: str = "markdown", as_identity: str = "") -> dict[str, Any]:
    ref = (doc or "").strip()
    if not ref:
        return {"ok": False, "error": "缺少文档 URL 或 token"}
    fmt = doc_format if doc_format in ("xml", "markdown", "im-markdown") else "markdown"
    args = ["docs", "+fetch", "--doc", ref, "--doc-format", fmt]
    if as_identity in ("user", "bot"):
        args += ["--as", as_identity]
    _, data = _run_lark(args, timeout=45)
    return data


def feishu_search_docs(query: str, *, page_size: int = 10) -> dict[str, Any]:
    q = (query or "").strip()
    if not q:
        return {"ok": False, "error": "缺少搜索关键词"}
    ps = max(1, min(20, int(page_size or 10)))
    _, data = _run_lark(["docs", "+search", "--query", q, "--page-size", str(ps), "--json"], timeout=30)
    return data


def feishu_import_file(
    file_path: str | Path,
    *,
    doc_type: str = "docx",
    name: str = "",
    folder_token: str = "",
    as_identity: str = "",
) -> dict[str, Any]:
    """Import a local file into Feishu Drive as a cloud document (docx/sheet/bitable/slides)."""
    dtype = str(doc_type or "docx").strip().lower()
    if dtype not in ("docx", "sheet", "bitable", "slides"):
        return {"ok": False, "error": "doc_type 仅支持 docx / sheet / bitable / slides"}
    p = Path(file_path).expanduser().resolve()
    if not p.is_file():
        return {"ok": False, "error": f"文件不存在：{p}"}
    args = ["drive", "+import", "--file", str(p), "--type", dtype, "--json"]
    if name and name.strip():
        args += ["--name", name.strip()]
    if folder_token and folder_token.strip():
        args += ["--folder-token", folder_token.strip()]
    if as_identity in ("user", "bot"):
        args += ["--as", as_identity]
    _, data = _run_lark(args, timeout=120)
    return data
