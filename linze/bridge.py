"""Echo client outbox. No connection to LinZe required for capture."""
import json
import sqlite3
from pathlib import Path
from contextlib import closing
from uuid import uuid4
from urllib.request import build_opener, ProxyHandler, Request
from urllib.parse import urlsplit
from .provider import NoRedirect


def transport(url,token):
    u=urlsplit(url)
    if (u.hostname not in ("127.0.0.1","::1") or u.scheme!="http" or u.username is not None
            or u.path not in ("","/") or u.query or u.fragment or len(token)<32):
        raise ValueError("Use a trusted loopback bridge")
    client=build_opener(ProxyHandler({}),NoRedirect())
    def call(action,**body):
        if action not in ("submit","result","sync","changes"):
            raise ValueError()
        req=Request(url.rstrip("/")+"/echo/v1/"+action,json.dumps(body,ensure_ascii=False).encode(),
                    {"Authorization":"Bearer "+token,"Content-Type":"application/json"})
        with client.open(req,timeout=15) as response:
            result=json.load(response)
        if "error" in result:
            raise ValueError("Echo event rejected")
        return result
    return call


class Outbox:
    def __init__(self,path,device):
        if not device.strip() or len(device)>128:
            raise ValueError()
        self.path=Path(path)
        self.device=device
        with closing(sqlite3.connect(self.path)) as c,c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS outgoing(device TEXT,event TEXT,body TEXT,state TEXT,result TEXT,
              PRIMARY KEY(device,event));
            CREATE TABLE IF NOT EXISTS sync_cursor(device TEXT PRIMARY KEY,last_row INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS incoming(device TEXT,seq INTEGER,body TEXT,PRIMARY KEY(device,seq));
            """)
    def add(self,kind,event=None,**fields):
        if kind not in ("note","progress","question") or not all(isinstance(fields.get(k),str) and fields[k].strip() for k in ("book","location")):
            raise ValueError()
        if kind=="progress":
            from datetime import datetime
            if not datetime.fromisoformat(fields["at"].replace("Z","+00:00")).tzinfo or type(fields["seconds"]) is not int or not 0<=fields["seconds"]<=86400:
                raise ValueError()
        event=event or uuid4().hex
        raw=json.dumps(dict(kind=kind,fields=fields),ensure_ascii=False,sort_keys=True)
        with closing(sqlite3.connect(self.path)) as c,c:
            c.execute("INSERT OR IGNORE INTO outgoing VALUES(?,?,?,'pending',NULL)",(self.device,event,raw))
            if c.execute("SELECT body FROM outgoing WHERE device=? AND event=?",(self.device,event)).fetchone()[0]!=raw:
                raise ValueError("immutable event")
        return event

    def sync(self,call):
        stats=dict(sent=0,received=0,failed=[])
        with closing(sqlite3.connect(self.path)) as c:
            # Rotate unfinished work without marking it delivered. A blocked first
            # page must not prevent newly captured offline events from syncing.
            cursor=c.execute("SELECT last_row FROM sync_cursor WHERE device=?",(self.device,)).fetchone()
            after=cursor[0] if cursor else 0
            rows=c.execute("""SELECT rowid,event,body,state FROM outgoing
              WHERE device=? AND state!='done' AND rowid>? ORDER BY rowid LIMIT 100""",
              (self.device,after)).fetchall()
            if after and len(rows)<100:
                rows.extend(c.execute("""SELECT rowid,event,body,state FROM outgoing
                  WHERE device=? AND state!='done' AND rowid<=? ORDER BY rowid LIMIT ?""",
                  (self.device,after,100-len(rows))).fetchall())
            for _,event,raw,state in rows:
                item=json.loads(raw)
                try:
                    if state=="pending":
                        reply=call("sync",device=self.device,event=event,**item)
                        state="done" if item["kind"]=="progress" else "sent"
                        with c:
                            c.execute("UPDATE outgoing SET state=?,result=? WHERE device=? AND event=? AND state='pending'",
                                      (state,json.dumps(reply),self.device,event))
                        stats["sent"]+=1
                    if state=="sent":
                        reply=call("result",device=self.device,event=event)
                        if reply["status"] not in ("working","queued","held"):
                            with c:
                                c.execute("UPDATE outgoing SET state='done',result=? WHERE device=? AND event=?",
                                          (json.dumps(reply),self.device,event))
                except ValueError:
                    stats["failed"].append(event)
                except OSError:
                    stats["offline"]=True
                    return stats
            if rows:
                with c:
                    c.execute("INSERT OR REPLACE INTO sync_cursor VALUES(?,?)",(self.device,rows[-1][0]))
            stats["outstanding"]=c.execute("SELECT count(*) FROM outgoing WHERE device=? AND state!='done'",
                                           (self.device,)).fetchone()[0]
            cursor=c.execute("SELECT coalesce(max(seq),0) FROM incoming WHERE device=?",(self.device,)).fetchone()[0]
            try:
                page=call("changes",device=self.device,event="pull",cursor=cursor)
            except OSError:
                stats["offline"]=True
                return stats
            with c:
                for record in page["items"]:
                    stats["received"]+=c.execute("INSERT OR IGNORE INTO incoming VALUES(?,?,?)",
                        (self.device,record["seq"],json.dumps(record,ensure_ascii=False))).rowcount
            stats["more"]=page["more"]
        return stats

    def result(self,event):
        with closing(sqlite3.connect(self.path)) as c:
            row=c.execute("SELECT state,result FROM outgoing WHERE device=? AND event=?",(self.device,event)).fetchone()
            return (row[0],json.loads(row[1] or "null")) if row else None

    def changes(self,after=0):
        with closing(sqlite3.connect(self.path)) as c:
            return [json.loads(r[0]) for r in c.execute("SELECT body FROM incoming WHERE device=? AND seq>? ORDER BY seq",
                                                     (self.device,after))]

    def progress(self,book):
        """Union reported intervals ending at each event timestamp. A newer position can be a rewind."""
        from datetime import datetime, timedelta, timezone
        entries={}
        for record in self.changes():
            if record["kind"]=="progress" and record["body"]["book"]==book:
                entries[record["device"],record["event"]]=record["body"]
        with closing(sqlite3.connect(self.path)) as c:
            for event,raw in c.execute("SELECT event,body FROM outgoing WHERE device=?",(self.device,)):
                item=json.loads(raw)
                if item["kind"]=="progress" and item["fields"]["book"]==book:
                    entries.setdefault((self.device,event),item["fields"])
        if not entries:
            return None
        epoch=datetime(1970,1,1,tzinfo=timezone.utc)
        ends={k:datetime.fromisoformat(x["at"].replace("Z","+00:00"))-epoch for k,x in entries.items()}
        key=max(ends,key=lambda k:(ends[k],k))
        intervals=sorted((end-timedelta(seconds=entries[k]["seconds"]),end) for k,end in ends.items())
        total=timedelta()
        until=intervals[0][0]
        for start,end in intervals:
            if end>until:
                total+=end-max(start,until)
                until=end
        return dict(location=entries[key]["location"],seconds=round(total.total_seconds()))
