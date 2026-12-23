"""Automatic daily SQLite snapshot backup with rotation (commercial-grade safety net)."""
from __future__ import annotations

import os
import secrets
import sqlite3
import zipfile
from datetime import datetime
from pathlib import Path


def create_snapshot(store, cfg: dict, workspace: Path, prefix: str = "linze-auto-") -> dict:
    sdir = Path(cfg["data_dir"]) / "snapshots"
    sdir.mkdir(parents=True, exist_ok=True)
    fname = f"{prefix}{datetime.now():%Y%m%d-%H%M%S-%f}.zip"
    zpath = sdir / fname
    tmp_db = sdir / f".tmp-{secrets.token_hex(4)}.db"
    with store._lock:
        dst = sqlite3.connect(tmp_db)
        store.db.backup(dst)
        dst.close()
    try:
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(tmp_db, "muse.db")
            vkey = Path(cfg["data_dir"]) / "vault.key"
            if vkey.is_file():
                zf.write(vkey, "vault.key")
            cpath = Path(cfg.get("_config_path") or (Path(__file__).resolve().parent.parent / "config.json"))
            if cpath.exists():
                zf.write(cpath, "config.json")
            skdir = workspace / "skills"
            if skdir.is_dir():
                for f in skdir.rglob("*"):
                    if f.is_file():
                        zf.write(f, "skills/" + str(f.relative_to(skdir)))
        try:
            os.chmod(zpath, 0o600)
        except OSError:
            pass
    finally:
        tmp_db.unlink(missing_ok=True)
    return {"file": fname, "path": str(zpath), "size": zpath.stat().st_size}


def rotate_snapshots(data_dir: str | Path, keep: int = 14) -> int:
    sdir = Path(data_dir) / "snapshots"
    if not sdir.is_dir():
        return 0
    files = sorted(sdir.glob("linze-auto-*.zip"), reverse=True)
    removed = 0
    for f in files[keep:]:
        try:
            f.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def maybe_daily_backup(store, cfg: dict, workspace: Path, now: datetime | None = None, keep: int = 14) -> dict | None:
    now = now or datetime.now()
    day = now.strftime("%Y-%m-%d")
    if store.get_setting("last_auto_backup_day") == day:
        return None
    snap = create_snapshot(store, cfg, workspace, prefix="linze-auto-")
    rotate_snapshots(cfg["data_dir"], keep=keep)
    store.set_setting("last_auto_backup_day", day)
    return snap
