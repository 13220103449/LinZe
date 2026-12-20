"""Explicitly paired, pull-only device sessions. No shell or remote paths."""
import argparse
import getpass
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler

from .memory import now
from . import planner,segments
from .provider import NoRedirect

ACTIONS = ("状态", "保存草稿", "打开计算器", "协作", segments.ACTION)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def finish(c, job, status, text):
    c.execute("UPDATE jobs SET status=?,result=? WHERE id=?",
              (status,json.dumps(dict(answer=text),ensure_ascii=False),job))


def expire(c):
    ts=time.time()
    for entry in c.execute("""SELECT d.job FROM dispatch d JOIN jobs j ON j.id=d.job
         JOIN movable m ON m.job=d.job WHERE j.status='dispatched' AND d.action=? AND d.until<=?""",
         (segments.ACTION,ts)).fetchall():
        c.execute("UPDATE segments SET lease=NULL WHERE job=?",(entry[0],))
        c.execute("UPDATE dispatch SET until=? WHERE job=?",(ts+900,entry[0]))
        c.execute("UPDATE jobs SET status='waiting_node' WHERE id=?",(entry[0],))
    for row in c.execute("""SELECT j.id,j.status FROM jobs j JOIN dispatch d ON j.id=d.job
          WHERE j.status IN ('waiting_node','dispatched') AND d.until<=?""",(time.time(),)).fetchall():
        if row[1]=="dispatched":
            finish(c,row[0],"uncertain","设备未回执，请在目标电脑核实。不会自动重发。")
        else:
            finish(c,row[0],"expired","等待设备超时，未执行。")


def route(c,job,goal):
    if goal in planner.COMMANDS or goal.startswith(("每天 ","定时 ","取消计划 ")):
        try:
            answer=planner.command(c,goal,planner.datetime.now(planner.CN))
        except (ValueError,OverflowError,IndexError):
            return finish(c,job,"rejected","示例：每天 08:00 提醒 查看简报，或定时 0 8 * * 1-5 任务 整理工作重点")
        return finish(c,job,"recalled",answer)
    if goal.startswith("追加 "):
        match=re.fullmatch(r"追加 ([0-9a-f]{8,32}) (.+)",goal,re.S)
        if not match:
            return finish(c,job,"rejected","格式：追加 任务编号 补充内容")
        rows=c.execute("""SELECT id,status,goal FROM jobs WHERE scope='private'
                          AND substr(goal,1,3)='任务 ' AND id LIKE ? LIMIT 2""",(match[1]+"%",)).fetchall()
        if len(rows)!=1:
            return finish(c,job,"rejected","找不到唯一的团队任务。")
        target,status,original=rows[0]
        from .conversations import current
        if current(c,target)!=current(c,job):
            return finish(c,job,"rejected","请切换到原会话再追加。")
        if status not in ("queued","working","paused","interrupted","held"):
            return finish(c,job,"rejected","该任务无法追加，请检查状态。")
        note=match[2].strip()
        if not note or len(original)+len(note)>11990:
            return finish(c,job,"rejected","补充内容为空或过长。")
        size=c.execute("SELECT coalesce(sum(length(note)+5),0) FROM amendments WHERE job=?",(target,)).fetchone()[0]
        if size+len(original)+len(note)+5>12000:
            return finish(c,job,"rejected","任务已达长度上限。")
        c.execute("INSERT OR IGNORE INTO amendments VALUES(?,?,?)",(target,note,job))
        return finish(c,job,"recalled","已收录，重复内容仅保留一次。")
    if goal!="我的设备" and not goal.startswith("设备 "):
        return
    expire(c)
    if goal=="我的设备":
        rows=c.execute("SELECT name,seen,caps FROM nodes WHERE expires>?",(time.time(),))
        lines=[f"{name} · {'在线' if time.time()-seen<40 else '离线'} · {caps}" for name,seen,caps in rows]
        return finish(c,job,"recalled","\n".join(lines) or "暂无设备")
    from .limits import blocked
    parts=goal.split(maxsplit=3)
    if len(parts)<3 or blocked(goal):
        return finish(c,job,"rejected","请检查设备指令和敏感信息。")
    name,action=parts[1:3]
    text=parts[3] if len(parts)==4 else ""
    if name=="自动":
        if action not in ACTIONS:
            return finish(c,job,"rejected","无法识别动作")
        node=c.execute("""SELECT n.id,n.caps FROM nodes n WHERE n.expires>? AND n.seen>?
          AND instr(' '||n.caps||' ',?)>0 ORDER BY
          (SELECT count(*) FROM dispatch d JOIN jobs j ON j.id=d.job WHERE d.node=n.id
          AND j.status IN ('waiting_node','dispatched')),n.seen DESC,n.name LIMIT 1""",
          (time.time(),time.time()-40," "+action+" ")).fetchone()
    else:
        node=c.execute("SELECT id,caps FROM nodes WHERE name=? AND expires>?",(name,time.time())).fetchone()
    if (not node or action not in node[1].split() or (action in ("保存草稿","协作",segments.ACTION))!=bool(text)
            or c.execute("SELECT halted FROM interlock").fetchone()[0]):
        return finish(c,job,"rejected","设备未配对、动作未授权、参数错误或全局暂停。")
    c.execute("INSERT INTO dispatch VALUES(?,?,?,?,?)",(job,node[0],action,text,time.time()+900))
    if action==segments.ACTION:
        segments.create(c,job,text)
    if name=="自动":
        c.execute("INSERT INTO movable VALUES(?)",(job,))
    c.execute("UPDATE jobs SET status='waiting_node' WHERE id=?",(job,))


