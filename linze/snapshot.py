"""Offline owner-only SQLite snapshots. No network, external files or model keys."""
import argparse
from contextlib import closing, ExitStack
import hashlib
import json
from pathlib import Path
import sqlite3
import shutil

MAIN = "local.sqlite"
LIFE = MAIN+".life.sqlite"


def digest(path):
    stamp = hashlib.sha256()
    with path.open("rb") as src:
        for block in iter(lambda: src.read(1024*1024), b""):
            stamp.update(block)
    return stamp.hexdigest()


def check(path):
    if path.is_symlink() or not path.is_file() or not path.stat().st_size:
        raise ValueError("Missing snapshot file")
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        required = {"jobs","facts","log","interlock"} if path.name==MAIN else {"life_sources","life_entries","life_heads"}
        if not required.issubset({r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}):
            raise ValueError("Unexpected database schema")
        if db.execute("PRAGMA integrity_check").fetchall()!=[("ok",)] or db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Database integrity check failed")


def verify(folder):
    manifest = folder/"snapshot.json"
    if manifest.is_symlink() or manifest.stat().st_size>4096:
        raise ValueError("Invalid manifest")
    meta = json.loads(manifest.read_text(encoding="utf8"))
    files = meta["files"]
    if meta["version"]!=1 or set(files) not in ({MAIN},{MAIN,LIFE}):
        raise ValueError("Unsupported snapshot")
    for name,expected in files.items():
        path = folder/name
        if path.is_symlink() or digest(path)!=expected:
            raise ValueError("Snapshot hash mismatch")
        check(path)
    return files


def create(source, target):
    names = [MAIN]
    if (source/LIFE).exists():
        names.append(LIFE)
    if (source/LIFE).is_symlink() or any((source/name).is_symlink() or not (source/name).is_file() for name in names):
        raise ValueError("Missing or linked database")
    target.mkdir(mode=0o700)
    try:
        with ExitStack() as stack:
            # Keep a writer lock on both sources while separate readers copy them.
            for name in names:
                lock = stack.enter_context(closing(sqlite3.connect((source/name).resolve().as_uri()+"?mode=rw",uri=True)))
                lock.execute("BEGIN IMMEDIATE")
            for name in names:
                with closing(sqlite3.connect((source/name).resolve().as_uri()+"?mode=ro",uri=True)) as src, \
                     closing(sqlite3.connect(target/name)) as dest:
                    src.backup(dest)
                    dest.execute("PRAGMA journal_mode=DELETE")
        meta = dict(version=1,files={n:digest(target/n) for n in names})
        (target/"snapshot.json").write_text(json.dumps(meta),encoding="utf8")
        return verify(target)
    except Exception:
        shutil.rmtree(target)
        raise


def restore(source, target):
    files = verify(source)
    target.mkdir(mode=0o700)
    try:
        for name,expected in files.items():
            shutil.copyfile(source/name,target/name)
            if digest(target/name)!=expected:
                raise ValueError("Restored file differs")
        with closing(sqlite3.connect(target/MAIN)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("UPDATE interlock SET halted=1")
            db.execute("""UPDATE jobs SET status='interrupted',result=NULL
                WHERE status IN ('queued','working','waiting_node','dispatched')""")
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "schedules" in tables:
                db.execute("UPDATE schedules SET active=0")
            if "focus" in tables:
                for scope,profile in db.execute("SELECT scope,profile FROM focus").fetchall():
                    paused = dict(json.loads(profile),enabled=False,auto=False)
                    db.execute("UPDATE focus SET profile=? WHERE scope=?",(json.dumps(paused),scope))
            for name in ("phones","pairing","nodes","invites","shared_files","shared_reads","wakes","dispatch"):
                if name in tables:
                    db.execute("DELETE FROM "+name)
        for name in files:
            check(target/name)
        return files
    except Exception:
        shutil.rmtree(target)
        raise


def main():
    parser = argparse.ArgumentParser(description="林泽本地备份。请先停服，仅使用可信且受保护的目录。")
    parser.add_argument("action",choices=("create","verify","restore"))
    parser.add_argument("source",type=Path)
    parser.add_argument("target",nargs="?",type=Path)
    args = parser.parse_args()
    if (args.action=="verify") != (args.target is None):
        parser.error("创建和恢复需要指定全新目录，验证只需指定备份目录。")
    try:
        files = verify(args.source) if args.action=="verify" else (
            create if args.action=="create" else restore)(args.source,args.target)
    except (OSError,sqlite3.Error,ValueError,KeyError,TypeError):
        parser.error("操作失败。请检查目录、写入权限、数据库状态和备份完整性。")
    print("已校验",len(files),"个数据库。备份为明文，不含模型密钥文件及外部附件。")
    if args.action=="restore":
        print("已恢复到新目录。全局暂停，原设备需重新配对。请核对待办、定时计划和外部回执。")
