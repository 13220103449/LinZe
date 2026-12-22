"""Zero-dependency encrypted credential vault (Encrypt-then-MAC: SHA-256-CTR + HMAC-SHA256).

Secrets are encrypted at rest with a random 32-byte master key stored in `<data_dir>/vault.key` (chmod 600)
or overridden via the `MUSE_VAULT_KEY` environment variable.
Plaintext secrets NEVER enter the chat messages table or LLM prompt.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS vault_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    category TEXT DEFAULT 'password',   -- password | api_key | token | other
    username TEXT DEFAULT '',
    secret_enc TEXT NOT NULL,
    note TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def init_schema(store) -> None:
    with store._lock:
        store.db.executescript(SCHEMA)
        store.db.commit()


def _master_key(data_dir: str | Path) -> bytes:
    env = os.environ.get("MUSE_VAULT_KEY", "").strip()
    if env:
        return hashlib.sha256(env.encode("utf-8")).digest()
    kpath = Path(data_dir) / "vault.key"
    kpath.parent.mkdir(parents=True, exist_ok=True)
    if not kpath.is_file():
        key = secrets.token_bytes(32)
        kpath.write_bytes(key)
        try:
            os.chmod(kpath, 0o600)
        except OSError:
            pass
        return key
    raw = kpath.read_bytes()
    if len(raw) != 32:
        return hashlib.sha256(raw).digest()
    return raw


def _subkeys(master: bytes) -> tuple[bytes, bytes]:
    enc_k = hmac.new(master, b"linze-vault-enc-v1", hashlib.sha256).digest()
    mac_k = hmac.new(master, b"linze-vault-mac-v1", hashlib.sha256).digest()
    return enc_k, mac_k


def _keystream(enc_k: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    ctr = 0
    while len(out) < length:
        out.extend(hashlib.sha256(enc_k + nonce + ctr.to_bytes(8, "big")).digest())
        ctr += 1
    return bytes(out[:length])


def encrypt_secret(plaintext: str, data_dir: str | Path) -> str:
    enc_k, mac_k = _subkeys(_master_key(data_dir))
    nonce = secrets.token_bytes(16)
    pt = (plaintext or "").encode("utf-8")
    ks = _keystream(enc_k, nonce, len(pt))
    ct = bytes(a ^ b for a, b in zip(pt, ks))
    tag = hmac.new(mac_k, nonce + ct, hashlib.sha256).digest()
    return "v1$" + base64.urlsafe_b64encode(nonce + tag + ct).decode("ascii")


def decrypt_secret(blob: str, data_dir: str | Path) -> str:
    if not blob or not blob.startswith("v1$"):
        raise ValueError("不支持的密文格式")
    raw = base64.urlsafe_b64decode(blob[3:].encode("ascii"))
    if len(raw) < 48:
        raise ValueError("密文已损坏")
    nonce, tag, ct = raw[:16], raw[16:48], raw[48:]
    enc_k, mac_k = _subkeys(_master_key(data_dir))
    expected = hmac.new(mac_k, nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise ValueError("密钥不匹配或密文被篡改")
    ks = _keystream(enc_k, nonce, len(ct))
    return bytes(a ^ b for a, b in zip(ct, ks)).decode("utf-8")


def add_item(store, data_dir: str | Path, name: str, secret_value: str,
             category: str = "password", username: str = "", note: str = "") -> dict:
    init_schema(store)
    name = (name or "").strip()
    if not name:
        return {"ok": False, "error": "名称不能为空"}
    if not secret_value:
        return {"ok": False, "error": "密码或密钥不能为空"}
    cat = category if category in ("password", "api_key", "token", "other") else "other"
    enc = encrypt_secret(secret_value, data_dir)
    now = _now()
    cur = store._exec(
        "INSERT INTO vault_items(name, category, username, secret_enc, note, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (name, cat, (username or "").strip(), enc, (note or "").strip(), now, now),
    )
    return {"ok": True, "id": cur.lastrowid, "name": name, "category": cat, "username": (username or "").strip()}


def list_items(store) -> list[dict]:
    """Return metadata ONLY — never exposes plaintext secrets."""
    init_schema(store)
    rows = store._all(
        "SELECT id, name, category, username, note, created_at, updated_at "
        "FROM vault_items ORDER BY updated_at DESC, id DESC"
    )
    for r in rows:
        r["masked"] = "••••••••"
    return rows


def reveal_item(store, data_dir: str | Path, item_id: int) -> dict:
    init_schema(store)
    row = store._one("SELECT id, name, category, username, secret_enc FROM vault_items WHERE id=?", (item_id,))
    if not row:
        return {"ok": False, "error": "凭据不存在"}
    try:
        secret = decrypt_secret(row["secret_enc"], data_dir)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "id": row["id"], "name": row["name"], "username": row["username"], "secret": secret}


def delete_item(store, item_id: int) -> bool:
    init_schema(store)
    return store._exec("DELETE FROM vault_items WHERE id=?", (item_id,)).rowcount > 0
