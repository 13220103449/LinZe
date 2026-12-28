"""Risk-tiered autonomous approval engine for LinZe.

Modes (stored in Store setting "approval_policy"):
- strict:    Every sensitive tool call requires manual approval (safe default for fresh DBs).
- smart:     Low-risk, reversible actions (read-only shell commands/pipelines, desktop screenshots,
             small workspace text/markdown overwrites with automatic backup) are auto-approved and
             logged transparently; destructive/system/external actions still require confirmation.
- full_auto: Low & medium-risk actions (including desktop control and non-destructive shell)
             are auto-approved; hard red lines (delete_file, publish_site, sudo/rm -rf/dd/mkfs,
             launchctl, force-push, secret credential access) ALWAYS require confirmation.
"""
from __future__ import annotations

import hashlib
import re
import shlex
import shutil
from datetime import datetime
from pathlib import Path

VALID_MODES = ("strict", "smart", "full_auto")
MAX_ALWAYS_ALLOW = 200
MODE_LABELS = {
    "strict": "严格模式（全部敏感操作均需确认）",
    "smart": "智能自主（低风险自动放行并留痕，高风险仍需确认）",
    "full_auto": "全权托管（除硬红线外自动放行）",
}

_READONLY_CMDS = {
    "ls", "pwd", "whoami", "id", "date", "uname", "hostname", "sw_vers",
    "cat", "head", "tail", "wc", "grep", "egrep", "fgrep", "rg",
    "sort", "uniq", "cut", "tr", "stat", "file", "du", "df", "ps",
    "which", "whereis", "echo", "printf", "basename", "dirname", "realpath",
    "readlink", "md5", "shasum", "tree", "cal", "uptime",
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
_SAFE_OVERWRITE_EXTS = {".md", ".txt", ".csv", ".tsv", ".log", ".note", ".json", ".yaml", ".yml", ".html", ".css"}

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
_SHELL_HARD_BYPASS_CHARS = ("$", "`", "\n", "\r", ">", "<")
_GLOB_CHARS = ("*", "?", "[", "]")
_FIND_PATTERN_FLAGS = frozenset({"-name", "-iname", "-path", "-ipath"})

# Hard red-line patterns that must NEVER be auto-approved in any mode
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


def _split_and_chains(cmd: str) -> tuple[list[str] | None, str]:
    """Split on `&&` or `;` outside quotes; every resulting segment is individually read-only checked.

    Rejects single `&` (background exec) and `||`.
    """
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
    """Split one && segment on single `|` outside quotes."""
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
                buf.append(seg[i + 1])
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


def _strip_benign_stderr_redirects(cmd: str) -> str:
    """Remove unquoted standalone `2>&1` / `2>/dev/null` stderr silencers before strict safety checks.

    Any other redirection (e.g. `>`, `>>`, `1>`, `>/tmp/x`, `<`, `2>file`) remains intact and blocked.
    """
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
        prev_ok = (i == 0 or cmd[i - 1].isspace())
        if prev_ok:
            for tok in ("2>/dev/null", "2>&1"):
                end = i + len(tok)
                if cmd.startswith(tok, i) and (end == n or cmd[end].isspace() or cmd[end] in ("|", "&")):
                    i = end
                    break
            else:
                out.append(ch)
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def is_readonly_shell(cmd: str) -> tuple[bool, str]:
    """Return (True, reason) only if every `&&` / `|` stage is strictly read-only, non-secret.

    Allows benign secretary chains like:
      `cd ~/.openclaw/workspace/agents/starbucks && ls -la && find . -iname "*ADT*"`
      `ls -la /tmp/openclaw/downloads/ 2>/dev/null | grep "12-05"`
      `mmx vision describe --image uploads/pic.jpg --prompt "..." 2>&1 | head -80`
      `openclaw browser tabs 2>&1 | head -40`
    while strictly blocking single `&`, `;`, `||`, `$`, `` ` ``, file redirects `>`/`<`, newlines,
    unquoted globs (`cat ~/.ss*/id_rsa`), recursive scans of `~` or `/`, secret paths,
    and write/exec flags (`find -delete/-exec`, `sort -o`, `git -c`).
    """
    s = _strip_benign_stderr_redirects((cmd or "").strip()).strip()
    if not s:
        return False, "空命令"
    # Always reject variable/command substitution, semicolons, redirects, and multiline scripts
    if any(ch in s for ch in _SHELL_HARD_BYPASS_CHARS):
        return False, "含复合控制符、变量展开或重定向"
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
            # Pure directory change tracked across subsequent `&&` stages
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
            # Quoted globs are ONLY allowed as the literal pattern right after `find -name/-iname/-path/-ipath`
            skip_glob_idxs: set[int] = set()
            if prog == "find":
                for idx, a in enumerate(args[:-1]):
                    if a in _FIND_PATTERN_FLAGS:
                        skip_glob_idxs.add(idx + 1)
            for idx, a in enumerate(args):
                if idx not in skip_glob_idxs and any(ch in a for ch in _GLOB_CHARS):
                    if prog not in ("grep", "egrep", "fgrep", "rg"):
                        return False, f"{prog} 含通配符参数"
            # Block recursive grep/rg/find/du/tree/ls scanning home root or "/" (exposes dotfiles/secrets)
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
            # Block write/exec flags across read-only commands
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
                # Only allow pure line-range prints like `sed -n '60,200p' file`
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
                # Allow strictly loopback read-only GET (e.g. local CDP `curl -s http://127.0.0.1:18800/json`)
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


def get_policy(store) -> str:
    val = store.get_setting("approval_policy", "strict")
    return val if val in VALID_MODES else "strict"


def set_policy(store, mode: str) -> dict:
    m = (mode or "").strip().lower()
    if m not in VALID_MODES:
        return {"ok": False, "error": f"无效模式：{mode}，可选 {', '.join(VALID_MODES)}"}
    store.set_setting("approval_policy", m)
    return {"ok": True, "mode": m, "label": MODE_LABELS[m]}


def get_logs(store, limit: int = 30) -> list[dict]:
    logs = store.get_setting("auto_approval_log", []) or []
    return list(reversed(logs[-limit:]))


def record_auto_approval(store, tool: str, summary: str, risk: str, reason: str) -> None:
    logs = list(store.get_setting("auto_approval_log", []) or [])
    logs.append({
        "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "tool": tool,
        "summary": (summary or "")[:200],
        "risk": risk,
        "reason": reason,
    })
    store.set_setting("auto_approval_log", logs[-100:])


def backup_before_overwrite(workspace: Path, target: Path) -> str | None:
    """Save a reversible copy of an existing workspace file before auto-overwriting it."""
    try:
        if not target.is_file():
            return None
        bdir = workspace / ".auto_backups"
        bdir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest = bdir / f"{stamp}_{target.name}"
        shutil.copy2(target, dest)
        return str(dest.relative_to(workspace))
    except Exception:
        return None


def is_hard_red_line(tool_name: str, args: dict) -> tuple[bool, str]:
    """Return (True, reason) for operations that must NEVER be auto-approved or always-allowed."""
    if tool_name in ("delete_file", "publish_site"):
        return True, "高危红线：删除/对外发布站点必须人工确认"
    if tool_name == "write_file":
        raw_p = str(args.get("path") or "")
        if _touches_secret(raw_p) or Path(raw_p).name.lower() in _SHELL_DOTFILES:
            return True, "涉及敏感凭据或 Shell 启动配置"
    if tool_name == "run_shell":
        cmd = str(args.get("command") or "")
        if _touches_secret(cmd):
            return True, "命令涉及敏感凭据路径"
        if any(p.search(cmd) for p in _HARD_RED_PATTERNS):
            return True, "命中高危命令红线"
        if any(ch in cmd for ch in ("$IFS", "$(", "`", "${")):
            return True, "含 Shell 变量/命令替换，禁止自动放行"
        # Token-level basename check catches /bin/rm, /usr/bin/dd, /usr/bin/find -delete, etc.
        try:
            toks = shlex.split(cmd)
        except ValueError:
            return True, "命令无法安全解析"
        if toks:
            prog = Path(toks[0]).name.lower()
            if prog in ("rm", "dd", "mkfs", "fdisk", "sudo", "shutdown", "reboot", "halt"):
                return True, f"命中高危命令：{prog}"
            if prog == "find" and any(a in ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprintf") for a in toks[1:]):
                return True, "find 含删除/执行参数"
    return False, ""


def rule_key_for(tool_name: str, args: dict) -> str:
    """Stable collision-free permission key for persistent Always-Allow grants.

    Uses a SHA-256 digest of the FULL normalized shell command so two different
    scripts sharing the same prefix can never collide and bypass approval.
    """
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
    """Persist a bounded Always-Allow rule unless blocked by hard red lines."""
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


def evaluate(store, workspace: Path, tool_name: str, args: dict) -> tuple[bool, str, str]:
    """Decide whether to auto-approve a sensitive tool call.

    Returns (auto_approve: bool, risk: "low"|"medium"|"high", reason: str).
    """
    # Hard red lines NEVER auto-approve or bypass via always-allow in any mode
    red, red_reason = is_hard_red_line(tool_name, args)
    if red:
        return False, "high", red_reason

    # User-granted persistent Always-Allow rules (bounded, revocable, non-red-line only)
    granted = _has_always_allow(store, tool_name, args)
    if granted:
        return True, "low", f"命中始终允许规则（{granted[:48]}）"

    mode = get_policy(store)
    if mode == "strict":
        return False, "manual", "当前为严格模式"

    if tool_name == "desktop_screenshot":
        return True, "low", "只读截屏，低风险可逆"

    if tool_name == "create_site":
        html_txt = str(args.get("html") or "")
        if len(html_txt) <= 500_000:
            return True, "low", "本地沙箱站点创建/更新（自动备份旧版本，CSP sandbox 隔离）"
        return False, "medium", "站点 HTML 过大（>500KB），需人工确认"

    if tool_name == "write_file":
        raw_p = str(args.get("path") or "")
        ext = Path(raw_p).suffix.lower()
        content = str(args.get("content") or "")
        if _touches_secret(raw_p):
            return False, "high", "涉及敏感凭据文件"
        if ext in _SAFE_OVERWRITE_EXTS and len(content) <= 50_000:
            return True, "low", "工作区文档覆盖（已自动备份原文件）"
        if mode == "full_auto" and len(content) <= 100_000:
            return True, "medium", "全权托管：工作区文件覆盖（已自动备份原文件）"
        return False, "medium", "非文档类文件覆盖需确认"

    if tool_name == "run_shell":
        cmd = str(args.get("command") or "")
        if _touches_secret(cmd):
            return False, "high", "命令涉及敏感凭据路径"
        if any(p.search(cmd) for p in _HARD_RED_PATTERNS):
            return False, "high", "命中高危命令红线"
        ro_ok, ro_reason = is_readonly_shell(cmd)
        if ro_ok:
            return True, "low", ro_reason
        if mode == "full_auto":
            if any(ch in cmd for ch in (*_SHELL_HARD_BYPASS_CHARS, "&")) or any(ch in cmd for ch in _GLOB_CHARS):
                return False, "high", "含复合符/重定向/展开/通配符，需人工确认"
            if _MEDIUM_RISK_TOKENS.search(cmd):
                return False, "high", "变更/系统/外部命令需人工确认"
            return True, "medium", "全权托管：常规非破坏性命令"
        return False, "medium", f"非只读命令（{ro_reason}），需人工确认"

    if tool_name in ("desktop_app_action", "desktop_smart_action"):
        if mode == "full_auto":
            return True, "medium", "全权托管：桌面控制操作"
        return False, "medium", "桌面控制涉及键鼠输入，需人工确认"

    return False, "high", "未知敏感操作，默认人工确认"
