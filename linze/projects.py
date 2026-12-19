"""Local opt-in capture and review. A note never authorizes an action."""
import re
from uuid import uuid4

from .memory import now

STAGES = ("灵感", "调研", "验证", "孵化", "等待", "成长", "归档")
RULES = [
    ("书稿素材", "书稿|第.{1,4}章|小说|情节|写本书"),
    ("承诺", "我答应|我承诺|我回头|我下周会"),
    ("创意", "我想做|我想开发|我想到|有个想法"),
    ("阅读笔记", "读到|读完|书里"),
    ("管理经验", "辅导伙伴|门店复盘"),
    ("思想笔记", "我觉得|我觉着|我认为"),
    ("生活日记", "今天我|我今天"),
]


class Projects:
    def __init__(self, db):
        self.db = db
        with db.db() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS capture(scope TEXT PRIMARY KEY,enabled INTEGER);
                CREATE TABLE IF NOT EXISTS plans(id TEXT PRIMARY KEY,scope TEXT,topic TEXT,
                    step TEXT,minutes INTEGER,stage TEXT,trigger_text TEXT,updated TEXT);
            """)

    def view(self, scope, enabled=None, minutes=120):
        if type(minutes) is not int or not 0 <= minutes <= 1440:
            raise ValueError()
        with self.db.db() as c:
            if type(enabled) is bool:
                c.execute("INSERT OR REPLACE INTO capture VALUES(?,?)", (scope, enabled))
            opt = c.execute("SELECT enabled FROM capture WHERE scope=?", (scope,)).fetchone()
            rows = [dict(r) for r in c.execute(
                "SELECT * FROM plans WHERE scope=? ORDER BY updated DESC", (scope,))]
        active = [r for r in rows if r["stage"] not in ("等待", "归档") and r["minutes"] <= minutes]
        waiting = [r for r in rows if r["stage"]=="等待" and len(r["trigger_text"].strip())>=2]
        if waiting:
            with self.db.db() as c:
                events = c.execute("SELECT ts,goal FROM jobs WHERE scope=? ORDER BY ts DESC LIMIT 100",(scope,)).fetchall()
            for r in waiting:
                r["match"] = next((e["goal"][:150] for e in events if e["ts"]>r["updated"]
                                   and r["trigger_text"].strip().casefold() in e["goal"].casefold()),None)
        return dict(enabled=bool(opt and opt[0]), plans=rows, suggestion=active[-1] if active else None)

    def save(self, scope, topic, step, minutes, stage="灵感", trigger_text="", ident=None, expected=None):
        if (stage not in STAGES or type(minutes) is not int or not 1 <= minutes <= 1440
                or not topic.strip() or not step.strip() or max(map(len,(topic,step,trigger_text)))>500):
            raise ValueError()
        with self.db.db() as c:
            c.execute("BEGIN IMMEDIATE")
            if ident:
                old = c.execute("SELECT updated FROM plans WHERE id=? AND scope=?", (ident,scope)).fetchone()
                if not old or old[0] != expected:
                    raise ValueError("stale")
            else:
                ident = uuid4().hex
            c.execute("INSERT OR REPLACE INTO plans VALUES(?,?,?,?,?,?,?,?)",
                      (ident,scope,topic,step,minutes,stage,trigger_text,now()))
        return ident

    def capture(self, scope, job, goal):
        if goal.startswith(("请分析这条阅读笔记","回忆", "查找", "记住", "任务 ", "更正")):
            return
        if re.search(r"密码|密钥|token|secret|bearer|验证码", goal, re.I):
            return
        with self.db.db() as c:
            if not c.execute("SELECT 1 FROM capture WHERE scope=? AND enabled=1", (scope,)).fetchone():
                return
        for category, pattern in RULES:
            if re.search(pattern, goal):
                self.db.collect(scope, job, category, note="自动收录 · 待复核")
                break
