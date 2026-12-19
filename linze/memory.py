"""One local owner. An append-only ledger, with an optional replaceable retrieval index."""

import json
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def now():
    return datetime.now(timezone.utc).isoformat()


def norm(s):
    return unicodedata.normalize("NFKC", s).casefold().strip()


def terms(s):
    out = set()
    for token in re.findall(r"[a-z0-9_]+|[\u3400-\u9fff]+", norm(s)):
        if token.isascii() or len(token) == 1:
            out.add(token)
        else:
            out.update(token[i : i + 2] for i in range(len(token) - 1))
    return out


class Ledger:
    def __init__(self, path, index=None):
        self.path = Path(path)
        self.index = index
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.db() as con:
            con.executescript("""
            CREATE TABLE IF NOT EXISTS log(seq INTEGER PRIMARY KEY, ts TEXT NOT NULL,
                scope TEXT, kind TEXT, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS facts(id INTEGER PRIMARY KEY, scope TEXT NOT NULL,
                name TEXT NOT NULL, value TEXT, source INTEGER REFERENCES log(seq),
                prev INTEGER REFERENCES facts(id), state TEXT NOT NULL, pinned INTEGER,
                expires TEXT, ts TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS versions ON facts(scope,name,id);
            CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, scope TEXT, goal TEXT,
                status TEXT, result TEXT, ts TEXT, due TEXT);
            CREATE TABLE IF NOT EXISTS skills(id INTEGER PRIMARY KEY, scope TEXT, body TEXT,
                source TEXT UNIQUE, state TEXT);
            """)

    @contextmanager
    def db(self):
        con = sqlite3.connect(self.path, timeout=10)
        con.row_factory = sqlite3.Row
        try:
            with con:
                con.execute("PRAGMA foreign_keys=ON")
                yield con
        finally:
            con.close()

    def log(self, scope, kind, data):
        with self.db() as con:
            return con.execute(
                "INSERT INTO log VALUES(NULL,?,?,?,?)",
                (now(), scope, kind, json.dumps(data, ensure_ascii=False)),
            ).lastrowid

    def logs(self, scope, kind=None, limit=100):
        with self.db() as con:
            rows = con.execute(
                """SELECT * FROM log WHERE scope=? AND (? IS NULL OR kind=?)
                ORDER BY seq DESC LIMIT ?""",
                (scope, kind, kind, limit),
            )
            return [dict(dict(x), payload=json.loads(x["payload"])) for x in rows][::-1]

    def write(
        self,
        scope,
        name,
        value,
        *,
        raw=None,
        pinned=False,
        expires=None,
        expected=None,
        forget=False,
        suggestion=None,
    ):
        name = norm(name)
        value = value.strip()
        if (
            not name
            or len(name) > 96
            or (not value and not forget)
            or len(value) > 4000
        ):
            raise ValueError("invalid fact")
        if expires:
            dt = datetime.fromisoformat(expires)
            if not dt.tzinfo:
                raise ValueError("timezone required")
            expires = dt.astimezone(timezone.utc).isoformat()
        with self.db() as con:
            con.execute("BEGIN IMMEDIATE")
            old = con.execute(
                "SELECT * FROM facts WHERE scope=? AND name=? ORDER BY id DESC LIMIT 1",
                (scope, name),
            ).fetchone()
            prev = old["id"] if old else None
            if expected is not None and expected != (prev or 0):
                raise ValueError("version conflict")
            if forget and not old:
                raise ValueError("unknown fact")
            if suggestion is not None:
                if scope != "private" or not con.execute(
                    "UPDATE suggestions SET state='accepted' WHERE id=? AND name=? AND value=? AND state='pending'",
                    (suggestion,name,value)
                ).rowcount:
                    raise ValueError("stale suggestion")
            ts = now()
            src = con.execute(
                "INSERT INTO log VALUES(NULL,?,?,?,?)",
                (
                    ts,
                    scope,
                    "source",
                    json.dumps(
                        {"name": name, "text": raw or value}, ensure_ascii=False
                    ),
                ),
            ).lastrowid
            ident = con.execute(
                "INSERT INTO facts VALUES(NULL,?,?,?,?,?,?,?,?,?)",
                (
                    scope,
                    name,
                    value,
                    src,
                    prev,
                    "forgotten" if forget else "confirmed",
                    int(pinned),
                    expires,
                    ts,
                ),
            ).lastrowid
        if self.index and not forget:
            try:
                self.index.add(scope, ident, name + " " + value)
            except Exception:
                self.log(scope, "index_error", {"id": ident})
        return ident

    def history(self, scope, name):
        with self.db() as con:
            rows = con.execute(
                """SELECT f.*,l.payload FROM facts f JOIN log l ON f.source=l.seq
               WHERE f.scope=? AND f.name=? ORDER BY f.id DESC""",
                (scope, norm(name)),
            )
            return [dict(dict(x), raw=json.loads(x["payload"])["text"]) for x in rows]

    def restore(self, scope, name, ident, expected):
        item = next(
            x
            for x in self.history(scope, name)
            if x["id"] == ident and x["state"] == "confirmed"
        )
        return self.write(
            scope,
            name,
            item["value"],
            raw="恢复 #" + str(ident),
            pinned=item["pinned"],
            expected=expected,
        )

    def recall(self, scope, q="", *, limit=12, at=None, include_pins=False):
        cutoff = at or now()
        semantic = {}
        if self.index and q and not at:
            try:
                semantic = self.index.find(scope, q)
            except Exception:
                self.log(scope, "index_error", {"action": "search"})
        words = terms(q)
        found = []
        with self.db() as con:
            rows = con.execute(
                """SELECT * FROM facts WHERE id IN
                (SELECT max(id) FROM facts WHERE scope=? AND ts<=? GROUP BY name)
                AND state='confirmed' AND (expires IS NULL OR expires>?)""",
                (scope, cutoff, cutoff),
            )
            for row in rows:
                s = norm(row["name"] + " " + row["value"])
                score = (4 if norm(q) in s else 0) + (
                    3 if row["name"] in norm(q) else 0
                )
                score += len(words & terms(s)) / max(1, len(words)) + semantic.get(
                    row["id"], 0
                )
                if include_pins and row["pinned"]:
                    score += 10
                if score > 0:
                    found.append((score, row["id"], dict(row)))
        return [x[2] for x in sorted(found, reverse=True)[:limit]]

    def backup(self, target):
        dest = sqlite3.connect(target)
        try:
            with self.db() as src:
                src.backup(dest)
        finally:
            dest.close()

    def collect(self, scope, job, category, project="", note=""):
        if category not in ("思想笔记","生活日记","书稿素材","管理经验","创意","承诺","阅读笔记"):
            raise ValueError("category")
        if len(project)>100 or len(note)>2000:
            raise ValueError("length")
        with self.db() as con:
            con.execute("BEGIN IMMEDIATE")
            row=con.execute("SELECT goal,ts FROM jobs WHERE scope=? AND id=?", (scope,job)).fetchone()
            if not row:
                raise ValueError("unknown job")
            data=json.dumps(dict(job=job,original=row["goal"],date=row["ts"],category=category,project=project.strip(),note=note.strip()),ensure_ascii=False)
            old=con.execute("SELECT seq FROM log WHERE scope=? AND kind='material' AND payload=?", (scope,data)).fetchone()
            if old:
                return old[0]
            return con.execute("INSERT INTO log VALUES(NULL,?,?,?,?)",(now(),scope,"material",data)).lastrowid

    def materials(self,scope):
        with self.db() as con:
            return [json.loads(r[0]) for r in con.execute("SELECT payload FROM log WHERE scope=? AND kind='material' ORDER BY seq DESC",(scope,))]
