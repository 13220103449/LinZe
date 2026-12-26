"""Secret & sensitive-URL redaction (adapted from OpenClaw net-policy/redact-sensitive-url.ts)."""
from __future__ import annotations

import re
import urllib.parse

_SENSITIVE_QUERY_KEYS = frozenset({
    "token", "key", "api_key", "apikey", "secret", "access_token", "auth_token",
    "password", "pass", "passwd", "auth", "jwt", "session", "id_token", "code",
    "client_secret", "app_secret", "hook_token", "refresh_token", "signature",
    "x_amz_signature", "x_amz_security_token", "private_key", "credential",
    "authorization", "sig", "x_api_key", "x_access_token", "x_auth_token",
})
_TOKEN_SUFFIX_RE = re.compile(r"(?:^|_)token(?:_[a-f0-9]{16,})?$")
_TELEGRAM_BOT_RE = re.compile(r"/bot\d{6,}(?::|%3[aA])[A-Za-z0-9_-]{20,}(?=/|$)", re.I)
_URL_RE = re.compile(r"https?://[^\s<>\"'`)\]]+", re.I)
_SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"\b(sk-[A-Za-z0-9_-]{12,})\b"),
    re.compile(r"\b(oc_sk_[A-Za-z0-9_-]{8,})\b"),
    re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{12,})\b"),
    re.compile(r"\b(github_pat_[A-Za-z0-9_]{16,})\b"),
    re.compile(r"\b(xox[bpars]-[A-Za-z0-9-]{10,})\b"),
    re.compile(r"\b(AIza[0-9A-Za-z_-]{20,})\b"),
    re.compile(r"\b(AKIA[0-9A-Z]{12,})\b"),
    re.compile(r"\b(lzs?_[A-Za-z0-9_-]{12,})\b"),
    re.compile(r"\b(eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})\b"),
    re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(?i)\b((?:api[_-]?key|token|secret|password|passwd)\s*[:=]\s*['\"]?)[^\s'\"]{8,}"),
]


def _normalize_param_name(name: str) -> tuple[str, bool]:
    cur = re.sub(r"[\s+]", "", name or "")
    for _ in range(8):
        try:
            decoded = re.sub(r"[\s+]", "", urllib.parse.unquote(cur))
        except Exception:  # noqa: BLE001
            break
        if decoded == cur:
            return cur.lower().replace("-", "_"), False
        cur = decoded
    return cur.lower().replace("-", "_"), ("%" in cur)


def is_sensitive_query_param(name: str) -> bool:
    norm, unresolved = _normalize_param_name(name)
    return unresolved or (norm in _SENSITIVE_QUERY_KEYS) or bool(_TOKEN_SUFFIX_RE.search(norm))


def redact_url(url: str) -> str:
    """Redact credentials, Telegram bot tokens, and sensitive query parameters in a URL."""
    raw = (url or "").strip()
    if not raw:
        return raw
    try:
        parsed = urllib.parse.urlsplit(raw)
    except ValueError:
        return raw
    if not parsed.scheme or not parsed.netloc:
        return raw
    netloc = parsed.netloc
    mutated = False
    if "@" in netloc:
        userinfo, host = netloc.rsplit("@", 1)
        if ":" in userinfo:
            user, pwd = userinfo.split(":", 1)
            netloc = f"{'***' if user else ''}:{'***' if pwd else ''}@{host}"
        else:
            netloc = f"***@{host}"
        mutated = True
    path = _TELEGRAM_BOT_RE.sub("/bot***", parsed.path)
    if path != parsed.path:
        mutated = True
    query = parsed.query
    if query:
        pairs = urllib.parse.parse_qsl(query, keep_blank_values=True)
        new_pairs = []
        seen: set[str] = set()
        for k, v in pairs:
            if is_sensitive_query_param(k):
                mutated = True
                if k in seen:
                    continue
                seen.add(k)
                new_pairs.append((k, "***"))
            elif "://" in v or "@" in v or "%" in v:
                rv = redact_url(urllib.parse.unquote(v))
                if rv != urllib.parse.unquote(v):
                    mutated = True
                    new_pairs.append((k, rv))
                else:
                    new_pairs.append((k, v))
            else:
                new_pairs.append((k, v))
        if mutated:
            query = urllib.parse.urlencode(new_pairs, safe="*")
    if not mutated:
        return raw
    return urllib.parse.urlunsplit((parsed.scheme, netloc, path, query, parsed.fragment))


def redact_secrets(text: str) -> str:
    """Redact sensitive URLs, API keys, bearer tokens, and PEM blocks from arbitrary text."""
    s = str(text or "")
    if not s:
        return s
    s = _URL_RE.sub(lambda m: redact_url(m.group(0)), s)
    s = _SECRET_PATTERNS[0].sub("[REDACTED_PRIVATE_KEY]", s)
    for pat in _SECRET_PATTERNS[1:10]:
        s = pat.sub(lambda m: m.group(1)[:6] + "•••", s)
    for pat in _SECRET_PATTERNS[10:]:
        s = pat.sub(lambda m: m.group(1) + "***", s)
    return s
