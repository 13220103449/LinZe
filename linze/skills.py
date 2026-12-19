"""Index trigger metadata on approval; resolve a single body only after selection."""

import hashlib
import re
from uuid import uuid4

from .memory import norm

GROUPS = (
    ("spc", "亏损分析", "亏损原因", "为什么亏钱", "为什么亏了", "亏损复盘"),
    ("会议纪要", "会议记录", "整理录音", "会议总结"),
    ("伙伴会", "伙伴培训", "晨会讲稿"),
    ("网站部署", "发布网站", "网站上线", "部署网站"),
    ("阅读笔记", "读书笔记", "读后感"),
)


def clean(s):
    return re.sub(r"\s+", " ", norm(s)).removeprefix("任务 ").strip()


def digest(s):
    return hashlib.sha256(clean(s).encode()).hexdigest()


def anchor(s):
    return s[:2]


def triggers(raw):
    values = {clean(s) for s in raw if s.strip()}
    if len(values) > 16 or any(not 2 <= len(s) <= 48 for s in values):
        raise ValueError("2-48 characters per phrase")
    return values


def inferred(text):
    s = clean(text)
    return {term for group in GROUPS if any(x in s for x in group) for term in group}


def configure(c, scope, ident, phrases=None):
    row = c.execute(
        """SELECT s.body,j.goal FROM skills s LEFT JOIN jobs j ON s.source=j.id
        AND s.scope=j.scope WHERE s.id=? AND s.scope=?""",
        (ident, scope),
    ).fetchone()
    if not row:
        raise ValueError("invalid skill")
    c.execute("DELETE FROM routes WHERE scope=? AND skill=?", (scope, ident))
    goal = row["goal"] or ""
    if phrases is not None:
        terms = triggers(phrases)
        if not terms:
            raise ValueError("empty")
    else:
        terms = inferred(goal) or inferred(row["body"])
        if goal:
            terms.add("=" + digest(goal))
    for term in terms:
        key = term if term.startswith("=") else anchor(term)
        c.execute("INSERT INTO routes VALUES(?,?,?,?)", (scope, key, term, ident))


class Router:
    def __init__(self, db):
        self.db = db
        with db.db() as c:
            c.executescript("""CREATE TABLE IF NOT EXISTS routes(
                scope TEXT, prefix TEXT, phrase TEXT, skill INTEGER,
                PRIMARY KEY(scope,prefix,phrase,skill));
                CREATE INDEX IF NOT EXISTS skill_route ON routes(scope,skill);
                CREATE INDEX IF NOT EXISTS skill_list ON skills(scope,id);
                CREATE TABLE IF NOT EXISTS route_version(version INTEGER PRIMARY KEY);""")
            if c.execute("INSERT OR IGNORE INTO route_version VALUES(1)").rowcount:
                for row in c.execute(
                    "SELECT id,scope FROM skills WHERE state='approved'"
                ):
                    configure(c, row["scope"], row["id"])

    def register(self, scope, body, phrases):
        body = body.strip()
        if not 1 <= len(body) <= 700:
            raise ValueError()
        with self.db.db() as c:
            ident = c.execute(
                "INSERT INTO skills VALUES(NULL,?,?,?,'approved')",
                (scope, body, uuid4().hex),
            ).lastrowid
            configure(c, scope, ident, phrases)
        self.db.log(scope, "policy", dict(skill=ident, approve=True))
        return ident

    def route(self, scope, goal, load=False):
        s = clean(goal)
        if s.startswith(("不用技能", "不使用技能", "不要用技能")):
            return {}, []
        with self.db.db() as c:
            direct = re.match(r"^/skill\s+(\d{1,15})(?:\s|$)", s)
            if direct:
                best = {int(direct[1]): "手动指定"}
            else:
                exact = "=" + digest(s)
                keys = {s[i : i + 2] for i in range(len(s) - 1)}
                scores = {}
                keys.add(exact)
                keys = list(keys)
                for start in range(0, len(keys), 400):
                    part = keys[start : start + 400]
                    marks = ",".join("?" for _ in part)
                    rows = c.execute(
                        f"""SELECT r.skill,r.phrase FROM routes r
                        WHERE r.scope=? AND r.prefix IN ({marks}) AND EXISTS
                        (SELECT 1 FROM skills s WHERE s.id=r.skill AND s.scope=r.scope AND s.state='approved')""",
                        [scope, *part],
                    )
                    for ident, phrase in rows:
                        if phrase == exact:
                            match = (1000, "同一任务")
                        elif phrase.isascii() and phrase.isalnum():
                            if not re.search(
                                r"(?<![a-z0-9])" + re.escape(phrase) + r"(?![a-z0-9])",
                                s,
                            ):
                                continue
                            match = (len(phrase), phrase)
                        elif phrase in s:
                            match = (len(phrase), phrase)
                        else:
                            continue
                        scores[ident] = max(match, scores.get(ident, (0, "")))
                if not scores:
                    return {}, []
                maximum = max(v[0] for v in scores.values())
                best = {i: v[1] for i, v in scores.items() if v[0] == maximum}
            if len(best) > 1:
                return {"conflict": sorted(best)[:8]}, []
            ident = next(iter(best))
            if not load:
                if not c.execute(
                    "SELECT 1 FROM skills WHERE id=? AND scope=? AND state='approved'",
                    (ident, scope),
                ).fetchone():
                    return {}, []
                return {"id": ident, "trigger": best[ident]}, []
            row = c.execute(
                "SELECT body FROM skills WHERE id=? AND scope=? AND state='approved'",
                (ident, scope),
            ).fetchone()
            if row:
                return {"id": ident, "trigger": best[ident]}, [row[0]]
            return {}, []
