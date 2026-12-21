"""Separate loopback HTTP handler for an HTTPS reverse proxy."""
from . import uploads,conversations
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
        conversations.init(db)
        uploads.init(db)
        self.session=Session(db,desk)
        self.live=live
        self.slots=threading.BoundedSemaphore(12)
        self.db = db
        self.fleet = Fleet(db)
        self.frame = None
        self.admin_lock = threading.Lock()
        self.admins = set()
        self.browser_code = self.browser_session = None
        self.settings = None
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

    def manage(self, scope, revoke=None, grant=None, allow=False):
        if scope != "private":
            raise ValueError()
        with self.admin_lock, self.db.db() as c:
            if revoke:
                self.admins.discard(revoke)
                c.execute("DELETE FROM shared_files WHERE job IN (SELECT job FROM library WHERE owner=?)",(revoke,))
                c.execute("DELETE FROM phones WHERE id=?", (revoke,))
            if grant:
                (self.admins.add if allow is True else self.admins.discard)(grant)
            return [dict(r,models=r["id"] in self.admins) for r in c.execute("SELECT id,label FROM phones WHERE expires>?",(time.time(),))]

    def model_access(self, scope, enable):
        if scope!="private" or type(enable) is not bool:
            raise PermissionError()
        with self.admin_lock:
            self.browser_session = self.browser_code = None
            if not enable:
                return {}
            code = secrets.token_hex(16)
            self.browser_code = digest(code), time.monotonic()+300
            return {"code":code}

    def browser_models(self, key, data):
        with self.admin_lock:
            unlock = data.get("op")=="unlock"
            grant = self.browser_code if unlock else self.browser_session
            if not grant or time.monotonic()>=grant[1] or not secrets.compare_digest(grant[0],digest(key)):
                raise PermissionError()
            if unlock:
                self.browser_code = None
                session = secrets.token_urlsafe(32)
                self.browser_session = digest(session), time.monotonic()+600
                return {"session":session}
            if data.get("op")=="logout":
                self.browser_session = None
                return {}
            return self.settings.call("private",**data)

    def call(self, path, key, data):
        if path=="/models":
            with self.admin_lock:
                with self.db.db() as c:
                    device=authenticate(c,key)
                    if device not in self.admins or not self.settings:
                        raise ValueError()
                return self.settings.call("private",**data)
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
                if data["action"]=="pinChat":
                    return conversations.pin(c,"private",data["chat"],data["pinned"])
                if data["action"]=="chat":
                    return conversations.save(c,"private",data["title"],data.get("chat",""))
                job,op=data["job"],data["action"]
                if op in ("shareFile","unshareFile"):
                    return conversations.share(c,device[0],job,op=="shareFile")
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
                chat=data.get("chat","")
                conversations.validate(c,"private",chat)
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
                    if (conversations.current(c,old["job"])!=chat or bool(receipt) != attachment or original != goal or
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
                conversations.attach(c,"private",chat,job)
                if not attachment:
                    from . import bots
                    bots.bind(c,"private",job,goal)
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
                from .runtime import history_page
                rows, more = history_page(c,"private",data.get("before"),30,data.get("chat",""))
                library={r[0]:bool(r[1]) for r in c.execute("""SELECT l.job,s.job FROM library l
                    LEFT JOIN shared_files s ON s.job=l.job AND s.expires>?
                    WHERE l.owner=? AND l.job IN ("""+",".join("?" for _ in rows)+")",
                    (time.time(),device[0],*(r["id"] for r in rows)))}
                events=c.execute("SELECT payload FROM log WHERE scope='private' AND kind='progress' ORDER BY seq DESC LIMIT 50")
                progress={}
                for event in events:
                    item=json.loads(event[0])
                    progress.setdefault(item.get("job"),str(item.get("role"))+" · "+str(item.get("stage")))
                pending=[dict(r) for r in c.execute("""SELECT id,name,value FROM suggestions
                    WHERE state='pending' ORDER BY seen DESC,ts DESC LIMIT 12""")]
                return {"older":more,"chats":conversations.listing(c,"private"),"attachments":1,"modelOnline":bool(self.live),"resume":bool(self.live),"alertSeq":c.execute("SELECT coalesce(max(seq),0) FROM alerts").fetchone()[0],"pending":pending,"controls":True,"messages":[dict(id=r["id"],fileShared=library.get(r["id"]),progress=progress.get(r["id"],""),text=r["goal"],status=r["status"],
                    answer=(json.loads(r["result"]).get("answer") or "")[:16000] if r["result"] else "")
                    for r in rows[::-1]]}
            raise ValueError()


def mobile_server(devices, port):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def do_GET(self):
            if self.path!="/models":
                return self.send_error(404)
            from .settings import browser_page
            body = browser_page().encode()
            self.send_response(200)
            self.send_header("Content-Type","text/html; charset=utf-8")
            self.send_header("Cache-Control","no-store")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("Content-Security-Policy","default-src 'none'; connect-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            origin=self.headers.get("Origin")
            browser=self.path=="/models" and origin and origin=="https://"+self.headers.get("Host","")
            if (origin and not browser) or self.path not in ("/pair","/models","/send","/history","/control","/frame","/node","/events","/workspace"):
                return self.send_error(403)
            try:
                self.connection.settimeout(10)
                size = int(self.headers["Content-Length"])
                if size <= 0 or self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length")) != 1:
                    raise ValueError()
                if size > (530000 if self.path=="/send" else 80000):
                    # Drain ordinary proxy-buffered uploads before closing the socket.
                    # Never allocate by declared size or wait for an unbounded sender.
                    self.close_connection = True
                    if size <= 1048576 and not self.headers.get("Expect"):
                        deadline = time.monotonic() + 2
                        try:
                            while size and (remaining := deadline - time.monotonic()) > 0:
                                self.connection.settimeout(remaining)
                                chunk = self.rfile.read1(min(size, 32768))
                                if not chunk:
                                    break
                                size -= len(chunk)
                        except OSError:
                            pass
                        finally:
                            self.connection.settimeout(10)
                    return self.send_error(413)
                auth = self.headers.get("Authorization","")
                if size>80000:
                    with devices.db.db() as c:
                        authenticate(c,auth.removeprefix("Bearer "))
                key = auth.removeprefix("Bearer ") if auth.startswith("Bearer ") else ""
                body = json.loads(self.rfile.read(size))
                result = devices.browser_models(key,body) if browser else devices.call(self.path,key,body)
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
