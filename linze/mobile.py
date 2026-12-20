"""Separate loopback HTTP handler for an HTTPS reverse proxy."""
from . import uploads
import hashlib
import json
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

from .memory import now
from .mobile_auth import authenticate
from .session import Session
import threading
from .vault import protect
from .nodes import Fleet,route,expire


class EventConflict(ValueError):
    """The authenticated device already used this event for different input."""


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Devices:
    def __init__(self, db,desk=None,live=False):
        uploads.init(db)
        self.session=Session(db,desk)
        self.live=live
        self.slots=threading.BoundedSemaphore(12)
        self.db = db
        self.fleet = Fleet(db)
        self.frame = None
        with db.db() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS phones(id TEXT PRIMARY KEY,label TEXT,secret TEXT UNIQUE,expires REAL);
            CREATE TABLE IF NOT EXISTS pairing(slot INTEGER PRIMARY KEY,code TEXT,expires REAL);
            CREATE TABLE IF NOT EXISTS phonejobs(device TEXT,event TEXT,job TEXT UNIQUE,PRIMARY KEY(device,event));
            """)

    def share(self,scope,image=""):
        if scope!="private" or len(image)>2600000 or (image and not image.startswith("/9j/")):
            raise ValueError()
        with self.db.db() as c:
            c.execute("BEGIN IMMEDIATE")
            self.frame=(time.monotonic()+60,image) if image else None
        return {"ok":True}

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
        if path=="/workspace":
            with self.db.db() as c:
                authenticate(c,key)
            try:
                return self.session.call(key,data)
            except PermissionError as exc:
                raise ValueError("No active share") from exc
        if path=="/events":
            if not self.slots.acquire(blocking=False):
                raise ValueError()
            try:
                cursor=data.get("after",-1)
                if type(cursor) is not int or cursor< -1:
                    raise ValueError()
                deadline=time.monotonic()+20
                while True:
                    with self.db.db() as c:
                        authenticate(c,key)
                        seq=c.execute("SELECT coalesce(max(seq),0) FROM alerts").fetchone()[0]
                    if seq!=cursor or time.monotonic()>=deadline:
                        return {"seq":seq}
                    time.sleep(.6)
            finally:
                self.slots.release()
        if path=="/node":
            return self.fleet.call(key,data)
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
            if path == "/frame":
                frame,self.frame=self.frame,None
                return {"image":frame[1] if frame and frame[0]>time.monotonic() else ""}
            if path == "/control":
                job,op=data["job"],data["action"]
                transitions={"cancel":("cancelled",("queued","working","held","paused","waiting_node")),
                             "hold":("held",("queued",)), "release":("queued",("held",)),
                             "pause":("paused",("working",))}
                if op=="stop":
                    c.execute("""UPDATE jobs SET status='cancelled',result=NULL WHERE scope='private'
                        AND status IN ('queued','held','working','paused','waiting_node')""")
                    return {"ok":True}
                if op=="resume":
                    if not self.live or c.execute("SELECT halted FROM interlock").fetchone()[0]:
                        raise ValueError()
                    changed=c.execute("""UPDATE jobs SET status='queued',result=NULL,due=?
                        WHERE id=? AND scope='private' AND substr(goal,1,3)='任务 '
                        AND status IN ('paused','failed','interrupted')""",(now(),job))
                    if not changed.rowcount:
                        raise ValueError()
                    return {"ok":True}
                target,states=transitions[op]
                row=c.execute("SELECT goal,status FROM jobs WHERE id=? AND scope='private'",(job,)).fetchone()
                if not row or row["status"] not in states or (op=="pause" and not row["goal"].startswith("任务 ")):
                    raise ValueError()
                c.execute("UPDATE jobs SET status=?,result=NULL WHERE id=?",(target,job))
                return {"ok":True}
            if path == "/send":
                event = data["event"]
                if not isinstance(event,str) or not event.strip() or len(event)>80:
                    raise ValueError()
                if 'chunk' in data:
                    return uploads.stage(c,device[0],event,data)
                attachment='parts' in data
                goal = protect(data["text"].strip())
                if attachment:
                    if not goal or goal!=data['text'].strip():
                        raise ValueError()
                    goal="附件分析 · "+goal
                if not 0 < len(goal) <= 12000:
                    raise ValueError()
                old = c.execute("SELECT job,goal FROM phonejobs JOIN jobs ON job=jobs.id WHERE device=? AND event=?",
                                (device[0],event)).fetchone()
                if old:
                    receipt=c.execute("SELECT digest FROM receipts WHERE job=?",(old["job"],)).fetchone()
                    # Filenames are printable (no newlines). Questions may themselves
                    # contain the display delimiter, so only strip the last suffix.
                    original = old["goal"].rpartition("\n📎 ")[0] if receipt else old["goal"]
                    if (bool(receipt) != attachment or original != goal or
                            (receipt and receipt[0] != data.get("digest"))):
                        raise EventConflict()
                    c.execute("DELETE FROM pieces WHERE owner=? AND event=?",(device[0],event))
                    return {"job":old["job"]}
                job = uuid4().hex
                if attachment:
                    payload=uploads.prepare(c,device[0],event,data,job if data["text"].strip().startswith("留存 ") else None)
                    names="、".join(d["name"] for d in json.loads(payload)[0])
                    goal+="\n📎 "+names
                    c.execute("INSERT INTO inputs VALUES(?,?,?)",(job,payload,time.time()))
                    c.execute("INSERT INTO receipts VALUES(?,?)",(job,data["digest"]))
                    c.execute("DELETE FROM pieces WHERE owner=? AND event=?",(device[0],event))
                c.execute("INSERT INTO phonejobs VALUES(?,?,?)",(device[0],event,job))
                c.execute("INSERT INTO jobs VALUES(?,?,?,'queued',NULL,?,?)",(job,"private",goal,now(),now()))
                c.execute("INSERT INTO policy VALUES(?,'balanced')",(job,))
                answer=None if attachment else uploads.reference(c,device[0],job,goal)
                if answer is not None:
                    from .nodes import finish
                    finish(c,job,"recalled",answer)
                else:
                    route(c,job,goal)
                return {"job":job}
            if path == "/history":
                if "voiceJob" in data:
                    job=data["voiceJob"]
                    row=c.execute("""SELECT status,result,goal FROM jobs JOIN phonejobs ON id=job
                        WHERE device=? AND job=? AND scope='private'""",(device[0],job)).fetchone()
                    if not row:
                        raise PermissionError()
                    answer=json.loads(row[1] or "{}").get("answer") or ""
                    return {"messages":[dict(id=job,status=row[0],text=row[2],answer=answer[:16000])]}
                expire(c)
                rows = c.execute("""SELECT id,goal,status,result FROM jobs WHERE scope='private'
                                    ORDER BY ts DESC, rowid DESC LIMIT 30""").fetchall()
                events=c.execute("SELECT payload FROM log WHERE scope='private' AND kind='progress' ORDER BY seq DESC LIMIT 50")
                progress={}
                for event in events:
                    item=json.loads(event[0])
                    progress.setdefault(item.get("job"),str(item.get("role"))+" · "+str(item.get("stage")))
                pending=[dict(r) for r in c.execute("""SELECT id,name,value FROM suggestions
                    WHERE state='pending' ORDER BY seen DESC,ts DESC LIMIT 12""")]
                return {"attachments":1,"modelOnline":bool(self.live),"resume":bool(self.live),"alertSeq":c.execute("SELECT coalesce(max(seq),0) FROM alerts").fetchone()[0],"pending":pending,"controls":True,"messages":[dict(id=r["id"],progress=progress.get(r["id"],""),text=r["goal"],status=r["status"],
                    answer=(json.loads(r["result"]).get("answer") or "")[:16000] if r["result"] else "")
                    for r in rows[::-1]]}
            raise ValueError()


def mobile_server(devices, port):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def do_POST(self):
            if self.headers.get("Origin") or self.path not in ("/pair","/send","/history","/control","/frame","/node","/events","/workspace"):
                return self.send_error(403)
            try:
                self.connection.settimeout(10)
                size = int(self.headers["Content-Length"])
                if not 0 < size <= (530000 if self.path=="/send" else 80000):
                    raise ValueError()
                auth = self.headers.get("Authorization","")
                if size>80000:
                    with devices.db.db() as c:
                        authenticate(c,auth.removeprefix("Bearer "))
                result = devices.call(self.path,auth.removeprefix("Bearer ") if auth.startswith("Bearer ") else "",
                                      json.loads(self.rfile.read(size)))
            except EventConflict:
                return self.send_error(409, "Event conflicts with an earlier request")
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
