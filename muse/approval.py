"""Autonomous L0-L3 behavioral risk evaluation & approval engine (LinZe v3.19.0).

Modes (stored in Store setting "approval_policy"):
- autonomous: (DEFAULT) L0 read-only & L1 low-risk reversible auto-run silently with audit logs;
              L2 runs automatically when authorized by the active task grant; L3 ALWAYS asks.
- smart:      Conservative read-only/workspace-doc auto-approval; L2/L3 ask.
- full_auto:  Auto-approves L0/L1/L2 non-destructive actions; L3 hard red lines ALWAYS ask.
- strict:     Every sensitive tool call requires manual confirmation.
"""
from __future__ import annotations

import hashlib
import re
import shlex
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from .task_auth import get_active_grant, grant_allows, match_scoped_rule

VALID_MODES = ("autonomous", "strict", "smart", "full_auto")
DEFAULT_MODE = "autonomous"
MAX_ALWAYS_ALLOW = 200
MODE_LABELS = {
    "autonomous": "自主执行模式（L0/L1 自动执行，任务已授权的 L2 自动执行，L3 重大风险确认）",
    "smart": "智能自主（仅 L0 只读和工作区文档自动放行）",
    "full_auto": "全权托管（除 L3 硬红线外自动放行）",
    "strict": "严格模式（全部敏感操作均需确认）",
}

_READONLY_CMDS = {
    "ls", "pwd", "whoami", "id", "date", "uname", "hostname", "sw_vers",
    "cat", "head", "tail", "wc", "grep", "egrep", "fgrep", "rg",
    "sort", "uniq", "cut", "tr", "stat", "file", "du", "df", "ps",
    "which", "whereis", "echo", "printf", "basename", "dirname", "realpath",
    "readlink", "md5", "shasum", "tree", "cal", "uptime", "free", "lsof",
}
_READONLY_SUBCMDS = {
    "git": {"status", "log", "diff", "show", "branch", "tag", "remote", "rev-parse"},
    "python": {"--version", "-V"},
    "python3": {"--version", "-V"},
    "node": {"-v", "--version"},
    "npm": {"-v", "--version", "list", "ls"},
    "pip": {"--version", "list", "show"},
    "pip3": {"--version", "list", "show"},
    "brew": {"--version", "list", "info"},
}
_SMART_DOC_EXTS = {".md", ".txt", ".csv", ".tsv", ".log", ".note", ".json", ".yaml", ".yml"}
_SAFE_OVERWRITE_EXTS = _SMART_DOC_EXTS | {
    ".html", ".css", ".py", ".js", ".ts", ".sh", ".java", ".xml", ".toml",
}
_TEMP_DELETE_PREFIXES = ("/tmp/linze_", "/var/tmp/linze_", "/tmp/pytest-", ".linze_trash/", ".auto_backups/")

_SECRET_TOKENS = (
    ".ssh", ".gnupg", ".aws", ".kube", ".secret", ".secrets",
    ".config/linze", ".config/gh", ".docker/config.json", ".codex/auth.json",
    ".claude/.credentials", ".npmrc", ".pypirc", ".git-credentials", ".gitconfig",
    ".zsh_history", ".bash_history", ".python_history", ".pgpass", ".my.cnf",
    ".zshrc", ".bashrc", ".profile", ".bash_profile", ".zprofile",
    "vault.key", "github_token", "keystore_pass", "credentials.json",
    "auth_profiles.json", "auth.json", "hosts.yml", "secrets.yaml", "secrets.yml",
    ".keystore", ".pem", ".jks", ".p12", ".pfx", ".netrc", ".email_creds",
    "passwords.md", "openclaw.json", "keychain", "cookies",
)
_SHELL_DOTFILES = {".zshrc", ".bashrc", ".profile", ".bash_profile", ".zprofile", ".zshenv", ".bash_login"}
_APPROVAL_SELF_PATHS = ("muse/approval.py", "muse/task_auth.py", "approval_policy")
_SHELL_HARD_BYPASS_CHARS = ("$", "`", "\n", "\r", ">", "<")
_GLOB_CHARS = ("*", "?", "[", "]")
_FIND_PATTERN_FLAGS = frozenset({"-name", "-iname", "-path", "-ipath"})

_HARD_RED_PATTERNS = [
    re.compile(r"(?:^|[\s;|&/])sudo(?:\s|$)"),
    re.compile(r"(?:^|[\s;|&/])rm\s+[^\n]*-[a-zA-Z]*r"),
    re.compile(r"(?:^|[\s;|&/])rm\s+[^\n]*/"),
    re.compile(r"(?:^|[\s;|&/])(?:mkfs|fdisk|diskutil\s+erase|dd|shutdown|reboot|halt)(?:\s|$)"),
    re.compile(r"(?:^|[\s;|&/])chmod\s+(?:-R\s+)?777(?:\s|$)"),
    re.compile(r"(?:^|[\s;|&/])chown\s+-R(?:\s|$)"),
    re.compile(r"(?:^|[\s;|&/])git\s+push\s+[^\n]*(?:--force|-f\b)"),
    re.compile(r"(?:^|[\s;|&/])git\s+reset\s+--hard"),
    re.compile(r"(?:^|[\s;|&/])launchctl\s+(?:unload|remove|bootout|disable)"),
    re.compile(r"(?:^|[\s;|&/])crontab\s+-r"),
    re.compile(r"curl[^\n]*\|\s*(?:sh|bash|zsh)"),
    re.compile(r"wget[^\n]*\|\s*(?:sh|bash|zsh)"),
    re.compile(r"(?:^|[\s;|&/])find\s+[^\n]*(?:-delete|-exec|-execdir|-ok|-okdir|-fprint)"),
    re.compile(r"\$ifs", re.I),
]

