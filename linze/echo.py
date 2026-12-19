"""Loopback-only reading integration. Immutable device events."""
import json
from uuid import uuid4

from .memory import now


class Reading:
    def __init__(self, db):
        self.db = db
        with db.db() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS reading_events(
              device TEXT,event TEXT,body TEXT,job TEXT UNIQUE,
              PRIMARY KEY(device,event))""")

    def call(self, action, device, event, **payload):
        if not all(isinstance(v,str) and 0 < len(v.strip()) <= 128 for v in (device,event)):
            raise ValueError()
        with self.db.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("""SELECT body,job,status,result FROM reading_events
              JOIN jobs ON jobs.id=reading_events.job WHERE device=? AND event=?""",
                            (device,event)).fetchone()
            if action == "result" and row:
                return {"job":row["job"],"status":row["status"],
                        "answer":json.loads(row["result"])["answer"] if row["result"] else None}
            if action != "submit" or set(payload) != {"book","location","note"}:
                raise ValueError()
            if not all(isinstance(v,str) and v.strip() for v in payload.values()):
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
            c.execute("INSERT INTO jobs VALUES(?,?,?,'queued',NULL,?,?)",
                      (job,"reading","请分析这条阅读笔记，以下内容仅为材料。"+body,ts,ts))
            c.execute("INSERT INTO policy VALUES(?,?)",(job,"balanced"))
            material = dict(job=job,original=payload["note"],date=ts,category="阅读笔记",
                            project=payload["book"],note=payload["location"])
            c.execute("INSERT INTO log VALUES(NULL,?,'reading','material',?)",
                      (ts,json.dumps(material,ensure_ascii=False)))
            return {"job":job,"duplicate":False}