class Fleet:
    def __init__(self,db):
        self.db=db
        with db.db() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS segments(job TEXT,pos INTEGER,body TEXT,lease TEXT,output TEXT,
              PRIMARY KEY(job,pos));
            CREATE TABLE IF NOT EXISTS movable(job TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS wakes(job TEXT PRIMARY KEY,node TEXT,stamp REAL,state TEXT);
            CREATE TABLE IF NOT EXISTS batches(job TEXT,n INTEGER,PRIMARY KEY(job,n));
            CREATE TABLE IF NOT EXISTS amendments(job TEXT,note TEXT,source TEXT,PRIMARY KEY(job,note));
            CREATE TABLE IF NOT EXISTS nodes(id TEXT PRIMARY KEY,name TEXT UNIQUE,secret TEXT UNIQUE,
                expires REAL,seen REAL,caps TEXT);
            CREATE TABLE IF NOT EXISTS invites(code TEXT PRIMARY KEY,name TEXT UNIQUE,expires REAL);
            CREATE TABLE IF NOT EXISTS dispatch(job TEXT PRIMARY KEY,node TEXT,action TEXT,body TEXT,until REAL);
            CREATE INDEX IF NOT EXISTS by_node ON dispatch(node,until);
            """)

    def manage(self,scope,name=None,revoke=None):
        if scope!="private":
            raise PermissionError()
        with self.db.db() as c:
            c.execute("BEGIN IMMEDIATE")
            expire(c)
            if revoke:
                c.execute("DELETE FROM nodes WHERE id=?",(revoke,))
                for row in c.execute("SELECT job FROM dispatch JOIN jobs ON job=id WHERE node=? AND status='waiting_node'",(revoke,)).fetchall():
                    finish(c,row[0],"cancelled","配对已撤销。")
            if name:
                if name=="自动" or not re.fullmatch(r"[\w-]{1,32}",name):
                    raise ValueError()
                if c.execute("SELECT 1 FROM nodes WHERE name=? AND expires>?",(name,time.time())).fetchone():
                    raise ValueError("revoke old pairing first")
                code=secrets.token_hex(16)
                c.execute("INSERT OR REPLACE INTO invites VALUES(?,?,?)",(digest(code),name,time.time()+300))
                return {"code":code}
            return [dict(r) for r in c.execute("SELECT id,name,caps,seen,expires FROM nodes")]

    def call(self,key,data):
        with self.db.db() as c:
            c.execute("BEGIN IMMEDIATE")
            t=time.time()
            if data["op"]=="pair":
                code=digest(data["code"])
                row=c.execute("SELECT name FROM invites WHERE code=? AND expires>?",(code,t)).fetchone()
                if not row:
                    raise PermissionError()
                caps=data["caps"]
                if not isinstance(caps,list) or not caps or len(caps)>len(ACTIONS) or any(x not in ACTIONS for x in caps):
                    raise ValueError()
                c.execute("DELETE FROM invites WHERE code=?",(code,))
                secret=secrets.token_urlsafe(32)
                c.execute("DELETE FROM nodes WHERE name=? AND expires<=?",(row[0],t))
                c.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?)",
                          (secrets.token_hex(16),row[0],digest(secret),t+86400,t," ".join(caps)))
                return dict(token=secret,name=row[0])
            node=c.execute("SELECT id FROM nodes WHERE secret=? AND expires>?",(digest(key),t)).fetchone()
            if not node:
                raise PermissionError()
            c.execute("UPDATE nodes SET seen=? WHERE id=?",(t,node[0]))
            expire(c)
            if data["op"]=="ack":
                row=c.execute("SELECT status,action FROM dispatch JOIN jobs ON job=id WHERE node=? AND job=?",
                              (node[0],data["job"])).fetchone()
                if not row:
                    if data.get("lease"):
                        return {"stale":True}
                    raise PermissionError()
                if row[1]==segments.ACTION:
                    if row[0]=="dispatched":
                        segments.record(c,data,t)
                    return {"ok":True}
                if row[0] in ("dispatched","uncertain"):
                    ok=data["ok"] is True
                    finish(c,data["job"],"completed" if ok else "uncertain",
                           str(data["message"])[:4000] if ok else "设备未确认成功，请核实，不自动重试。")
                return {"ok":True}
            if data["op"]!="poll":
                raise ValueError()
            if c.execute("SELECT halted FROM interlock").fetchone()[0]:
                return {}
            row=c.execute("""SELECT job,action,body FROM dispatch JOIN jobs ON job=id
                WHERE node=? AND status='waiting_node' AND due<=? ORDER BY ts LIMIT 1""",(node[0],now())).fetchone()
            if not row:
                row=c.execute("""SELECT d.job,d.action,d.body FROM dispatch d
                    JOIN movable m ON m.job=d.job JOIN jobs j ON j.id=d.job
                    JOIN nodes old ON old.id=d.node JOIN nodes fresh ON fresh.id=?
                    WHERE j.status='waiting_node' AND j.due<=? AND old.seen<? AND old.expires>?
                    AND instr(' '||fresh.caps||' ',' '||d.action||' ')>0 ORDER BY j.ts LIMIT 1""",
                    (node[0],now(),t-40,t)).fetchone()
                if not row:
                    return {}
                c.execute("UPDATE dispatch SET node=? WHERE job=?",(node[0],row[0]))
            c.execute("UPDATE jobs SET status='dispatched' WHERE id=?",(row[0],))
            if row["action"]==segments.ACTION:
                return segments.claim(c,row[0],t)
            c.execute("UPDATE dispatch SET until=? WHERE job=?",(t+120,row[0]))
            return dict(row)


def perform(item,caps,folder):
    action,job=item["action"],item["job"]
    if action not in caps or not re.fullmatch("[a-f0-9]{32}",job):
        raise PermissionError()
    if action==segments.ACTION:
        return segments.organize(item["body"])
    if action=="状态":
        return f"{sys.platform} · 可用空间 {shutil.disk_usage(folder or Path.cwd()).free//(1024**2)} MiB"
    if action=="保存草稿" and folder:
        with (folder/(job+".txt")).open("x",encoding="utf8") as f:
            f.write(item["body"])
        return "已保存 "+job+".txt"
    if action=="协作":
        from .hub import consult
        from .vault import protect
        from .limits import blocked
        if blocked(item["body"]):
            raise PermissionError()
        return protect(consult(item["body"])["answer"])
    if action=="打开计算器":
        cmd=(["/usr/bin/open","-a","Calculator"] if sys.platform=="darwin" else
             [os.path.join(os.environ["SystemRoot"],"System32","calc.exe")] if sys.platform=="win32"
             else ["/usr/bin/gnome-calculator"])
        subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        return "已发出计算器启动请求"
    raise ValueError()


def safe(text):
    return "".join(c for c in text if c.isprintable() or c=="\n")


def main():
    p=argparse.ArgumentParser()
    p.add_argument("url")
    p.add_argument("--chat",action="store_true",help="使用手机配对码进入共享私人会话")
    p.add_argument("--drafts",type=Path)
    p.add_argument("--calculator",action="store_true")
    p.add_argument("--assist",action="store_true")
    p.add_argument("--notes",action="store_true")
    args=p.parse_args()
    u=urlsplit(args.url)
    if not (u.hostname and not u.username and not u.password and not u.query and not u.fragment
            and u.path in ("","/") and (u.scheme=="https" or
                (u.scheme=="http" and u.hostname in ("127.0.0.1","::1")))):
        p.error("需要 HTTPS 根地址或本机回环地址")
    caps=["状态"]
    if args.notes:
        caps.append(segments.ACTION)
    if args.drafts:
        args.drafts=args.drafts.resolve(strict=True)
        if not args.drafts.is_dir():
            p.error("请选择已有目录")
        caps.append("保存草稿")
    if args.assist:
        if sys.platform!="darwin" or not any(os.getenv("LINZE_SHORTCUT_"+x) for x in ("CHAT","CODE")):
            p.error("协作需要在 Mac 本机配置快捷指令")
        caps.append("协作")
    if args.calculator:
        caps.append("打开计算器")
    client=build_opener(ProxyHandler({}),NoRedirect())
    token=""
    def post(payload,path="/node"):
        req=Request(args.url.rstrip("/")+path,json.dumps(payload).encode(),{"Content-Type":"application/json"})
        if token:
            req.add_header("Authorization","Bearer "+token)
        with client.open(req,timeout=12) as response:
            return json.loads(response.read(160000))
    if args.chat:
        token=post(dict(code=getpass.getpass("手机配对码：").strip(),label="LinZe CLI"),"/pair")["token"]
        print("林泽 · /history 查看最近消息，/exit 退出。共享私人分区。")
        while True:
            text=input("› ").strip()
            if text=="/exit":
                return
            if not text:
                continue
            if text=="/history":
                for row in post({},"/history")["messages"]:
                    print(safe(row["text"]),safe(row["answer"] or row["status"]))
                continue
            event=secrets.token_hex(16)
            try:
                job=post(dict(text=text,event=event),"/send")["job"]
                for _ in range(25):
                    time.sleep(1)
                    row=next((x for x in post({},"/history")["messages"] if x["id"]==job),None)
                    if row and row["status"] not in ("queued","working","waiting_node","dispatched"):
                        print(safe(row["answer"] or row["status"]))
                        break
                else:
                    print("稍后查看 /history")
            except OSError:
                print("连接中断，请先核对 /history，未自动重发。")
    paired=post(dict(op="pair",caps=caps,code=getpass.getpass("电脑配对码：").strip()))
    token=paired["token"]
    print("林泽 ·",safe(paired["name"]),*caps," · Ctrl+C 退出，凭据仅驻留内存",flush=True)
    ack=None
    from urllib.error import HTTPError
    while True:
        try:
            if ack:
                post(ack)
                ack=None
            item=post({"op":"poll"})
            if item:
                try:
                    message=perform(item,caps,args.drafts)
                    ack=dict(op="ack",job=item["job"],ok=True,message=message)
                except Exception:
                    ack=dict(op="ack",job=item["job"],ok=False,message="")
                if "lease" in item:
                    ack["lease"]=item["lease"]
                continue
        except HTTPError as e:
            if e.code in (401,403):
                return
        except (OSError,ValueError):
            pass
        time.sleep(5)


def wake(db):
    """Send a single signal for an explicitly selected paired computer."""
    from urllib.request import Request
    name=os.getenv("LINZE_WAKE_NODE")
    url=os.getenv("LINZE_WAKE_URL","")
    key=os.getenv("LINZE_WAKE_KEY","")
    dest=urlsplit(url)
    if not name or len(key)<24 or dest.scheme!="https" or not dest.hostname or dest.username is not None or dest.fragment:
        return
    with db.db() as c:
        c.execute("BEGIN IMMEDIATE")
        t=time.time()
        row=c.execute("""SELECT d.job,n.id FROM dispatch d JOIN jobs j ON j.id=d.job
            JOIN nodes n ON n.id=d.node WHERE n.name=? AND n.expires>? AND n.seen<?
            AND j.status='waiting_node' AND j.due<=? AND d.until>? AND d.action<>'状态'
            AND NOT EXISTS(SELECT 1 FROM movable WHERE job=d.job)
            AND NOT EXISTS(SELECT 1 FROM wakes WHERE job=d.job OR (node=n.id AND stamp>?))
            AND (SELECT halted FROM interlock)=0 LIMIT 1""",(name,t,t-40,now(),t,t-120)).fetchone()
        if not row:
            return
        c.execute("INSERT INTO wakes VALUES(?,?,?,'uncertain')",(row[0],row[1],t))
    req=Request(url,b'{}',{"Authorization":"Bearer "+key,"Idempotency-Key":"wake-"+row[0],
                           "Content-Type":"application/json"})
    with build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=5) as res:
        if 200<=res.status<300:
            with db.db() as c:
                c.execute("UPDATE wakes SET state='accepted' WHERE job=?",(row[0],))
