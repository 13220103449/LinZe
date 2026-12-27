"""Cloudflare Pages deployment helper for LinZe (zero-VPS static site hosting, pure stdlib).

Complements local `create_site` by deploying `MuseWorkspace/sites/<slug>/` to
Cloudflare Pages (`wrangler pages deploy`) instead of needing an SSH VPS / rsync.
Works under launchd by resolving nvm symlink bin dirs for both `wrangler` and `node`.
"""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .redact import redact_secrets


def find_wrangler() -> str | None:
    found = shutil.which("wrangler")
    if found:
        return found
    home = Path.home()
    candidates = [
        "/opt/homebrew/bin/wrangler",
        "/usr/local/bin/wrangler",
        *sorted(glob.glob(str(home / ".nvm/versions/node/*/bin/wrangler")), reverse=True),
        str(home / ".npm-global/bin/wrangler"),
        str(home / ".local/bin/wrangler"),
    ]
    for p in candidates:
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return None


def _wrangler_env(cli_path: str) -> dict[str, str]:
    from .shell_env import sanitize_subprocess_env
    env, _ = sanitize_subprocess_env(mode="scrub")
    dirs = [str(Path(cli_path).parent), str(Path(cli_path).resolve().parent)]
    unique_dirs: list[str] = []
    for d in dirs:
        if d and d not in unique_dirs:
            unique_dirs.append(d)
    parts = [p for p in env.get("PATH", "").split(":") if p and p not in unique_dirs]
    env["PATH"] = ":".join([*unique_dirs, *parts])
    # Preserve explicit CF auth env vars if the user set them for headless deploy
    for k in ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env


def _clean_project_name(raw: str) -> str:
    s = re.sub(r"[^a-z0-9-]+", "-", (raw or "").strip().lower()).strip("-")
    return (s or "linze-site")[:58]


def cf_pages_status() -> dict[str, Any]:
    cli = find_wrangler()
    if not cli:
        return {
            "installed": False,
            "authenticated": False,
            "hint": "请先安装 Cloudflare Wrangler：npm install -g wrangler",
        }
    try:
        proc = subprocess.run(
            [cli, "whoami"],
            capture_output=True,
            text=True,
            timeout=20,
            env=_wrangler_env(cli),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"installed": True, "cli_path": cli, "authenticated": False, "error": redact_secrets(str(exc))[:240]}
    combined = redact_secrets(((proc.stdout or "") + "\n" + (proc.stderr or "")).strip())
    low = combined.lower()
    authed = proc.returncode == 0 and "not authenticated" not in low and "please run `wrangler login`" not in low
    return {
        "installed": True,
        "cli_path": cli,
        "authenticated": authed,
        "detail": combined[:500],
        "hint": "" if authed else "请在终端运行 `wrangler login`（浏览器一键授权）后再部署到 Cloudflare Pages。",
    }


def cf_pages_deploy(site_dir: str | Path, project_name: str, *, branch: str = "main") -> dict[str, Any]:
    """Deploy a static site directory to Cloudflare Pages via `wrangler pages deploy`."""
    cli = find_wrangler()
    if not cli:
        return {"ok": False, "error": "未找到 wrangler，请运行 `npm install -g wrangler` 安装。"}
    p = Path(site_dir).expanduser().resolve()
    if not p.is_dir():
        return {"ok": False, "error": f"站点目录不存在：{p}"}
    proj = _clean_project_name(project_name)
    args = [cli, "pages", "deploy", str(p), "--project-name", proj, "--branch", str(branch or "main")]
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=180,
            env=_wrangler_env(cli),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": redact_secrets(str(exc))[:300]}
    out = redact_secrets(((proc.stdout or "") + "\n" + (proc.stderr or "")).strip())
    if proc.returncode != 0:
        return {"ok": False, "project": proj, "error": out[:600]}
    m = re.search(r"https://[a-zA-Z0-9.-]+\.pages\.dev[^\s]*", out)
    return {
        "ok": True,
        "project": proj,
        "url": m.group(0) if m else "",
        "output": out[-800:],
    }
