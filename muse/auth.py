"""Zero-dependency auth module: scrypt password hashing, SQLite sessions, and SMTP email OTP."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import smtplib
import threading
import time
from datetime import datetime, timedelta
from email.message import EmailMessage

SESSION_TTL_DAYS = 30
CODE_TTL_MINUTES = 10

SCHEMA = """
CREATE TABLE IF NOT EXISTS auth_sessions (
    token TEXT PRIMARY KEY,
    username TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL,
    code_hash TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used INTEGER DEFAULT 0,
    attempts INTEGER DEFAULT 0
);
"""

MAX_OTP_ATTEMPTS = 5
MAX_FAILS_PER_IP = 8
MAX_FAILS_PER_ACCT = 5

_RATE_LOCK = threading.Lock()
_LOGIN_FAILS: dict[str, list[float]] = {}
_ACCT_FAILS: dict[str, list[float]] = {}
_CODE_SENDS: dict[str, float] = {}


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def init_schema(store) -> None:
    with store._lock:
        store.db.executescript(SCHEMA)
        cols = {r["name"] for r in store._all("PRAGMA table_info(auth_codes)")}
        if "attempts" not in cols:
            store.db.execute("ALTER TABLE auth_codes ADD COLUMN attempts INTEGER DEFAULT 0")
        store.db.commit()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        alg, salt_hex, dk_hex = stored.split("$", 2)
        if alg != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
        got = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=len(expected))
        return hmac.compare_digest(got, expected)
    except Exception:
        return False


def _hash_code(email: str, code: str) -> str:
    return hashlib.sha256(f"{email.lower()}:{code}".encode("utf-8")).hexdigest()


def _mask_email(email: str) -> str:
    if "@" not in email:
        return ""
    local, dom = email.split("@", 1)
    if len(local) <= 2:
        return local[:1] + "***@" + dom
    return local[:2] + "***@" + dom


def _hash_session(sid: str) -> str:
    return "h$" + hashlib.sha256(sid.encode("utf-8")).hexdigest()


def _check_fail_limit(ip: str, acct_key: str = "") -> bool:
    now = time.time()
    with _RATE_LOCK:
        arr = [t for t in _LOGIN_FAILS.get(ip, []) if now - t < 300]
        _LOGIN_FAILS[ip] = arr
        if len(arr) >= MAX_FAILS_PER_IP:
            return False
        if acct_key:
            ak = acct_key.strip().lower()
            aarr = [t for t in _ACCT_FAILS.get(ak, []) if now - t < 300]
            _ACCT_FAILS[ak] = aarr
            if len(aarr) >= MAX_FAILS_PER_ACCT:
                return False
        return True


def _record_fail(ip: str, acct_key: str = "") -> None:
    now = time.time()
    with _RATE_LOCK:
        arr = [t for t in _LOGIN_FAILS.get(ip, []) if now - t < 300]
        arr.append(now)
        _LOGIN_FAILS[ip] = arr
        if acct_key:
            ak = acct_key.strip().lower()
            aarr = [t for t in _ACCT_FAILS.get(ak, []) if now - t < 300]
            aarr.append(now)
            _ACCT_FAILS[ak] = aarr


def _clear_fails(ip: str, acct_key: str = "") -> None:
    with _RATE_LOCK:
        _LOGIN_FAILS.pop(ip, None)
        if acct_key:
            _ACCT_FAILS.pop(acct_key.strip().lower(), None)


def get_account(store) -> dict:
    return store.get_setting("auth_account", {}) or {}


def smtp_ready(cfg: dict) -> bool:
    em = (cfg or {}).get("email") or {}
    return bool(em.get("smtp_host") and em.get("smtp_user") and em.get("smtp_pass"))


def auth_status(store, cfg: dict, authenticated: bool = False) -> dict:
    acc = get_account(store)
    em_cfg = (cfg or {}).get("email") or {}
    email = acc.get("email") or em_cfg.get("to_email") or ""
    has_acc = bool(acc.get("username") and acc.get("password_hash"))
    base = {
        "has_account": has_acc,
        "email_smtp_ready": smtp_ready(cfg),
        "token_enabled": bool((cfg or {}).get("server", {}).get("access_token")),
    }
    if authenticated:
        base["username"] = acc.get("username") or ""
        base["email_masked"] = _mask_email(email)
    return base


def setup_account(store, username: str, password: str, email: str = "",
                  current_password: str = "") -> dict:
    existing = get_account(store)
    if existing.get("username") and existing.get("password_hash"):
        if not verify_password(current_password or "", existing["password_hash"]):
            return {"ok": False, "error": "账号已存在，修改需提供当前密码"}
    username = (username or "").strip()
    email = (email or "").strip().lower()
    if len(username) < 2:
        return {"ok": False, "error": "用户名至少 2 个字符"}
    if len(password or "") < 6:
        return {"ok": False, "error": "密码至少 6 位"}
    if email and "@" not in email:
        return {"ok": False, "error": "邮箱格式不正确"}
    store.set_setting("auth_account", {
        "username": username,
        "password_hash": hash_password(password),
        "email": email,
        "updated_at": _now().isoformat(),
    })
    return {"ok": True, "username": username, "email_masked": _mask_email(email)}


def create_session(store, username: str) -> str:
    init_schema(store)
    sid = "lzs_" + secrets.token_urlsafe(32)
    now = _now()
    exp = now + timedelta(days=SESSION_TTL_DAYS)
    store._exec("DELETE FROM auth_sessions WHERE expires_at < ?", (now.isoformat(),))
    # Store SHA-256 hash only so DB disclosure never yields live session cookies
    store._exec(
        "INSERT INTO auth_sessions(token, username, created_at, expires_at) VALUES (?,?,?,?)",
        (_hash_session(sid), username, now.isoformat(), exp.isoformat()),
    )
    return sid


def verify_session(store, sid: str) -> str | None:
    if not sid or not sid.startswith("lzs_"):
        return None
    init_schema(store)
    h = _hash_session(sid)
    row = store._one("SELECT username, expires_at FROM auth_sessions WHERE token=?", (h,))
    if not row:
        return None
    if row["expires_at"] < _now().isoformat():
        store._exec("DELETE FROM auth_sessions WHERE token=?", (h,))
        return None
    return row["username"]


def revoke_session(store, sid: str) -> None:
    if not sid:
        return
    init_schema(store)
    store._exec("DELETE FROM auth_sessions WHERE token=?", (_hash_session(sid),))


def login_with_password(store, username: str, password: str, ip: str = "") -> dict:
    uname_key = f"pw:{(username or '').strip().lower()}"
    if not _check_fail_limit(ip, uname_key):
        return {"ok": False, "error": "尝试次数过多，请 5 分钟后再试"}
    acc = get_account(store)
    if not (acc.get("username") and acc.get("password_hash")):
        return {"ok": False, "error": "尚未设置账号密码，请先用「令牌登录」进入设置页创建"}
    u_ok = hmac.compare_digest((username or "").strip().encode("utf-8"), acc["username"].encode("utf-8"))
    p_ok = verify_password(password or "", acc["password_hash"])
    if not (u_ok and p_ok):
        _record_fail(ip, uname_key)
        return {"ok": False, "error": "账号或密码错误"}
    _clear_fails(ip, uname_key)
    return {"ok": True, "session": create_session(store, acc["username"]), "username": acc["username"]}


def login_with_token(store, given: str, server_token: str, ip: str = "") -> dict:
    tok_key = "tok:global"
    if not _check_fail_limit(ip, tok_key):
        return {"ok": False, "error": "尝试次数过多，请 5 分钟后再试"}
    if not server_token or not secrets.compare_digest((given or "").strip().encode("utf-8"), server_token.encode("utf-8")):
        _record_fail(ip, tok_key)
        return {"ok": False, "error": "访问令牌错误"}
    _clear_fails(ip, tok_key)
    acc = get_account(store)
    user = acc.get("username") or "owner"
    return {"ok": True, "session": create_session(store, user), "username": user}


def request_email_code(store, cfg: dict, email: str, ip: str = "") -> dict:
    if not smtp_ready(cfg):
        return {"ok": False, "error": "尚未配置 SMTP 发信邮箱（在 config.json 添加 email 配置即可启用）"}
    email = (email or "").strip().lower()
    acc = get_account(store)
    em_cfg = (cfg or {}).get("email") or {}
    allowed = (acc.get("email") or em_cfg.get("to_email") or "").strip().lower()
    if not allowed or not hmac.compare_digest(email.encode("utf-8"), allowed.encode("utf-8")):
        # Generic response prevents email enumeration while still blocking unauthorized emails
        return {"ok": True, "message": "如果该邮箱已绑定，验证码已发送（10 分钟内有效）"}
    now_ts = time.time()
    with _RATE_LOCK:
        if now_ts - _CODE_SENDS.get(email, 0) < 60:
            return {"ok": False, "error": "发送太频繁，请 60 秒后再试"}
        _CODE_SENDS[email] = now_ts
    code = f"{secrets.randbelow(1000000):06d}"
    init_schema(store)
    exp = (_now() + timedelta(minutes=CODE_TTL_MINUTES)).isoformat()
    store._exec("INSERT INTO auth_codes(email, code_hash, expires_at, used) VALUES (?,?,?,0)",
                (email, _hash_code(email, code), exp))
    msg = EmailMessage()
    msg["Subject"] = f"【林泽】登录验证码：{code}"
    msg["From"] = em_cfg.get("from_addr") or em_cfg["smtp_user"]
    msg["To"] = email
    msg.set_content(f"哥，你的林泽网页端登录验证码是：{code}\n\n10 分钟内有效，请勿泄露给他人。")
    host = em_cfg["smtp_host"]
    port = int(em_cfg.get("smtp_port") or (465 if em_cfg.get("use_ssl", True) else 587))
    try:
        if em_cfg.get("use_ssl", port == 465):
            with smtplib.SMTP_SSL(host, port, timeout=10) as s:
                s.login(em_cfg["smtp_user"], em_cfg["smtp_pass"])
                s.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=10) as s:
                s.starttls()
                s.login(em_cfg["smtp_user"], em_cfg["smtp_pass"])
                s.send_message(msg)
    except Exception as e:
        return {"ok": False, "error": f"邮件发送失败：{e}"}
    return {"ok": True, "message": "验证码已发送，请查收邮箱（10 分钟内有效）"}


def verify_email_code(store, email: str, code: str, ip: str = "") -> dict:
    email = (email or "").strip().lower()
    code = (code or "").strip()
    em_key = f"otp:{email}"
    if not _check_fail_limit(ip, em_key):
        return {"ok": False, "error": "尝试次数过多，请 5 分钟后再试"}
    if not email or not code:
        return {"ok": False, "error": "请输入邮箱和验证码"}
    init_schema(store)
    row = store._one(
        "SELECT id, code_hash, expires_at, COALESCE(attempts, 0) AS attempts FROM auth_codes "
        "WHERE email=? AND used=0 ORDER BY id DESC LIMIT 1",
        (email,),
    )
    if not row or row["expires_at"] < _now().isoformat():
        _record_fail(ip, em_key)
        return {"ok": False, "error": "验证码无效或已过期"}
    if int(row["attempts"]) >= MAX_OTP_ATTEMPTS:
        store._exec("UPDATE auth_codes SET used=1 WHERE id=?", (row["id"],))
        _record_fail(ip, em_key)
        return {"ok": False, "error": "验证码错误次数过多已失效，请重新获取"}
    if not hmac.compare_digest(row["code_hash"], _hash_code(email, code)):
        new_att = int(row["attempts"]) + 1
        if new_att >= MAX_OTP_ATTEMPTS:
            store._exec("UPDATE auth_codes SET attempts=?, used=1 WHERE id=?", (new_att, row["id"]))
        else:
            store._exec("UPDATE auth_codes SET attempts=? WHERE id=?", (new_att, row["id"]))
        _record_fail(ip, em_key)
        return {"ok": False, "error": "验证码无效或已过期"}
    store._exec("UPDATE auth_codes SET used=1 WHERE id=?", (row["id"],))
    _clear_fails(ip, em_key)
    acc = get_account(store)
    user = acc.get("username") or email
    return {"ok": True, "session": create_session(store, user), "username": user}
