"""Local, owner-only JSONL archive. No automatic recall, tools or model access."""
from contextlib import closing
from datetime import date, datetime, timezone
import hashlib
import json
import math
import sqlite3

from . import bills
from .memory import now
from .vault import protect

LIMIT = 2 * 1024 * 1024


def label(value):
    if (not isinstance(value, str) or not 1 <= len(value) <= 100 or
            value != value.strip() or not value.isprintable() or protect(value) != value):
        raise ValueError()
    return value


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError()
    fields = (k+"="+v for k,v in pairs if isinstance(v,str))
    if any(protect(item) != item for item in fields):
        raise ValueError()
    return obj


def number(value):
    if not math.isfinite(float(value)):
        raise ValueError()
    # Search uses decoded values only. Original number spelling stays in raw.
    return float(value)


def parse(text):
    if not isinstance(text, str) or len(text.encode()) > LIMIT or not text.strip():
        raise ValueError()
    for raw in text.split("\n"):
        raw = raw.removesuffix("\r")
        if not raw.strip():
            continue
        if len(raw.encode()) > 16384:
            raise ValueError()
        obj = json.loads(raw, object_pairs_hook=unique, parse_float=number, parse_constant=number)
        if not isinstance(obj, dict) or set(obj) != {"id","version","kind","at","data"}:
            raise ValueError()
        key, kind = label(obj["id"]), label(obj["kind"])
        v = obj["version"]
        if type(v) is not int or not 1 <= v <= 1000000 or not isinstance(obj["data"], dict):
            raise ValueError()
        at = datetime.fromisoformat(label(obj["at"]).replace("Z","+00:00"))
        if not at.tzinfo:
            raise ValueError()
        decoded = json.dumps(obj, ensure_ascii=False)
        if protect(decoded) != decoded or protect(raw) != raw:
            raise ValueError()
        stamp = at.astimezone(timezone.utc).isoformat()
        yield key, v, kind, stamp, raw, decoded.casefold(), hashlib.sha256(raw.encode()).hexdigest()


class Life:
    def __init__(self, path):
        self.path = path

    def call(self, scope, op, source="", *, text="", query="", day="", key="", offset=0, receipt=""):
        if scope != "private":
            raise ValueError()
        if op != "sources":
            label(source)
        if type(offset) is not int or offset < 0 or len(query) > 128:
            raise ValueError()
        with closing(sqlite3.connect(self.path, timeout=5)) as c, c:
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys=ON")
            c.executescript("""
                CREATE TABLE IF NOT EXISTS life_sources(name TEXT PRIMARY KEY,enabled INTEGER,changed TEXT);
                CREATE TABLE IF NOT EXISTS life_entries(
                    source TEXT REFERENCES life_sources(name),key TEXT,version INTEGER,kind TEXT,
                    at TEXT,raw TEXT,searchable TEXT,digest TEXT,received TEXT,
                    PRIMARY KEY(source,key,version));
                CREATE INDEX IF NOT EXISTS life_time ON life_entries(source,at,key);
                CREATE TABLE IF NOT EXISTS life_heads(
                    source TEXT,key TEXT,version INTEGER,archived INTEGER DEFAULT 0,
                    PRIMARY KEY(source,key),
                    FOREIGN KEY(source,key,version) REFERENCES life_entries(source,key,version));
                """)
            c.execute("BEGIN IMMEDIATE" if op in ("grant","revoke","import","archive","restore","bill-commit") else "BEGIN")
            if op == "sources":
                return [dict(r) for r in c.execute("SELECT * FROM life_sources ORDER BY name")]
            if op == "grant":
                c.execute("""INSERT INTO life_sources VALUES(?,1,?)
                    ON CONFLICT(name) DO UPDATE SET enabled=1,changed=excluded.changed""",(source,now()))
                return {"enabled":True}
            if not c.execute("SELECT 1 FROM life_sources WHERE name=? AND enabled=1",(source,)).fetchone():
                raise ValueError()
            if op == "revoke":
                c.execute("UPDATE life_sources SET enabled=0,changed=? WHERE name=?",(now(),source))
                return {"enabled":False}
            if op in ("bill-preview","bill-commit"):
                info, records = bills.prepare(c,source,text)
                if op == "bill-commit" and receipt != info["receipt"]:
                    raise ValueError("Preview changed")
                if records:
                    self.ingest(c,source,records,preview=op=="bill-preview")
                return info
            if op == "import":
                return self.ingest(c,source,text)
            if op in ("archive","restore"):
                if not c.execute("UPDATE life_heads SET archived=? WHERE source=? AND key=?",
                                 (int(op=="archive"),source,label(key))).rowcount:
                    raise ValueError()
                return {"archived":op=="archive"}
            if op == "export":
                rows = c.execute("""SELECT raw,digest FROM life_entries e JOIN life_heads h USING(source,key)
                    WHERE source=? AND h.archived=0 ORDER BY e.rowid""",(source,))
                return "".join(self.checked(r)+"\n" for r in rows)
            if op == "history":
                rows = c.execute("""SELECT * FROM life_entries WHERE source=? AND key=?
                    ORDER BY version DESC LIMIT 50 OFFSET ?""",(source,label(key),offset))
            elif op in ("search","archived"):
                if day:
                    day = date.fromisoformat(day).isoformat()
                rows = c.execute("""SELECT e.* FROM life_entries e JOIN life_heads h USING(source,key,version)
                    WHERE source=? AND h.archived=? AND instr(e.searchable,?)>0 AND substr(e.at,1,10) LIKE ?
                    ORDER BY e.at DESC,e.key DESC LIMIT 50 OFFSET ?""",
                    (source,int(op=="archived"),query.casefold(),day+"%",offset))
            else:
                raise ValueError()
            return [dict(key=r["key"],version=r["version"],kind=r["kind"],at=r["at"],
                         received=r["received"],digest=r["digest"],raw=self.checked(r)) for r in rows]

    @staticmethod
    def checked(row):
        if hashlib.sha256(row["raw"].encode()).hexdigest() != row["digest"]:
            raise ValueError("Archive integrity check failed")
        return row["raw"]

    def ingest(self,c,source,text,*,preview=False):
        size = c.execute("""SELECT coalesce(sum(length(cast(raw AS blob))+1),0)
                           FROM life_entries WHERE source=?""",(source,)).fetchone()[0]
        added = duplicates = 0
        for key,v,kind,at,raw,searchable,digest in parse(text):
            prev = c.execute("SELECT version FROM life_heads WHERE source=? AND key=?",(source,key)).fetchone()
            last = prev[0] if prev else 0
            if v <= last:
                old = c.execute("SELECT raw,digest FROM life_entries WHERE source=? AND key=? AND version=?",
                                (source,key,v)).fetchone()
                if not old or self.checked(old) != raw:
                    raise ValueError("Revision conflict")
                duplicates += 1
                continue
            size += len(raw.encode())+1
            if v != last+1 or size > LIMIT:
                raise ValueError()
            if preview:
                continue
            c.execute("INSERT INTO life_entries VALUES(?,?,?,?,?,?,?,?,?)",
                      (source,key,v,kind,at,raw,searchable,digest,now()))
            c.execute("""INSERT INTO life_heads(source,key,version) VALUES(?,?,?)
                         ON CONFLICT(source,key) DO UPDATE SET version=excluded.version""",(source,key,v))
            added += 1
        return {"added":added,"duplicates":duplicates}
