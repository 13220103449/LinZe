"""Only explicitly imported files enter this personal archive."""
import argparse
import base64
import hashlib
import http.client
import json
import os
import sqlite3
import time
import uuid
from urllib.parse import urlencode
from pathlib import Path

BLOCK = 4 * 1024**2


def request(action, output=None, **params):
    token = os.getenv("AI_DRIVE_TOKEN")
    if not token:
        raise ValueError("未配置 AI_DRIVE_TOKEN")
    conn = http.client.HTTPSConnection(os.environ["AI_DRIVE_HOST"], timeout=90)
    try:
        endpoint = "/index.php?plugin/aiDrive/api"
        headers = {"Authorization": "Bearer " + token}
        payload = dict(action=action, space="personal", **params)
        if action == "download":
            conn.request("GET", endpoint + "&" + urlencode(payload), headers=headers)
        else:
            headers["Content-Type"] = "application/json"
            conn.request("POST", endpoint, json.dumps(payload).encode(), headers)
        response = conn.getresponse()
        if not 200 <= response.status < 300:
            raise OSError("HTTP " + str(response.status))
        if action == "download":
            return stream(response, output)
        result = json.loads(response.read(BLOCK))
        if result.get("code") is not True:
            raise ValueError("网盘未确认操作")
        return result.get("data")
    finally:
        conn.close()


def stream(source, output=None):
    digest = hashlib.sha256()
    while chunk := source.read(BLOCK):
        digest.update(chunk)
        if output:
            output.write(chunk)
    return digest.hexdigest()


class Archive:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.root / "catalog.db")
        self.db.row_factory = sqlite3.Row
        self.db.execute("""CREATE TABLE IF NOT EXISTS items(
            id TEXT PRIMARY KEY,name TEXT,size INTEGER,digest TEXT,
            touched REAL,remote TEXT,pinned INTEGER)""")

    def add(self, path, pinned=False):
        path = Path(path)
        if not path.is_file() or path.is_symlink():
            raise ValueError("需要普通文件")
        key = uuid.uuid4().hex
        local = self.root / key
        try:
            with path.open("rb") as src, local.open("xb") as dst:
                digest = stream(src, dst)
            with self.db:
                self.db.execute("INSERT INTO items VALUES(?,?,?,?,?,NULL,?)",
                                (key, path.name, local.stat().st_size, digest, time.time(), pinned))
        except Exception:
            local.unlink(missing_ok=True)
            raise
        return key

    def pending(self):
        return self.db.execute("""SELECT id,name,size,CASE WHEN size>=? THEN '大文件' ELSE '低频' END AS reason
            FROM items WHERE remote IS NULL AND pinned=0 AND (size>=? OR touched<=?)""",
            (32*1024**2,32*1024**2,time.time()-30*86400)).fetchall()

    def sync(self):
        rows = self.db.execute("SELECT * FROM items WHERE remote IS NULL AND pinned=0 AND (size>=? OR touched<=?)",
                               (32*1024**2, time.time()-30*86400)).fetchall()
        if not rows:
            return 0
        request("whoami")
        request("capabilities")
        folder = "/我的文档"
        for r in rows:
            key = r["id"]
            local = self.root / key
            name = "LinZe-" + key + ".bin"
            remote = folder + "/" + name
            total = max(1, (r["size"] + BLOCK - 1)//BLOCK)
            upload = uuid.uuid4().hex
            with local.open("rb") as src:
                for i in range(total):
                    request("uploadChunk", path=folder, name=name, uploadID=upload,
                            index=i, total=total, content=base64.b64encode(src.read(BLOCK)).decode())
            info = request("stat", path=remote)
            if int(info["size"]) != r["size"] or request("download", path=remote) != r["digest"]:
                raise ValueError("网盘校验失败")
            with self.db:
                self.db.execute("UPDATE items SET remote=? WHERE id=?", (remote,key))
            local.unlink(missing_ok=True)
        return len(rows)

    def get(self, key, target):
        r = self.db.execute("SELECT * FROM items WHERE id=?", (key,)).fetchone()
        if not r:
            raise ValueError("未知编号")
        with Path(target).open("xb") as dst:
            try:
                if r["remote"]:
                    request("whoami")
                    request("capabilities")
                    digest = request("download", path=r["remote"], output=dst)
                else:
                    with (self.root / key).open("rb") as src:
                        digest = stream(src, dst)
                if digest != r["digest"]:
                    raise ValueError("取回校验失败")
                dst.flush()
            except Exception:
                dst.close()
                Path(target).unlink(missing_ok=True)
                raise
        with self.db:
            self.db.execute("UPDATE items SET touched=? WHERE id=?", (time.time(),key))


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    add = sub.add_parser("add")
    add.add_argument("path")
    add.add_argument("--pin",action="store_true")
    sub.add_parser("list")
    sub.add_parser("preview")
    sub.add_parser("sync")
    get = sub.add_parser("get")
    get.add_argument("key")
    get.add_argument("target")
    args = parser.parse_args()
    a = Archive(Path.home()/".linze-drive")
    if args.action == "preview":
        for row in a.pending():
            print(json.dumps(dict(row),ensure_ascii=False))
    elif args.action == "list":
        for row in a.db.execute("SELECT * FROM items"):
            print(json.dumps(dict(row),ensure_ascii=False))
    elif args.action == "get":
        a.get(args.key,args.target)
    else:
        if args.action == "add":
            print(a.add(args.path,args.pin))
        print("归档数量", a.sync())


def periodic(stop, ledger):
    archive = Archive(Path.home()/".linze-drive")
    try:
        while not stop.is_set():
            try:
                count = archive.sync()
                if count:
                    ledger.log("private", "archive", {"count": count})
            except Exception as exc:
                ledger.log("private", "archive_error", {"error": type(exc).__name__})
            stop.wait(21600)
    finally:
        archive.db.close()