_MEDIUM_RISK_TOKENS = re.compile(
    r"(?:^|[\s;|&/])(?:rm|mv|chmod|chown|kill|pkill|killall|brew|pip|pip3|npm|yarn|pnpm|curl|wget|osascript|open|sed\s+-i|launchctl|git\s+push|git\s+reset|git\s+clean|dd|tee|xargs|eval|exec|env|python3?|perl|ruby|node)(?:\s|$)"
)

_FAILURE_OUTPUT_PATTERNS = [
    (re.compile(r"\b(?:has no command|unknown command|no such command)\b", re.I), "命令不存在或当前版本已变更"),
    (re.compile(r"\bcommand not found\b", re.I), "程序未安装或不在 PATH"),
    (re.compile(r"\bpermission denied\b", re.I), "权限不足"),
    (re.compile(r"\b(?:authentication failed|unauthorized|invalid credentials|401 unauthorized)\b", re.I), "鉴权/登录失效"),
    (re.compile(r"traceback \(most recent call last\)", re.I), "脚本执行抛出异常"),
]


def _touches_secret(text: str) -> bool:
    low = (text or "").lower()
    if any(tok in low for tok in _SECRET_TOKENS):
        return True
    if re.search(r"(?:^|[/\s'\"])config\.json(?:$|[/\s'\"])", low):
        return True
    if re.search(r"(?:^|[/\s'\"])\.env(?:\.[\w-]+)?(?:$|[/\s'\"])", low):
        return True
    if re.search(r"\.key(?:$|[/\s'\"])", low):
        return True
    return False


def _is_temp_cleanup_path(raw_path: str) -> bool:
    s = (raw_path or "").strip()
    return any(s.startswith(pref) for pref in _TEMP_DELETE_PREFIXES) or s.endswith(".tmp")


