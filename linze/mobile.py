"""Separate loopback HTTP handler for an HTTPS reverse proxy."""
import hashlib
import json
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

from .memory import now


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Devices:
    def __init__(self, db):
        self.db = db
        with db.db() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS phones(id TEXT PRIMARY KEY,label TEXT,secret TEXT UNIQUE,expires REAL);
            CREATE TABLE IF NOT EXISTS pairing(slot INTEGER PRIMARY KEY,code TEXT,expires REAL);
            CREATE TABLE IF NOT EXISTS phonejobs(device TEXT,event TEXT,job TEXT UNIQUE,PRIMARY KEY(device,event));
            """)

    def invite(self, scope):
        if scope != "private":
            raise ValueError()
        code = secrets.token_hex(12)
        with self.db.db() as c:
            c.execute("INSERT OR REPLACE INTO pairing VALUES(1,?,?)",(digest(code),time.time()+300))
        return code

    def manage(self, scope, revoke=None):
        if scope != "private":
            raise ValueError()
        with self.db.db() as c:
            if revoke:
                c.execute("DELETE FROM phones WHERE id=?", (revoke,))
            return [dict(r) for r in c.execute("SELECT id,label FROM phones WHERE expires>?",(time.time(),))]

    def call(self, path, key, data):
        with self.db.db() as c:
            c.execute("BEGIN IMMEDIATE")
            if path == "/pair":
                if not c.execute("DELETE FROM pairing WHERE code=? AND expires>?",
                                 (digest(data["code"]),time.time())).rowcount:
                    raise PermissionError()
                secret = secrets.token_urlsafe(32)
                c.execute("INSERT INTO phones VALUES(?,?,?,?)",
                          (uuid4().hex,data["label"][:60],digest(secret),time.time()+90*86400))
                return {"token":secret}
            device = c.execute("SELECT id FROM phones WHERE secret=? AND expires>?",
                               (digest(key),time.time())).fetchone()
            if not device:
                raise PermissionError()
            if path == "/send":
                event = data["event"]
                goal = data["text"].strip()
                if not 0 < len(event) <= 80 or not 0 < len(goal) <= 12000:
                    raise ValueError()
                old = c.execute("SELECT job,goal FROM phonejobs JOIN jobs ON job=jobs.id WHERE device=? AND event=?",
                                (device[0],event)).fetchone()
                if old:
                    if old["goal"] != goal:
                        raise ValueError()
                    return {"job":old["job"]}
                job = uuid4().hex
                c.execute("INSERT INTO phonejobs VALUES(?,?,?)",(device[0],event,job))
                c.execute("INSERT INTO jobs VALUES(?,?,?,'queued',NULL,?,?)",(job,"private",goal,now(),now()))
                c.execute("INSERT INTO policy VALUES(?,'balanced')",(job,))
                return {"job":job}
            if path == "/history":
                rows = c.execute("""SELECT goal,status,result FROM jobs WHERE scope='private'
                                    ORDER BY ts DESC, rowid DESC LIMIT 30""").fetchall()
                return {"messages":[dict(text=r["goal"],status=r["status"],
                    answer=(json.loads(r["result"]).get("answer") or "")[:16000] if r["result"] else "")
                    for r in rows[::-1]]}
            raise ValueError()


def mobile_server(devices, port):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def do_POST(self):
            if self.headers.get("Origin") or self.path not in ("/pair","/send","/history"):
                return self.send_error(403)
            try:
                self.connection.settimeout(10)
                size = int(self.headers["Content-Length"])
                if not 0 < size <= 80000:
                    raise ValueError()
                auth = self.headers.get("Authorization","")
                result = devices.call(self.path,auth.removeprefix("Bearer ") if auth.startswith("Bearer ") else "",
                                      json.loads(self.rfile.read(size)))
            except PermissionError:
                return self.send_error(401)
            except Exception:
                return self.send_error(400)
            raw = json.dumps(result,ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type","application/json")
            self.send_header("Cache-Control","no-store")
            self.send_header("Content-Length",str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    return ThreadingHTTPServer(("127.0.0.1",port),Handler)
