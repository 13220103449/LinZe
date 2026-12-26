"""Shell subprocess environment sanitizer & recoverable trash shim.

Ported from MiniMax-AI/minimax-code `packages/agent-core/src/bash-subprocess-env.ts`
(MIT License, pure Python stdlib).

Layer A — Runtime boundary strip (always on, no allowlist exemption):
  Removes parent identity, auth tokens, data/config dir overrides, and runtime
  control switches so subprocesses cannot impersonate or hijack the LinZe host.

Layer B — Credential scrub (gated by mode: 'off' | 'scrub' | 'strict'):
  - 'off':    keep user env vars (interactive compatibility).
  - 'scrub':  default; drop known parent-only LLM/cloud/integration credentials
              (plus INPUT_<NAME> aliases).
  - 'strict': drop any env var whose name matches SENSITIVE_ENV_NAME_RE except
              protected OS variables and an explicit allowlist.

Recoverable delete shim:
  Prepends `<data_dir>/shims` containing an executable `rm` shim that moves
  deleted files into `<workspace>/.linze_trash/<ts>-<pid>/` instead of unlinking
  permanently. If the shim is missing/corrupted, preflight repairs it or fails
  closed rather than falling back to `/bin/rm`.
"""
from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from typing import Iterable

# Layer A: always stripped regardless of mode or allowlist.
RUNTIME_BOUNDARY_KEYS: tuple[str, ...] = (
    "MUSE_API_KEY",
    "MUSE_BASE_URL",
    "MUSE_PROVIDER",
    "MUSE_MODEL",
    "MUSE_TOKEN",
    "MUSE_CONFIG",
    "MUSE_DATA_DIR",
    "MUSE_WORKSPACE",
    "MUSE_PORT",
    "LINZE_TOKEN",
    "LINZE_API_KEY",
    "LINZE_DATA_DIR",
    "LINZE_SESSION_ID",
    "LINZE_SHELL_ENV_MODE",
    "OPENCLAW_TOKEN",
    "OPENCLAW_API_KEY",
    "CLAUDECODE",
    "CLAUDE_CODE_SSE_PORT",
    "OTEL_EXPORTER_OTLP_HEADERS",
    "OTEL_EXPORTER_OTLP_LOGS_HEADERS",
    "OTEL_EXPORTER_OTLP_METRICS_HEADERS",
    "OTEL_EXPORTER_OTLP_TRACES_HEADERS",
)

# Layer B `scrub`: precise blocklist of parent-only credentials.
SHELL_SUBPROCESS_SCRUB: tuple[str, ...] = (
    "MCODE_PROVIDER_API_KEY",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "ANTHROPIC_FOUNDRY_API_KEY",
    "ANTHROPIC_CUSTOM_HEADERS",
    "OPENAI_API_KEY",
    "MINIMAX_API_KEY",
    "ARK_API_KEY",
    "DEEPSEEK_API_KEY",
    "TAVILY_API_KEY",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_BEARER_TOKEN_BEDROCK",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "AZURE_CLIENT_SECRET",
    "AZURE_CLIENT_CERTIFICATE_PATH",
    "ACTIONS_ID_TOKEN_REQUEST_TOKEN",
    "ACTIONS_ID_TOKEN_REQUEST_URL",
    "ACTIONS_RUNTIME_TOKEN",
    "ACTIONS_RUNTIME_URL",
    "FIGMA_API_TOKEN",
    "FIGMA_TOKEN",
    "E2E_AUTH_TOKEN",
)

SENSITIVE_ENV_KEYWORD_CORE = (
    r"API_?KEY|KEY|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIALS?|PRIVATE_?KEY"
)
SENSITIVE_ENV_NAME_RE = re.compile(
    rf"(?:^|_)(?:{SENSITIVE_ENV_KEYWORD_CORE})S?(?:_|$)",
    re.IGNORECASE,
)

PROTECTED_ENV_NAMES: frozenset[str] = frozenset({
    "PATH", "HOME", "SHELL", "LANG", "LOGNAME", "USER", "TERM", "TMPDIR",
    "SYSTEMROOT", "COMSPEC", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
})

VALID_MODES: frozenset[str] = frozenset({"off", "scrub", "strict"})

_RM_SHIM_SCRIPT = """#!/usr/bin/env python3
\"\"\"LinZe recoverable-delete shim: moves targets to .linze_trash instead of unlinking.\"\"\"
import os
import shutil
import sys
import time
from pathlib import Path

args = sys.argv[1:]
force = False
targets = []
end_opts = False
for a in args:
    if not end_opts and a == "--":
        end_opts = True
        continue
    if not end_opts and a.startswith("-") and a != "-":
        if "f" in a:
            force = True
        continue
    targets.append(a)

if not targets:
    sys.exit(0 if force else 1)

trash_base = os.environ.get("LINZE_TRASH_DIR") or os.path.join(os.getcwd(), ".linze_trash")
bucket = Path(trash_base) / f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"
home = Path.home().resolve()
exit_code = 0

for t in targets:
    p = Path(t)
    if not p.exists() and not p.is_symlink():
        if force:
            continue
        sys.stderr.write(f"rm: {t}: No such file or directory\\n")
        exit_code = 1
        continue
    try:
        resolved = p.resolve()
    except OSError:
        resolved = p.absolute()
    if resolved in (Path("/"), home):
        sys.stderr.write(f"rm: refusing to remove protected path: {t}\\n")
        sys.exit(2)
    bucket.mkdir(parents=True, exist_ok=True)
    dest = bucket / p.name
    n = 1
    while dest.exists() or dest.is_symlink():
        dest = bucket / f"{p.name}.{n}"
        n += 1
    try:
        shutil.move(str(p), str(dest))
        sys.stdout.write(f"[已移入回收站] {t} -> {dest}\\n")
    except OSError as exc:
        if not force:
            sys.stderr.write(f"rm: {t}: {exc}\\n")
            exit_code = 1

sys.exit(exit_code)
"""


