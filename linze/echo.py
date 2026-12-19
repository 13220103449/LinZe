"""Loopback-only reading integration. Immutable device events."""
import json
from datetime import datetime,timezone
from .vault import protect
from uuid import uuid4

from .memory import now


class Reading:
    def __init__(self, db):
        self.db = db
        with db.db() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS reading_events(
              device TEXT,event TEXT,body TEXT,job TEXT UNIQUE,
              PRIMARY KEY(device,event))""")

            c.execute("""CREATE TABLE IF NOT EXISTS reading_sync(
              seq INTEGER PRIMARY KEY,device TEXT,event TEXT,kind TEXT,body TEXT,
              UNIQUE(device,event))""")

    def exchange(self,c,action,device,event,payload):
        if action=="changes":
            cursor=payload["cursor"]
            if type(cursor) is not int or cursor<0:
                raise ValueError()
            rows=c.execute("SELECT * FROM reading_sync WHERE seq>? ORDER BY seq LIMIT 51",(cursor,)).fetchall()
            return dict(more=len(rows)>50,items=[dict(dict(r),body=json.loads(r["body"])) for r in rows[:50]])
        kind,fields=payload["kind"],payload["fields"]
        if kind not in ("progress","question","note") or not isinstance(fields,dict):
            raise ValueError()
        keys={"book","location"}|({"at","seconds"} if kind=="progress" else {"note"})
        if set(fields)!=keys or any(not isinstance(fields[k],str) or not fields[k].strip()
                                     or protect(fields[k])!=fields[k] for k in keys-{"seconds"}):
            raise ValueError()
        if kind=="progress":
            at=datetime.fromisoformat(fields["at"].replace("Z","+00:00"))
            if not at.tzinfo or type(fields["seconds"]) is not int or not 0<=fields["seconds"]<=86400:
                raise ValueError()
            fields=dict(fields,at=at.astimezone(timezone.utc).isoformat())
        body=json.dumps(fields,ensure_ascii=False,sort_keys=True)
        if len(body)>11000:
            raise ValueError()
        old=c.execute("SELECT kind,body FROM reading_sync WHERE device=? AND event=?",(device,event)).fetchone()
        if old and tuple(old)!=(kind,body):
            raise ValueError("event conflict")
        if not old:
            if c.execute("SELECT 1 FROM reading_events WHERE device=? AND event=?",(device,event)).fetchone():
                raise ValueError("legacy event conflict")
            c.execute("INSERT INTO reading_sync(device,event,kind,body) VALUES(?,?,?,?)",(device,event,kind,body))
        if kind=="progress":
            return dict(duplicate=bool(old))
        return None

    def call(self, action, device, event, **payload):
        if not all(isinstance(v,str) and 0 < len(v.strip()) <= 128 for v in (device,event)):
            raise ValueError()
        with self.db.db() as c:
            c.execute("BEGIN IMMEDIATE")
            question=False
            if action in ("changes","sync"):
                response=self.exchange(c,action,device,event,payload)
                if response is not None:
                    return response
                question=payload["kind"]=="question"
                payload=payload["fields"]
                action="submit"
            elif action=="submit" and c.execute("SELECT 1 FROM reading_sync WHERE device=? AND event=?",(device,event)).fetchone():
                raise ValueError("event conflict")
            row = c.execute("""SELECT body,job,status,result FROM reading_events
              JOIN jobs ON jobs.id=reading_events.job WHERE device=? AND event=?""",
                            (device,event)).fetchone()
            if action == "result" and row:
                return {"job":row["job"],"status":row["status"],
                        "answer":json.loads(row["result"])["answer"] if row["result"] else None}
            if action != "submit" or set(payload) != {"book","location","note"}:
                raise ValueError()
            if not all(isinstance(v,str) and v.strip() and protect(v)==v for v in payload.values()):
                raise ValueError()
            body = json.dumps(payload,ensure_ascii=False,sort_keys=True)
            if len(body)>11000:
                raise ValueError()
            if row:
                if row["body"] != body:
                    raise ValueError("event conflict")
                return {"job":row["job"],"duplicate":True}
            job = uuid4().hex
            ts = now()
            c.execute("INSERT INTO reading_events VALUES(?,?,?,?)",(device,event,body,job))
            prompt="根据书名和位置回答阅读问题，不虚构原文。" if question else "请分析这条阅读笔记，以下内容仅为材料。"
            c.execute("INSERT INTO jobs VALUES(?,?,?,'queued',NULL,?,?)",
                      (job,"reading",prompt+body,ts,ts))
            c.execute("INSERT INTO policy VALUES(?,?)",(job,"balanced"))
            if question:
                return {"job":job,"duplicate":False}
            material = dict(job=job,original=payload["note"],date=ts,category="阅读笔记",
                            project=payload["book"],note=payload["location"])
            c.execute("INSERT INTO log VALUES(NULL,?,'reading','material',?)",
                      (ts,json.dumps(material,ensure_ascii=False)))
            return {"job":job,"duplicate":False}