def _strip_benign_stderr_redirects(cmd: str) -> str:
    """Strip unquoted standalone `2>&1` and `2>/dev/null` stderr silencers before strict checks."""
    out: list[str] = []
    quote: str | None = None
    i = 0
    n = len(cmd)
    while i < n:
        ch = cmd[i]
        if quote is not None:
            out.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < n:
                out.append(cmd[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if i == 0 or cmd[i - 1].isspace():
            for tok in ("2>/dev/null", "2>&1"):
                end = i + len(tok)
                if cmd.startswith(tok, i) and (end == n or cmd[end].isspace() or cmd[end] in ("|", "&", ";")):
                    i = end
                    break
            else:
                out.append(ch)
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _split_and_chains(cmd: str) -> tuple[list[str] | None, str]:
    """Split on `&&` or `;` outside quotes; every stage is individually evaluated."""
    parts: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    i = 0
    n = len(cmd)
    while i < n:
        ch = cmd[i]
        if quote is not None:
            buf.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < n:
                buf.append(cmd[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == "\\":
            if i + 1 < n:
                buf.append(ch)
                buf.append(cmd[i + 1])
                i += 2
                continue
            return None, "尾随转义符"
        if ch == ";":
            seg = "".join(buf).strip()
            if seg:
                parts.append(seg)
            buf = []
            i += 1
            continue
        if ch == "&":
            if i + 1 < n and cmd[i + 1] == "&":
                seg = "".join(buf).strip()
                if not seg:
                    return None, "空 && 子命令"
                parts.append(seg)
                buf = []
                i += 2
                continue
            return None, "含单个 & 后台执行符"
        if ch == "|" and i + 1 < n and cmd[i + 1] == "|":
            return None, "含 || 条件执行符"
        buf.append(ch)
        i += 1
    if quote is not None:
        return None, "引号未闭合"
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    if not parts:
        return None, "空子命令"
    return parts, ""


def _split_pipes(seg: str) -> list[str] | None:
    parts: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    i = 0
    n = len(seg)
    while i < n:
        ch = seg[i]
        if quote is not None:
            buf.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < n:
                buf.append(cmd_next := seg[i + 1])
                _ = cmd_next
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == "\\":
            if i + 1 < n:
                buf.append(ch)
                buf.append(seg[i + 1])
                i += 2
                continue
            return None
        if ch == "|":
            p = "".join(buf).strip()
            if not p:
                return None
            parts.append(p)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    if quote is not None:
        return None
    tail = "".join(buf).strip()
    if not tail:
        return None
    parts.append(tail)
    return parts


def _has_unquoted_glob(stage: str) -> bool:
    quote: str | None = None
    i = 0
    n = len(stage)
    while i < n:
        ch = stage[i]
        if quote is not None:
            if ch == "\\" and quote == '"' and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if ch == "\\":
            i += 2
            continue
        if ch in _GLOB_CHARS:
            return True
        i += 1
    return False


def _is_home_root_arg(arg: str, base_cwd: Path | None = None) -> bool:
    s = (arg or "").strip()
    if s in ("~", "~/", "/"):
        return True
    try:
        home = Path.home().resolve()
        raw = Path(s).expanduser()
        p = raw.resolve() if raw.is_absolute() else ((base_cwd or Path.cwd()) / raw).resolve()
        return p == home or p == Path("/")
    except Exception:
        return True


def is_readonly_shell(cmd: str) -> tuple[bool, str]:
    """Return (True, reason) only if every stage is strictly read-only & non-secret."""
    s = _strip_benign_stderr_redirects((cmd or "").strip()).strip()
    if not s:
        return False, "空命令"
    if any(ch in s for ch in _SHELL_HARD_BYPASS_CHARS):
        return False, "含复合控制符、变量展开或文件重定向"
    if _touches_secret(s):
        return False, "涉及敏感凭据路径"
    if any(p.search(s) for p in _HARD_RED_PATTERNS):
        return False, "命中高危红线"

    chain, err = _split_and_chains(s)
    if chain is None:
        return False, err

    tracked_cwd: Path | None = None
    for chain_seg in chain:
        stages = _split_pipes(chain_seg)
        if not stages:
            return False, "无效管道"
        for st in stages:
            if _has_unquoted_glob(st):
                return False, "含未加引号的通配符，无法保证不触及敏感路径"
            try:
                toks = shlex.split(st)
            except ValueError:
                return False, "无法安全解析参数"
            if not toks:
                return False, "空子命令"
            prog = Path(toks[0]).name
            args = toks[1:]
            if prog == "cd":
                if len(stages) != 1 or len(args) > 1:
                    return False, "cd 用法不支持自动放行"
                target = args[0] if args else "~"
                if _touches_secret(target):
                    return False, "目标目录涉及敏感凭据路径"
                if any(ch in target for ch in _GLOB_CHARS):
                    return False, "cd 目标含通配符"
                try:
                    raw_t = Path(target).expanduser()
                    tracked_cwd = raw_t.resolve() if raw_t.is_absolute() else ((tracked_cwd or Path.cwd()) / raw_t).resolve()
                except Exception:
                    return False, "cd 目标目录无效"
                continue
            skip_glob_idxs: set[int] = set()
            if prog == "find":
                for idx, a in enumerate(args[:-1]):
                    if a in _FIND_PATTERN_FLAGS:
                        skip_glob_idxs.add(idx + 1)
            for idx, a in enumerate(args):
                if idx not in skip_glob_idxs and any(ch in a for ch in _GLOB_CHARS):
                    if prog not in ("grep", "egrep", "fgrep", "rg"):
                        return False, f"{prog} 含通配符参数"
            if prog in ("grep", "egrep", "fgrep", "rg", "find", "du", "tree", "ls"):
                is_rec = (
                    prog == "find"
                    or any(a in ("-r", "-R", "--recursive") or (a.startswith("-") and not a.startswith("--") and ("r" in a[1:] or "R" in a[1:])) for a in args)
                    or prog in ("rg", "tree")
                )
                pos_args = [a for idx, a in enumerate(args) if not a.startswith("-") and idx not in skip_glob_idxs]
                if prog == "find" and not pos_args:
                    pos_args = ["."]
                if is_rec and any(_is_home_root_arg(a, tracked_cwd) for a in pos_args):
                    return False, f"禁止对主目录或根目录递归执行 {prog}"
                if prog in ("grep", "egrep", "fgrep", "rg") and is_rec and len(pos_args) <= 1 and tracked_cwd is not None:
                    if _is_home_root_arg(".", tracked_cwd):
                        return False, f"禁止对主目录或根目录递归执行 {prog}"
            if prog in ("sort", "git", "uniq", "grep", "egrep", "fgrep", "rg"):
                for a in args:
                    if a in ("-o", "--output", "-T", "--temporary-directory", "--compress-program", "--files0-from", "--exec-path") \
                            or a.startswith(("--output=", "--compress-program=", "--files0-from=", "--temporary-directory=", "--exec-path=")):
                        return False, f"{prog} 含写入/输出/执行参数"
                    if prog == "git" and (a == "-c" or a.startswith("-c")):
                        return False, "git -c 可能执行任意命令"
                    if prog == "sort" and a.startswith("-o"):
                        return False, "sort 含 -o 输出参数"
            if prog == "sort":
                if any(a.startswith("-") and not a.startswith("--") and ("o" in a[1:] or "T" in a[1:]) for a in args):
                    return False, "sort 含 -o/-T 输出参数"
            if prog == "uniq":
                pos = [a for a in args if not a.startswith("-")]
                if len(pos) >= 2:
                    return False, "uniq 含输出文件参数"
            if prog == "find":
                bad_find = ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprintf", "-fls", "-fprint0")
                if any(t in bad_find for t in args):
                    return False, "find 含写/执行参数"
                continue
            if prog == "sed":
                if len(args) < 2 or args[0] != "-n":
                    return False, "sed 仅允许纯只读 `sed -n 'M,Np' 文件`"
                script = args[1]
                if not re.fullmatch(r"\d+(?:,\d+)?p", script):
                    return False, "sed 脚本仅允许纯行号打印（如 60,200p）"
                files = args[2:]
                if not files or any(a.startswith("-") for a in files):
                    return False, "sed 含不支持的选项参数"
                continue
            if prog == "mmx":
                if (len(args) == 1 and args[0] in ("--help", "-h", "--version")) or (
                    len(args) >= 2 and args[0] == "vision" and args[1] == "describe"
                ):
                    continue
                return False, "mmx 子命令不属于只读范围"
            if prog == "openclaw":
                if any(a in ("--help", "-h", "--version") for a in args) and not any(
                    a in ("gateway", "restart", "stop", "install", "uninstall", "rm", "delete") for a in args
                ):
                    continue
                if len(args) >= 2 and args[0] == "browser" and args[1] in ("tabs", "status", "snapshot", "list", "text"):
                    continue
                return False, "openclaw 子命令不属于只读范围"
            if prog == "curl":
                bad_flags = {"-d", "--data", "--data-raw", "--data-binary", "-F", "--form", "-T", "--upload-file",
                             "-o", "--output", "-O", "--remote-name", "-X", "--request", "-H", "--header", "-u", "--user", "-K", "--config"}
                urls = [a for a in args if a.startswith(("http://", "https://"))]
                if (
                    len(urls) == 1
                    and not any(a in bad_flags or a.startswith(("-d", "-X", "-o", "-T", "-F", "--data=", "--output=", "--request=")) for a in args)
                    and re.match(r"^http://(?:127\.0\.0\.1|localhost)(?::\d+)?(?:/[^\s]*)?$", urls[0])
                ):
                    continue
                return False, "curl 仅自动放行本机回环只读 GET"
            if prog in _READONLY_SUBCMDS:
                allowed_sub = _READONLY_SUBCMDS[prog]
                if len(toks) >= 2 and toks[1] in allowed_sub:
                    continue
                return False, f"{prog} 子命令不属于只读范围"
            if prog in _READONLY_CMDS:
                continue
            return False, f"命令 {prog} 不在只读白名单"
    return True, "只读查询命令"


_LOCAL_SCRIPT_DENY_RE = re.compile(
    r"(?:^|[\s;|&(/])(?:"
    r"rm|rmdir|unlink|truncate|mv|chmod|chown|sudo|su|launchctl|crontab|"
    r"kill|pkill|killall|eval|exec|curl|wget|ssh|scp|sftp|ftp|nc|netcat|telnet|"
    r"brew|apt|apt-get|yum|dnf|dd|mkfs|fdisk|osascript|base64"
    r")(?:\s|$)"
    r"|\bgit\s+(?:push|reset|clean|rebase|force)\b"
    r"|\bpip3?\s+install\b"
    r"|\bnpm\s+(?:install|publish|uninstall)\b"
    r"|\b(?:os\.system|os\.remove|os\.unlink|os\.rmdir|shutil\.rmtree|subprocess\.|urllib\.|requests\.|httpx\.|socket\.|smtplib\.|popen)\b"
    r"|\bsed\s+-[a-zA-Z]*i\b"
    r"|\bopenclaw\s+browser\s+(?:click|type|fill|evaluate|submit)\b"
    r"|\bopen\s*\([^)]*['\"][wax+]",
    re.I,
)
_REMOTE_RSYNC_RE = re.compile(r"\brsync\b[^\n]*(?:@|\s[a-zA-Z0-9._-]+:(?!/))")
_OUTPUT_REDIR_RE = re.compile(r"(?:>>?|(?<![0-9&])>)\s*(['\"]?)([^\s;|&'\"<>]+)\1")


def _is_safe_local_task_script(cmd: str, workspace: Path | None = None) -> bool:
    """True when a local multi-step/inspection/copy/archive script is safe & reversible (L1).

    Used ONLY by `autonomous` mode after `is_hard_red_line()` passes; `smart` and
    `full_auto` keep their stricter single-command read-only rules unchanged.
    """
    s = (cmd or "").strip()
    if not s or _touches_secret(s) or any(p in s for p in _APPROVAL_SELF_PATHS):
        return False
    if any(p.search(s) for p in _HARD_RED_PATTERNS) or "$IFS" in s:
        return False
    if _LOCAL_SCRIPT_DENY_RE.search(s) or _REMOTE_RSYNC_RE.search(s):
        return False
    if re.search(r"find\s+[^\n]*(?:-delete|-exec|-execdir|-ok|-okdir|-fprint)", s):
        return False
    # Allow only harmless stdout/stderr redirects into /dev/null, /tmp, /var/tmp, or workspace
    ws_str = str(workspace.resolve()) if workspace is not None else ""
    stripped = _strip_benign_stderr_redirects(s)
    # Remove quoted strings before checking shell redirections (prevents Python `x > 0` false hits)
    no_quotes = re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", "", stripped)
    for m in _OUTPUT_REDIR_RE.finditer(no_quotes):
        dst = (m.group(2) or "").strip()
        if dst in ("/dev/null", "&1", "&2"):
            continue
        if dst.startswith(("/tmp/", "/var/tmp/")):
            continue
        if ws_str and dst.startswith(ws_str):
            continue
        return False
    # Require explicit recognition of safe local task verbs (no arbitrary unknown binary!)
    safe_verbs = (
        "ls", "cd", "pwd", "echo", "printf", "cat", "head", "tail", "sed", "grep", "egrep",
        "rg", "find", "wc", "du", "df", "stat", "file", "which", "whereis", "sort", "uniq",
        "mkdir", "cp", "rsync", "zstd", "unzstd", "gzip", "gunzip", "tar", "unzip",
        "python3", "python", "sqlite3", "jq", "tr", "cut", "basename", "dirname",
        "openclaw", "hermes", "mmx", "git", "node", "set", "for", "if", "test", "[",
    )
    first_tok = (re.findall(r"^[a-zA-Z0-9_./\[\]-]+", s) or [""])[0]
    first_name = Path(first_tok).name if first_tok else ""
    if first_name not in safe_verbs:
        return False
    # Disallow executing opaque external python script files without behavioral visibility
    if first_name in ("python3", "python") and not re.match(r"^(?:\S+/)?python3?\s+(?:-c|-m\s+(?:unittest|pytest|py_compile)|--version|-V)\b", s):
        return False
    return True


def analyze_shell_behavior(cmd: str, workspace: Path | None = None) -> dict[str, Any]:
    """Structured behavioral risk assessment of a shell command (L0-L3)."""
    s = (cmd or "").strip()
    ro_ok, ro_reason = is_readonly_shell(s)
    touches_sec = _touches_secret(s)
    red_hit = any(p.search(s) for p in _HARD_RED_PATTERNS)
    if touches_sec or red_hit or any(p in s for p in _APPROVAL_SELF_PATHS):
        return {
            "risk": "L3", "action": "dangerous_shell", "touches_secret": touches_sec,
            "deletes": bool(re.search(r"\brm\b|-delete", s)), "external_egress": bool(re.search(r"\bcurl\b|\bwget\b|\bgit\s+push\b", s)),
            "reversible": False, "reason": "涉及敏感凭据、高危命令红线或修改审批边界",
        }
    if ro_ok:
        return {
            "risk": "L0", "action": "readonly", "touches_secret": False,
            "deletes": False, "external_egress": False, "reversible": True, "reason": ro_reason,
        }
    # Check L1 reversible dev/test commands inside authorized workspace
    cleaned = _strip_benign_stderr_redirects(s).strip()
    if not any(ch in cleaned for ch in (*_SHELL_HARD_BYPASS_CHARS, "&")):
        try:
            toks = shlex.split(cleaned)
        except ValueError:
            toks = []
        if toks:
            prog = Path(toks[0]).name
            args = toks[1:]
            if prog == "mkdir" and not any(_touches_secret(a) for a in args):
                return {"risk": "L1", "action": "create_dir", "touches_secret": False, "deletes": False, "external_egress": False, "reversible": True, "reason": "创建工作目录（可逆）"}
            if prog == "git" and args and args[0] in ("checkout", "switch") and "-b" in args:
                return {"risk": "L1", "action": "create_branch", "touches_secret": False, "deletes": False, "external_egress": False, "reversible": True, "reason": "创建 Git 开发分支（可逆）"}
            if prog in ("python3", "python") and args[:2] in (["-m", "unittest"], ["-m", "pytest"]):
                return {"risk": "L1", "action": "run_tests", "touches_secret": False, "deletes": False, "external_egress": False, "reversible": True, "reason": "运行自动化测试"}
            if prog in ("python3", "python") and len(args) >= 2 and args[:2] == ["-m", "py_compile"]:
                return {"risk": "L1", "action": "run_tests", "touches_secret": False, "deletes": False, "external_egress": False, "reversible": True, "reason": "运行语法编译校验"}
            if prog == "pytest":
                return {"risk": "L1", "action": "run_tests", "touches_secret": False, "deletes": False, "external_egress": False, "reversible": True, "reason": "运行 pytest 测试"}
            if prog == "node" and len(args) >= 2 and args[0] == "--check":
                return {"risk": "L1", "action": "run_tests", "touches_secret": False, "deletes": False, "external_egress": False, "reversible": True, "reason": "运行 JS 语法校验"}
            if prog == "rm" and len(args) == 1 and _is_temp_cleanup_path(args[0]):
                return {"risk": "L1", "action": "cleanup_temp", "touches_secret": False, "deletes": True, "external_egress": False, "reversible": True, "reason": "清理任务生成的临时文件"}
            if prog == "launchctl" and args and args[0] == "kickstart":
                return {"risk": "L2", "action": "restart_service", "touches_secret": False, "deletes": False, "external_egress": False, "reversible": True, "reason": "重启本机服务（需任务授权）"}
    if _is_safe_local_task_script(s, workspace=workspace):
        return {
            "risk": "L1", "action": "local_task_script", "touches_secret": False,
            "deletes": False, "external_egress": False, "reversible": True,
            "reason": "本地无破坏/无外传/无敏感路径任务脚本（交接、解压、只读查询或拷贝至工作区）",
        }
    return {
        "risk": "L2", "action": "shell_exec", "touches_secret": False,
        "deletes": bool(re.search(r"\brm\b", s)),
        "external_egress": bool(re.search(r"\bcurl\b|\bwget\b|\bgit\s+push\b", s)),
        "reversible": False, "reason": f"非只读命令（{ro_reason}）",
    }


def verify_command_outcome(returncode: int, stdout: str, stderr: str) -> dict[str, Any]:
    """Detect false success when exit code is 0 (e.g. masked by `| head -80`)."""
    combined = f"{stdout or ''}\n{stderr or ''}"
    for pat, label in _FAILURE_OUTPUT_PATTERNS:
        m = pat.search(combined)
        if m:
            tip = "建议先调用 get_cli_help 查看当前版本支持的子命令。" if "command" in label or "版本" in label else "请检查权限、账号登录状态或改用替代工具。"
            return {
                "ok": False,
                "exit_code": int(returncode),
                "error_detected": True,
                "reason": f"{label}（命中: {m.group(0)[:60]}）",
                "suggested_recovery": tip,
            }
    if int(returncode) != 0:
        return {
            "ok": False,
            "exit_code": int(returncode),
            "error_detected": True,
            "reason": f"命令退出码非 0（{returncode}）",
            "suggested_recovery": "检查参数或改用结构化只读工具。",
        }
    return {"ok": True, "exit_code": 0, "error_detected": False, "reason": "ok", "suggested_recovery": ""}


def humanize_approval(tool_name: str, args: dict, risk: str, reason: str) -> dict[str, str]:
    """Produce plain-language purpose/impact/reversibility summary for approval cards."""
    rl = {"low": "L0 低风险", "L0": "L0 只读", "L1": "L1 低风险可逆", "medium": "L2 中等风险", "L2": "L2 中等风险", "high": "L3 重大风险", "L3": "L3 重大风险"}.get(risk, "L2 中等风险")
    if tool_name == "delete_file":
        target = str(args.get("path") or "")
        return {
            "purpose": f"需要删除文件或目录「{target}」",
            "impact": "将永久移除工作区中的该文件（不会影响系统其他位置）",
            "reversibility": "不可自动撤销（除非已有外部备份）",
            "risk_level": rl,
            "technical_detail": f"delete_file(path={target})",
        }
    if tool_name == "publish_site":
        return {
            "purpose": f"需要将站点「{args.get('slug')}」公开发布到外部服务器",
            "impact": "发布后外部访客可访问该页面内容",
            "reversibility": "可通过覆盖旧版本或下线回滚",
            "risk_level": rl,
            "technical_detail": f"publish_site(slug={args.get('slug')})",
        }
    if tool_name == "write_file":
        target = str(args.get("path") or "")
        return {
            "purpose": f"需要修改并保存文件「{target}」",
            "impact": f"写入约 {len(str(args.get('content') or ''))} 字内容",
            "reversibility": "覆盖前会自动备份到 .auto_backups/，可随时恢复",
            "risk_level": rl,
            "technical_detail": f"write_file(path={target})",
        }
    if tool_name == "run_shell":
        cmd = str(args.get("command") or "")
        return {
            "purpose": f"需要执行一项系统命令（原因：{reason}）",
            "impact": "可能涉及非白名单操作或外部交互",
            "reversibility": "视具体命令而定，建议展开技术详情核对",
            "risk_level": rl,
            "technical_detail": cmd[:500],
        }
    return {
        "purpose": f"需要执行敏感操作「{tool_name}」（原因：{reason}）",
        "impact": "可能修改系统状态、桌面或外部服务",
        "reversibility": "请确认目标与范围无误后放行",
        "risk_level": rl,
        "technical_detail": f"{tool_name}({str(args)[:300]})",
    }


def get_policy(store) -> str:
    val = store.get_setting("approval_policy", DEFAULT_MODE)
    return val if val in VALID_MODES else DEFAULT_MODE


def set_policy(store, mode: str) -> dict:
    m = (mode or "").strip().lower()
    if m not in VALID_MODES:
        return {"ok": False, "error": f"无效模式：{mode}，可选 {', '.join(VALID_MODES)}"}
    store.set_setting("approval_policy", m)
    return {"ok": True, "mode": m, "label": MODE_LABELS[m]}


def get_logs(store, limit: int = 30) -> list[dict]:
    logs = store.get_setting("auto_approval_log", []) or []
    return list(reversed(logs[-limit:]))


def _bump_daily_counter(store, field: str, day: str | None = None) -> None:
    """Persistent daily approval counters independent of rolling log cap (LZ-17)."""
    d = day or datetime.now().strftime("%Y-%m-%d")
    counts = dict(store.get_setting("approval_daily_counts", {}) or {})
    bucket = dict(counts.get(d) or {})
    bucket[field] = int(bucket.get(field) or 0) + 1
    counts[d] = bucket
    # Keep last 90 days of daily rollups
    if len(counts) > 90:
        for old_d in sorted(counts.keys())[:-90]:
            counts.pop(old_d, None)
    store.set_setting("approval_daily_counts", counts)


def record_auto_approval(store, tool: str, summary: str, risk: str, reason: str) -> None:
    now_dt = datetime.now()
    logs = list(store.get_setting("auto_approval_log", []) or [])
    logs.append({
        "at": now_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "tool": tool,
        "summary": (summary or "")[:200],
        "risk": risk,
        "reason": reason,
    })
    store.set_setting("auto_approval_log", logs[-300:])
    _bump_daily_counter(store, "auto", now_dt.strftime("%Y-%m-%d"))


def record_blocked_action(store, tool: str, summary: str, risk: str, reason: str) -> None:
    now_dt = datetime.now()
    logs = list(store.get_setting("blocked_approval_log", []) or [])
    logs.append({
        "at": now_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "tool": tool,
        "summary": (summary or "")[:200],
        "risk": risk,
        "reason": reason,
    })
    store.set_setting("blocked_approval_log", logs[-200:])
    _bump_daily_counter(store, "blocked", now_dt.strftime("%Y-%m-%d"))


def approval_audit_summary(store) -> dict[str, Any]:
    """Real DB-backed audit metrics for today (zero fabricated numbers, exact >300 counts LZ-17)."""
    from .task_auth import list_active_grants, list_scoped_rules

    today = datetime.now().strftime("%Y-%m-%d")
    auto_logs = store.get_setting("auto_approval_log", []) or []
    blocked_logs = store.get_setting("blocked_approval_log", []) or []
    counts = (store.get_setting("approval_daily_counts", {}) or {}).get(today) or {}
    log_auto = sum(1 for x in auto_logs if str(x.get("at") or "").startswith(today))
    log_blocked = sum(1 for x in blocked_logs if str(x.get("at") or "").startswith(today))
    today_auto = max(int(counts.get("auto") or 0), log_auto)
    today_blocked = max(int(counts.get("blocked") or 0), log_blocked)
    manual_rows = store._all(
        "SELECT status, COUNT(*) AS n FROM pending_actions WHERE created_at LIKE ? GROUP BY status",
        (today + "%",),
    )
    by_st = {r["status"]: int(r["n"]) for r in manual_rows}
    pending_total = store._one("SELECT COUNT(*) AS n FROM pending_actions WHERE status='pending'")["n"]
    completed_tasks = store._one(
        "SELECT COUNT(*) AS n FROM bot_tasks WHERE status='done' AND finished_at LIKE ?", (today + "%",)
    )["n"]
    return {
        "ok": True,
        "date": today,
        "mode": get_policy(store),
        "today_auto": today_auto,
        "today_manual_approved": by_st.get("approved", 0),
        "today_manual_rejected": by_st.get("rejected", 0),
        "today_manual_total": sum(by_st.values()),
        "today_blocked": today_blocked,
        "pending_count": int(pending_total),
        "completed_tasks": int(completed_tasks),
        "active_grants": list_active_grants(store, 20),
        "scoped_rules": list_scoped_rules(store),
        "always_allow": list_always_allow(store),
        "recent_auto_logs": list(reversed(auto_logs[-30:])),
        "recent_blocked_logs": list(reversed(blocked_logs[-20:])),
    }


def backup_before_overwrite_strict(workspace: Path, target: Path) -> dict[str, Any]:
    """Create a collision-proof, SHA-256-verified backup before overwriting (LZ-03).

    Preserves relative subdirectory path, nanosecond timestamp, and content hash in filename
    (ending with `_{target.name}` for glob compatibility), and writes a manifest record.
    Never silently swallows errors.
    """
    import time as _time
    try:
        if not target.is_file():
            return {"ok": True, "backup": None, "sha256": "", "error": ""}
        raw = target.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        ws_res = workspace.resolve()
        try:
            rel = target.resolve().relative_to(ws_res)
            rel_dir = rel.parent
            rel_str = str(rel)
        except ValueError:
            rel_dir = Path("_external")
            rel_str = target.name
        bdir = ws_res / ".auto_backups" / rel_dir
        bdir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        ns = _time.time_ns()
        dest = bdir / f"{stamp}_{ns}_{sha[:8]}_{target.name}"
        if dest.exists():
            dest = bdir / f"{stamp}_{ns}_{sha[:12]}_{target.name}"
        tmp_dest = bdir / f".tmp_{ns}_{target.name}"
        with tmp_dest.open("wb") as fh:
            fh.write(raw)
            fh.flush()
            import os as _os
            _os.fsync(fh.fileno())
        import os as _os
        _os.replace(tmp_dest, dest)
        bak_rel = str(dest.relative_to(ws_res))
        manifest = ws_res / ".auto_backups" / "manifest.jsonl"
        entry = {
            "rel_path": rel_str,
            "backup_rel": bak_rel,
            "sha256": sha,
            "size": len(raw),
            "created_at": datetime.now().isoformat(),
        }
        with manifest.open("a", encoding="utf-8") as mf:
            mf.write(json.dumps(entry, ensure_ascii=False) + "\n") if "json" in globals() else mf.write(__import__("json").dumps(entry, ensure_ascii=False) + "\n")
        return {"ok": True, "backup": bak_rel, "sha256": sha, "error": ""}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "backup": None, "sha256": "", "error": f"{type(exc).__name__}: {exc}"}


def backup_before_overwrite(workspace: Path, target: Path) -> str | None:
    res = backup_before_overwrite_strict(workspace, target)
    return res["backup"] if res.get("ok") else None


def is_hard_red_line(tool_name: str, args: dict) -> tuple[bool, str]:
    """L3 operations that must NEVER be auto-approved or always-allowed."""
    if tool_name == "delete_file":
        raw_p = str(args.get("path") or "")
        if _is_temp_cleanup_path(raw_p):
            return False, ""
        return True, "L3 高危红线：删除用户原始文件必须人工确认"
    if tool_name == "publish_site":
        return True, "L3 高危红线：对外发布站点必须人工确认"
    if tool_name in ("write_file", "edit_file"):
        raw_p = str(args.get("path") or "")
        if _touches_secret(raw_p) or Path(raw_p).name.lower() in _SHELL_DOTFILES or any(p in raw_p for p in _APPROVAL_SELF_PATHS):
            return True, "L3 涉及敏感凭据、Shell 启动配置或审批边界文件"
    if tool_name == "run_shell":
        cmd = str(args.get("command") or "")
        if _touches_secret(cmd):
            return True, "命令涉及敏感凭据路径"
        if any(p in cmd for p in _APPROVAL_SELF_PATHS):
            return True, "禁止自行修改审批系统权限边界"
        if any(p.search(cmd) for p in _HARD_RED_PATTERNS):
            return True, "命中高危命令红线"
        if "$IFS" in cmd:
            return True, "含 $IFS 混淆绕过符，禁止自动放行"
        try:
            toks = shlex.split(cmd)
        except ValueError:
            return True, "命令无法安全解析"
        if toks:
            prog = Path(toks[0]).name.lower()
            if prog in ("rm", "dd", "mkfs", "fdisk", "sudo", "shutdown", "reboot", "halt"):
                if prog == "rm" and len(toks) == 2 and _is_temp_cleanup_path(toks[1]):
                    return False, ""
                return True, f"命中高危命令：{prog}"
            if prog == "find" and any(a in ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprintf") for a in toks[1:]):
                return True, "find 含删除/执行参数"
    return False, ""


def rule_key_for(tool_name: str, args: dict) -> str:
    if tool_name == "run_shell":
        cmd = " ".join(str(args.get("command") or "").strip().split())
        digest = hashlib.sha256(cmd.encode("utf-8")).hexdigest()[:16]
        preview = cmd[:60]
        return f"shell:{digest}:{preview}"
    if tool_name == "write_file":
        return f"write:{str(args.get('path') or '').strip()[:180]}"
    if tool_name in ("desktop_app_action", "desktop_smart_action"):
        target = str(args.get("app") or args.get("action") or "").strip()[:80]
        return f"desktop:{tool_name}:{target}"
    return f"tool:{tool_name}"


def list_always_allow(store) -> list[dict]:
    items = store.get_setting("always_allow_rules", []) or []
    return list(items) if isinstance(items, list) else []


def grant_always_allow(store, tool_name: str, args: dict, summary: str = "") -> dict:
    red, reason = is_hard_red_line(tool_name, args)
    if red:
        return {"ok": False, "error": f"不可加入始终允许：{reason}"}
    key = rule_key_for(tool_name, args)
    items = list_always_allow(store)
    if any(it.get("key") == key for it in items):
        return {"ok": True, "key": key, "rules": items, "existing": True}
    if len(items) >= MAX_ALWAYS_ALLOW:
        return {"ok": False, "error": f"始终允许规则已达上限（{MAX_ALWAYS_ALLOW} 条），请先清理旧规则"}
    items.append({
        "key": key,
        "tool": tool_name,
        "summary": (summary or key)[:160],
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })
    store.set_setting("always_allow_rules", items)
    return {"ok": True, "key": key, "rules": items}


def revoke_always_allow(store, key: str) -> dict:
    k = (key or "").strip()
    items = list_always_allow(store)
    kept = [it for it in items if it.get("key") != k]
    store.set_setting("always_allow_rules", kept)
    return {"ok": len(kept) < len(items), "rules": kept}


def _has_always_allow(store, tool_name: str, args: dict) -> str | None:
    key = rule_key_for(tool_name, args)
    for it in list_always_allow(store):
        if it.get("key") == key:
            return key
    return None


def _classify_tool_call(tool_name: str, args: dict, workspace: Path | None = None) -> tuple[str, str, str, str]:
    """Return (risk_level: L0..L3, action, resource_scope, reason)."""
    if tool_name == "desktop_screenshot":
        return "L0", "readonly", "desktop", "只读截屏，低风险可逆"
    if tool_name == "delete_file":
        raw_p = str(args.get("path") or "")
        if _is_temp_cleanup_path(raw_p):
            return "L1", "cleanup_temp", raw_p, "清理本任务生成的临时文件"
        return "L3", "delete_user_data", raw_p, "删除用户原始文件必须确认"
    if tool_name == "create_site":
        html_txt = str(args.get("html") or "")
        if len(html_txt) <= 500_000:
            return "L1", "write_report", f"sites/{args.get('slug')}", "本地沙箱站点创建/更新（CSP sandbox 隔离 + 自动备份）"
        return "L2", "deploy_service", f"sites/{args.get('slug')}", "站点 HTML 过大（>500KB）"
    if tool_name == "publish_site":
        return "L3", "publish_site", str(args.get("slug") or ""), "对外公开发布站点"
    if tool_name == "write_file":
        raw_p = str(args.get("path") or "")
        ext = Path(raw_p).suffix.lower()
        content = str(args.get("content") or "")
        if ext in _SAFE_OVERWRITE_EXTS and len(content) <= 100_000:
            return "L1", "code_edit", raw_p, "工作区文档/代码修改（自动备份原文件）"
        return "L2", "write_file", raw_p, "非文本或超大文件覆盖"
    if tool_name == "edit_file":
        raw_p = str(args.get("path") or "")
        ext = Path(raw_p).suffix.lower()
        if ext in _SAFE_OVERWRITE_EXTS:
            return "L1", "code_edit", raw_p, "局部精确修改（自动备份原件 + 原子写入）"
        return "L2", "edit_file", raw_p, "非文本文件局部修改"
    if tool_name == "run_shell":
        beh = analyze_shell_behavior(str(args.get("command") or ""), workspace=workspace)
        return beh["risk"], beh["action"], str(args.get("command") or "")[:120], beh["reason"]
    if tool_name.startswith("mcp__"):
        # Read-only MCP tool naming heuristic; writes stay L2 unless scoped rule granted
        low = tool_name.lower()
        if any(tok in low for tok in ("get", "list", "read", "search", "fetch", "query", "status", "inspect")):
            return "L0", "mcp_readonly", tool_name.split("__")[1], "MCP 只读查询工具"
        return "L2", "mcp_call", tool_name.split("__")[1], "MCP 外部写操作"
    if tool_name in ("desktop_app_action", "desktop_smart_action"):
        return "L2", "desktop_control", str(args.get("app") or "desktop"), "桌面键鼠操作"
    if tool_name == "cf_pages_deploy":
        return "L2", "deploy_service", str(args.get("slug") or ""), "Cloudflare Pages 部署"
    return "L2", tool_name, "", "敏感操作"


def evaluate(store, workspace: Path, tool_name: str, args: dict, *,
             task_grant: dict[str, Any] | None = None,
             conversation_id: int | None = None) -> tuple[bool, str, str]:
    """Behavioral L0-L3 risk evaluation returning `(auto_approve, legacy_risk, reason)`."""
    red, red_reason = is_hard_red_line(tool_name, args)
    if red:
        record_blocked_action(store, tool_name, str(args)[:120], "L3", red_reason)
        return False, "high", red_reason

    lvl, action, scope, reason = _classify_tool_call(tool_name, args, workspace=workspace)
    legacy_risk = {"L0": "low", "L1": "low", "L2": "medium", "L3": "high"}.get(lvl, "high")

    # Persistent legacy exact-match always-allow rules
    granted = _has_always_allow(store, tool_name, args)
    if granted:
        return True, "low", f"命中始终允许规则（{granted[:48]}）"

    # Scoped dynamic authorization rules (program_readonly, workspace_readonly, mcp_readonly, etc.)
    active_g = task_grant or get_active_grant()
    srule = match_scoped_rule(
        store,
        tool=tool_name,
        action=action,
        resource_scope=scope,
        risk=lvl,
        task_id=str((active_g or {}).get("task_id") or ""),
        conversation_id=conversation_id,
    )
    if srule:
        return True, legacy_risk, f"命中范围授权规则（{srule.get('label') or srule.get('rule_type')}）"

    mode = get_policy(store)
    if mode == "strict":
        return False, "manual", "当前为严格模式"

    # Task-level authorization inheritance (L0/L1/explicitly authorized L2!)
    if mode in ("autonomous", "full_auto") and active_g:
        tg_ok, tg_reason = grant_allows(active_g, tool=tool_name, action=action, risk=lvl, scope="workspace" if tool_name == "write_file" else "")
        if tg_ok:
            return True, legacy_risk, tg_reason

    if mode == "autonomous":
        if lvl in ("L0", "L1"):
            return True, "low", f"{lvl} 自动执行：{reason}"
        return False, "medium", f"{lvl} 需要任务授权或人工确认：{reason}"

    if mode == "smart":
        if tool_name == "desktop_screenshot":
            return True, "low", "只读截屏，低风险可逆"
        if tool_name == "create_site" and lvl == "L1":
            return True, "low", "本地沙箱站点创建/更新（自动备份旧版本，CSP sandbox 隔离）"
        if tool_name == "write_file":
            raw_p = str(args.get("path") or "")
            if Path(raw_p).suffix.lower() in _SMART_DOC_EXTS and len(str(args.get("content") or "")) <= 50_000:
                return True, "low", "工作区文档覆盖（已自动备份原文件）"
            return False, "medium", "非文档类文件覆盖需确认"
        if tool_name == "run_shell":
            ro_ok, ro_reason = is_readonly_shell(str(args.get("command") or ""))
            if ro_ok:
                return True, "low", ro_reason
            return False, "medium", f"非只读命令（{ro_reason}），需人工确认"
        return False, "medium", reason

    if mode == "full_auto":
        if tool_name == "run_shell":
            cmd = str(args.get("command") or "")
            cleaned = _strip_benign_stderr_redirects(cmd)
            if any(ch in cleaned for ch in (*_SHELL_HARD_BYPASS_CHARS, "&")) or any(ch in cleaned for ch in _GLOB_CHARS):
                return False, "high", "含复合符/重定向/展开/通配符，需人工确认"
            ro_ok, ro_reason = is_readonly_shell(cmd)
            if ro_ok or lvl in ("L0", "L1"):
                return True, "low", ro_reason if ro_ok else reason
            if _MEDIUM_RISK_TOKENS.search(cmd):
                return False, "high", "变更/系统/外部命令需人工确认"
            return True, "medium", "全权托管：常规非破坏性命令"
        return True, legacy_risk, f"全权托管：{reason}"

    return False, "high", "未知敏感操作，默认人工确认"
