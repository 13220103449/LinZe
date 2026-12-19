"""Durable non-content notifications. Optional owner-configured HTTPS receiver."""
import json
import os
import time
from urllib.parse import urlsplit
from urllib.request import build_opener, Request
from .provider import NoRedirect
from .memory import now


def init(db):
    with db.db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS alerts(seq INTEGER PRIMARY KEY,category TEXT,ref TEXT,state TEXT,
              created TEXT,delivery TEXT DEFAULT 'pending',UNIQUE(category,ref,state));
        CREATE TABLE IF NOT EXISTS outages(name TEXT PRIMARY KEY,since INTEGER,reported INTEGER);
        CREATE TRIGGER IF NOT EXISTS remind_alert AFTER INSERT ON jobs
        WHEN new.scope='private' AND new.status='recalled' AND new.goal LIKE '提醒 %'
        BEGIN
            INSERT OR IGNORE INTO alerts(category,ref,state,created)
                VALUES('reminder',new.id,'due',new.ts);
        END;
        CREATE TRIGGER IF NOT EXISTS task_alert AFTER UPDATE OF status ON jobs
        WHEN new.scope='private' AND (new.goal LIKE '任务 %' OR new.goal LIKE '设备 %')
          AND new.status IN ('completed','failed','planned','paused','interrupted','expired','uncertain','needs_review')
        BEGIN
            INSERT OR IGNORE INTO alerts(category,ref,state,created)
                VALUES('task',new.id,new.status,datetime('now'));
        END;
        """)
        c.execute("UPDATE alerts SET delivery='uncertain' WHERE delivery='sending'")


def check(db,hub,ts):
    view=hub.overview()
    with db.db() as c:
        c.execute("BEGIN IMMEDIATE")
        for name,h in view["health"].items():
            status=view["channels"].get(name,"")
            row=c.execute("SELECT since,reported FROM outages WHERE name=?",(name,)).fetchone()
            bad=h["stale"] or any(k in status for k in ("失败","异常","停止"))
            if bad and not row:
                c.execute("INSERT INTO outages VALUES(?,?,0)",(name,ts))
            elif row and bad and not row[1] and (ts-row[0]>=300 or h["stale"]):
                c.execute("UPDATE outages SET reported=1 WHERE name=?",(name,))
                c.execute("INSERT OR IGNORE INTO alerts(category,ref,state,created) VALUES('channel',?,'down',?)",
                          (name+"-"+str(row[0]),now()))
            elif row and not bad and status and "待验证" not in status:
                if row[1]:
                    c.execute("INSERT OR IGNORE INTO alerts(category,ref,state,created) VALUES('channel',?,'recovered',?)",
                              (name+"-"+str(row[0]),now()))
                c.execute("DELETE FROM outages WHERE name=?",(name,))


def deliver(db,url,key):
    dest=urlsplit(url)
    if dest.scheme!="https" or not dest.hostname or dest.username is not None or dest.fragment or len(key)<24:
        raise ValueError("notification destination")
    with db.db() as c:
        c.execute("BEGIN IMMEDIATE")
        if c.execute("SELECT halted FROM interlock").fetchone()[0]:
            return False
        row=c.execute("SELECT seq,category,ref,state,created FROM alerts WHERE delivery='pending' ORDER BY seq LIMIT 1").fetchone()
        if not row:
            return False
        c.execute("UPDATE alerts SET delivery='sending' WHERE seq=?",(row[0],))
    state="uncertain"
    try:
        req=Request(url,json.dumps(dict(row)).encode(),{"Content-Type":"application/json",
            "Authorization":"Bearer "+key,"Idempotency-Key":"linze-"+str(row[0])})
        with build_opener(NoRedirect()).open(req,timeout=8) as res:
            if 200<=res.status<300:
                state="sent"
    except (OSError,ValueError):
        pass
    finally:
        with db.db() as c:
            c.execute("UPDATE alerts SET delivery=? WHERE seq=?",(state,row[0]))
    return True


def loop(rt):
    url=os.getenv("LINZE_ALERT_URL","")
    key=os.getenv("LINZE_ALERT_KEY","")
    next_scan=0
    while not rt.stop.wait(3):
        try:
            if hasattr(rt,"hub") and time.monotonic()>=next_scan:
                next_scan=time.monotonic()+30
                check(rt.db,rt.hub,int(time.time()))
            if url:
                deliver(rt.db,url,key)
        except Exception as exc:
            rt.db.log("private","alert_error",{"reason":type(exc).__name__})
            rt.stop.wait(60)
