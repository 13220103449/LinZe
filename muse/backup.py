"""Automatic daily SQLite snapshot & explicit full-migration backup (LZ-13).

Separates two clear backup modes per OWASP Secrets Management guidance:
- `db_only` (DEFAULT for scheduled snapshots): backs up `muse.db` + `skills/` ONLY.
  Never bundles `vault.key` or `config.json` into routine DB snapshots.
- `full_migration`: backs up `muse.db` + `skills/` + workspace `uploads/` & user files
  with a SHA-256 `manifest.json`; secrets (`vault.key`/`config.json`) included ONLY
  when explicitly opted in via `include_secrets=True`.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import zipfile
from datetime import datetime
from pathlib import Path


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def create_snapshot(store, cfg: dict, workspace: Path, prefix: str = "linze-auto-", *,
                    mode: str = "db_only", include_secrets: bool = False) -> dict:
    eff_mode = "full_migration" if mode == "full_migration" else "db_only"
    sdir = Path(cfg["data_dir"]) / "snapshots"
    sdir.mkdir(parents=True, exist_ok=True)
    fname = f"{prefix}{datetime.now():%Y%m%d-%H%M%S-%f}.zip"
    zpath = sdir / fname
    tmp_db = sdir / f".tmp-{secrets.token_hex(4)}.db"
    with store._lock:
        dst = sqlite3.connect(tmp_db)
        try:
            store.db.backup(dst)
        finally:
            dst.close()
    manifest_files: list[dict] = []
    try:
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(tmp_db, "muse.db")
            manifest_files.append({"arcname": "muse.db", "sha256": _sha256_file(tmp_db), "size": tmp_db.stat().st_size})
            # Routine db_only snapshots NEVER bundle vault.key or config.json!
            if eff_mode == "full_migration" and include_secrets:
                vkey = Path(cfg["data_dir"]) / "vault.key"
                if vkey.is_file():
                    zf.write(vkey, "vault.key")
                    manifest_files.append({"arcname": "vault.key", "sha256": _sha256_file(vkey), "size": vkey.stat().st_size})
                cpath = Path(cfg.get("_config_path") or (Path(__file__).resolve().parent.parent / "config.json"))
                if cpath.exists():
                    zf.write(cpath, "config.json")
                    manifest_files.append({"arcname": "config.json", "sha256": _sha256_file(cpath), "size": cpath.stat().st_size})
            skdir = workspace / "skills"
            if skdir.is_dir():
                for f in sorted(skdir.rglob("*")):
                    if f.is_file():
                        arc = "skills/" + str(f.relative_to(skdir))
                        zf.write(f, arc)
                        manifest_files.append({"arcname": arc, "sha256": _sha256_file(f), "size": f.stat().st_size})
            if eff_mode == "full_migration":
                ws_res = workspace.resolve()
                for sub in ("uploads", "notes", "reports"):
                    sub_dir = ws_res / sub
                    if not sub_dir.is_dir():
                        continue
                    for f in sorted(sub_dir.rglob("*")):
                        if f.is_file():
                            arc = f"{sub}/" + str(f.relative_to(sub_dir))
                            zf.write(f, arc)
                            manifest_files.append({"arcname": arc, "sha256": _sha256_file(f), "size": f.stat().st_size})
            manifest = {
                "mode": eff_mode,
                "includes_secrets": bool(eff_mode == "full_migration" and include_secrets),
                "created_at": datetime.now().isoformat(),
                "file_count": len(manifest_files),
                "files": manifest_files,
            }
            zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        try:
            os.chmod(zpath, 0o600)
        except OSError:
            pass
    finally:
        tmp_db.unlink(missing_ok=True)
    return {
        "file": fname,
        "path": str(zpath),
        "size": zpath.stat().st_size,
        "mode": eff_mode,
        "includes_secrets": bool(eff_mode == "full_migration" and include_secrets),
        "file_count": len(manifest_files),
    }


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