def resolve_shell_env_mode(cfg: dict | None = None, env_source: dict | None = None) -> str:
    env = env_source if env_source is not None else os.environ
    shell_cfg = (cfg or {}).get("shell") or {}
    explicit = str(shell_cfg.get("env_mode") or "").strip().lower()
    if explicit in VALID_MODES:
        return explicit
    from_env = str(env.get("LINZE_SHELL_ENV_MODE") or "").strip().lower()
    if from_env in VALID_MODES:
        return from_env
    return "scrub"


def _is_protected(name: str) -> bool:
    upper = name.upper()
    return upper in PROTECTED_ENV_NAMES or upper.startswith("LC_")


def _prepend_path(env: dict[str, str], prepend_dirs: Iterable[str]) -> None:
    sep = ";" if os.name == "nt" else ":"
    valid = []
    for d in prepend_dirs:
        if d and os.path.isabs(d) and d not in valid:
            valid.append(d)
    if not valid:
        return
    path_key = "Path" if ("PATH" not in env and "Path" in env) else "PATH"
    existing = env.get(path_key, "")
    rest = [entry for entry in existing.split(sep) if entry and entry not in valid]
    env[path_key] = sep.join([*valid, *rest])


def ensure_trash_shim(data_dir: str | Path) -> Path:
    """Ensure executable recoverable `rm` shim exists under `<data_dir>/shims/rm`.

    Raises RuntimeError if creation/verification fails (fail-closed).
    """
    shim_dir = Path(data_dir).resolve() / "shims"
    rm_path = shim_dir / "rm"
    try:
        shim_dir.mkdir(parents=True, exist_ok=True)
        needs_write = True
        if rm_path.is_file():
            try:
                needs_write = rm_path.read_text(encoding="utf-8") != _RM_SHIM_SCRIPT
            except OSError:
                needs_write = True
        if needs_write:
            rm_path.write_text(_RM_SHIM_SCRIPT, encoding="utf-8")
        mode = rm_path.stat().st_mode
        if not (mode & stat.S_IXUSR):
            os.chmod(rm_path, 0o755)
        if not rm_path.is_file() or not os.access(rm_path, os.X_OK):
            raise RuntimeError("rm shim is missing or not executable")
    except OSError as exc:
        raise RuntimeError(f"无法初始化安全回收站 shim（fail-closed）：{exc}") from exc
    return shim_dir


def sanitize_subprocess_env(
    env: dict[str, str] | None = None,
    *,
    mode: str = "scrub",
    allowlist: Iterable[str] = (),
    prepend_path: Iterable[str] = (),
    extra_env: dict[str, str] | None = None,
) -> tuple[dict[str, str], list[str]]:
    """Return `(sanitized_env, removed_var_names)` without mutating input env."""
    eff_mode = mode if mode in VALID_MODES else "scrub"
    out = dict(os.environ if env is None else env)
    removed: list[str] = []

    # Layer A: runtime boundary strip (always on, allowlist deliberately ignored).
    for key in RUNTIME_BOUNDARY_KEYS:
        if key in out:
            del out[key]
            removed.append(key)
    for key in list(out.keys()):
        if key.startswith("LINZE_") and key != "LINZE_TRASH_DIR":
            del out[key]
            removed.append(key)

    # Layer B: provider/integration credentials.
    if eff_mode == "scrub":
        for key in SHELL_SUBPROCESS_SCRUB:
            for candidate in (key, f"INPUT_{key}"):
                if candidate in out:
                    del out[candidate]
                    removed.append(candidate)
    elif eff_mode == "strict":
        allow = {a.upper() for a in allowlist}
        for key in list(out.keys()):
            if _is_protected(key) or key.upper() in allow:
                continue
            if SENSITIVE_ENV_NAME_RE.search(key):
                del out[key]
                removed.append(key)

    if extra_env:
        out.update(extra_env)
    if prepend_path:
        _prepend_path(out, prepend_path)
    removed = sorted(set(removed))
    return out, removed


def prepare_shell_env(cfg: dict, workspace: Path) -> tuple[dict[str, str], list[str]]:
    """Build sanitized env for `run_shell`, including POSIX recoverable `rm` shim."""
    mode = resolve_shell_env_mode(cfg)
    shell_cfg = cfg.get("shell") or {}
    allowlist = shell_cfg.get("env_allowlist") or ()
    use_shim = bool(shell_cfg.get("trash_shim", True)) and os.name != "nt"
    prepend: list[str] = []
    extra: dict[str, str] = {}
    if use_shim and cfg.get("data_dir"):
        shim_dir = ensure_trash_shim(cfg["data_dir"])
        prepend.append(str(shim_dir))
        extra["LINZE_TRASH_DIR"] = str(Path(workspace).resolve() / ".linze_trash")
    return sanitize_subprocess_env(
        os.environ,
        mode=mode,
        allowlist=allowlist,
        prepend_path=prepend,
        extra_env=extra,
    )
