"""Session routing is separate from scope-wide, intentionally shared long-term memory."""
import hashlib
import json
from uuid import uuid4

from .memory import now
from .vault import protect


def init(db):
    from . import bots
    bots.init(db)
    with db.db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS chats(id TEXT PRIMARY KEY,scope TEXT,title TEXT,updated TEXT);
        CREATE TABLE IF NOT EXISTS pinned_chats(chat TEXT PRIMARY KEY REFERENCES chats(id));
        CREATE INDEX IF NOT EXISTS chat_recent ON chats(scope,updated);
        CREATE TABLE IF NOT EXISTS chat_jobs(job TEXT PRIMARY KEY,chat TEXT);
        CREATE INDEX IF NOT EXISTS chat_members ON chat_jobs(chat,job);
        CREATE TABLE IF NOT EXISTS web_receipts(
          scope TEXT NOT NULL,event TEXT NOT NULL,signature TEXT NOT NULL,
          job TEXT UNIQUE NOT NULL REFERENCES jobs(id),PRIMARY KEY(scope,event));
        CREATE TABLE IF NOT EXISTS web_files(job TEXT PRIMARY KEY,event TEXT UNIQUE,signature TEXT);
        CREATE TABLE IF NOT EXISTS shared_files(job TEXT PRIMARY KEY,grant_id TEXT,expires REAL);
        CREATE TABLE IF NOT EXISTS shared_reads(job TEXT PRIMARY KEY,grant_id TEXT);
        """)


def validate(c,scope,chat):
    if chat != "" and not c.execute("SELECT 1 FROM chats WHERE scope=? AND id=?",(scope,chat)).fetchone():
        raise ValueError("Unknown conversation")


def current(c,job):
    row = c.execute("SELECT chat FROM chat_jobs WHERE job=?",(job,)).fetchone()
    return row[0] if row else ""


def attach(c,scope,chat,job):
    validate(c,scope,chat)
    if chat:
        c.execute("INSERT INTO chat_jobs VALUES(?,?)",(job,chat))
        c.execute("UPDATE chats SET updated=? WHERE id=?",(now(),chat))


def pin(c,scope,chat,pinned):
    if not chat or type(pinned) is not bool:
        raise ValueError("Invalid pin request")
    validate(c,scope,chat)
    if pinned:
        c.execute("INSERT OR IGNORE INTO pinned_chats(chat) VALUES(?)",(chat,))
    else:
        c.execute("DELETE FROM pinned_chats WHERE chat=?",(chat,))
    return dict(id=chat,pinned=pinned)


def listing(c,scope):
    return [dict(row) for row in c.execute(
        """SELECT id,title,updated,p.chat IS NOT NULL AS pinned
           FROM chats LEFT JOIN pinned_chats p ON p.chat=chats.id
           WHERE scope=? ORDER BY pinned DESC,updated DESC,id""",(scope,))]


def save(c,scope,title,chat=""):
    title = title.strip()
    if not 0<len(title)<=60 or not title.isprintable() or protect(title)!=title:
        raise ValueError()
    if chat:
        validate(c,scope,chat)
        c.execute("UPDATE chats SET title=?,updated=? WHERE id=?",(title,now(),chat))
    else:
        if c.execute("SELECT count(*) FROM chats WHERE scope=?",(scope,)).fetchone()[0]>=200:
            raise ValueError()
        chat = uuid4().hex
        c.execute("INSERT INTO chats VALUES(?,?,?,?)",(chat,scope,title,now()))
    return dict(id=chat,title=title)


def share(c,device,job,enabled):
    if not c.execute("SELECT 1 FROM library WHERE job=? AND owner=?",(job,device)).fetchone():
        raise ValueError()
    if enabled:
        c.execute("INSERT OR IGNORE INTO shared_files SELECT ?,?,expires FROM phones WHERE id=?",
                  (job,uuid4().hex,device))
    else:
        c.execute("DELETE FROM shared_files WHERE job=?",(job,))
    return {"ok":True}


def web_files(c,chat,op="list",source="",question="",event="",files=None):
    from . import uploads
    validate(c,"private",chat)
    visible = """ FROM library l LEFT JOIN shared_files s ON s.job=l.job AND s.expires>strftime('%s','now')
                  LEFT JOIN chat_jobs m ON m.job=l.job
                  WHERE COALESCE(m.chat,'')=? AND (l.owner='web' OR s.grant_id IS NOT NULL)"""
    if op=="list":
        return [dict(row) for row in c.execute(
            "SELECT l.job AS id,l.names,l.stamp,l.owner='web' AS mine,l.host IS NOT NULL AS remote"+
            visible+" ORDER BY l.stamp DESC",(chat,))]
    if op=="remove":
        if current(c,source)!=chat or not c.execute(
                "DELETE FROM library WHERE owner='web' AND job=?",(source,)).rowcount:
            raise ValueError()
        return {"ok":True}
    question = question.strip()
    if not 0<len(question)<=11000 or protect(question)!=question:
        raise ValueError()
    job = uuid4().hex
    stamp = now()
    if op=="upload":
        raw = json.dumps(files,ensure_ascii=False,separators=(",",":")).encode()
        if len(raw)>uploads.LIMIT:
            raise ValueError()
        digest = hashlib.sha256(raw).hexdigest()
    elif op=="ask":
        digest = source
    else:
        raise ValueError()
    if op=="upload" or event:
        if not isinstance(event,str) or not 1<=len(event)<=80:
            raise ValueError()
        signature = hashlib.sha256(json.dumps([op,chat,question,digest]).encode()).hexdigest()
        old = c.execute("SELECT job,signature FROM web_files WHERE event=?",(event,)).fetchone()
        if old:
            if signature!=old[1]:
                raise ValueError()
            return old[0]
        c.execute("INSERT INTO web_files VALUES(?,?,?)",(job,event,signature))
    if op=="upload":
        payload = uploads.retain(c,"web",job,raw,digest)
        names = c.execute("SELECT names FROM library WHERE job=?",(job,)).fetchone()[0]
        goal = "附件分析 · "+question+"\n📎 "+names
        c.execute("INSERT INTO inputs VALUES(?,?,strftime('%s','now'))",(job,payload))
        c.execute("INSERT INTO receipts VALUES(?,?)",(job,digest))
    else:
        row = c.execute("SELECT l.owner,s.grant_id"+visible+" AND l.job=?",(chat,source)).fetchone()
        if not row:
            raise ValueError()
        if row[0]!="web":
            c.execute("INSERT INTO shared_reads VALUES(?,?)",(job,row[1]))
        c.execute("INSERT INTO citations VALUES(?,?)",(job,source))
        goal = "追问附件 "+source[:10]+" "+question
    c.execute("INSERT INTO jobs VALUES(?,'private',?,'queued',NULL,?,?)",(job,goal,stamp,stamp))
    c.execute("INSERT INTO policy VALUES(?,'balanced')",(job,))
    attach(c,"private",chat,job)
    return job
