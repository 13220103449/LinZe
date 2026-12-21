"""Persist reservations before dispatch, including background analysis."""
import json
import os
import re
import time
from datetime import datetime

from .budget import Pause, estimate
from .core import ROLES
from .memory import norm


def blocked(text):
    return bool(re.search(r"验证码|一次性密码|短信口令|\b(?:otp|password|bearer)\b|sk-[\w-]{12,}", text, re.I)) or any(
        norm(w) in norm(text) for w in os.getenv("LINZE_LOCAL_ONLY","").split("|") if w.strip()
    )


class Accounts:
    def __init__(self, db):
        self.db = db
        with db.db() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS interlock(id INTEGER PRIMARY KEY,halted INTEGER);
            INSERT OR IGNORE INTO interlock VALUES(1,0);
            CREATE TABLE IF NOT EXISTS charges(id INTEGER PRIMARY KEY,day TEXT,role TEXT,
                tokens INTEGER,cost INTEGER,state TEXT);
            CREATE INDEX IF NOT EXISTS by_day ON charges(day,role);
            """)
        self.daily = int(os.getenv("LINZE_DAY_TOKENS", "0"))
        self.monthly = int(os.getenv("LINZE_MONTH_TOKENS","0"))
        self.money = int(os.getenv("LINZE_MONTH_FEN","0")) * 10000
        self.role_limit = int(os.getenv("LINZE_ROLE_TOKENS","0"))
        self.rate = int(os.getenv("LINZE_YUAN_PER_MILLION","0"))
        if min(self.daily,self.monthly,self.money,self.role_limit,self.rate)<0 or (self.money and not self.rate):
            raise ValueError("Budget needs nonnegative limits and a positive rate for currency caps")

    def near_limit(self):
        day=datetime.now().date().isoformat()
        with self.db.db() as c:
            month,cost,today=c.execute("""SELECT total(tokens),total(cost),total(case when day=? then tokens end)
                FROM charges WHERE day>=?""",(day,day[:7])).fetchone()
        return any(limit and value>=limit*.8 for limit,value in
                   ((self.daily,today),(self.monthly,month),(self.money,cost)))

    def daily_report(self):
        with self.db.db() as c:
            rows=c.execute("""SELECT day,sum(tokens),sum(cost),count(*),sum(state='reserved')
                FROM charges GROUP BY day ORDER BY day DESC LIMIT 14""").fetchall()
        lines=[]
        for day,tokens,cost,count,held in rows:
            price=f" · 估算 ¥{cost/1e6:.4f}" if self.rate else ""
            lines.append(f"{day} · {tokens} Token · {count} 次 · 未结算 {held} 次"+price)
        return "\n".join(lines) or "暂无调用记录"

    def report(self):
        day=datetime.now().date().isoformat()
        with self.db.db() as c:
            rows=c.execute("""SELECT role,sum(tokens),sum(cost),sum(case when day=? then tokens else 0 end),
                sum(state='reserved') FROM charges WHERE day>=? GROUP BY role""",(day,day[:7])).fetchall()
        return "\n".join([
            f"今日 {sum(r[3] for r in rows)}/{self.daily or '不限'} · 本月 {sum(r[1] for r in rows)}/{self.monthly or '不限'} Token",
            (f"估算 ¥{sum(r[2] for r in rows)/1e6:.4f} · 月限额 {self.money/1e6 or '不限'}" if self.rate else "未配置估价"),
            *[f"{r[0]} · 本月 {r[1]} Token · 未结算 {r[4]} 次" for r in rows]])

    def wrap(self, model, default="林泽"):
        if not model:
            return None

        previous = []
        def send(system,data,cap,row):
            raw=json.dumps(data,ensure_ascii=False)
            if blocked(raw):
                raise Pause("命中仅本地规则，未调用模型。")
            if default!="机会分析":
                if previous.count((system,raw))>=2:
                    raise Pause("同一步骤连续重复，已阻止第三次相同请求。")
                previous.append((system,raw))
            role=next((k for k,v in ROLES.items() if system.startswith("你是"+v.description+"。")),default)
            day=datetime.now().date().isoformat()
            n=row["estimated_input"]+cap
            with self.db.db() as c:
                c.execute("BEGIN IMMEDIATE")
                if c.execute("SELECT halted FROM interlock").fetchone()[0]:
                    raise Pause("全局暂停中。")
                month,cost,today,agent=c.execute("""SELECT total(tokens),total(cost),
                    total(case when day=? then tokens end),total(case when role=? then tokens end)
                    FROM charges WHERE day>=?""",(day,role,day[:7])).fetchone()
                for limit,amount,label in [(self.daily,today+n,"今日"),(self.monthly,month+n,"本月"),
                                           (self.role_limit,agent+n,role),(self.money,cost+n*self.rate,"费用")]:
                    if limit and amount>limit:
                        raise Pause(label+"预算不足，已暂停。发送「用量报告」查看。")
                ident=c.execute("INSERT INTO charges VALUES(NULL,?,?,?,?,'reserved')",
                                (day,role,n,n*self.rate)).lastrowid
            # Retain the reservation on transport failure; billing may have occurred.
            started = time.monotonic()
            try:
                obj=model(system,data,cap,row) if getattr(model,"metered",False) is True else model(system,data)
                row["returned"] = True
            except Exception:
                row["returned"] = False
                raise
            finally:
                row["duration_ms"] = round((time.monotonic()-started)*1000)
            used=row.get("total")
            if type(used) is not int or used<=0:
                used=row["estimated_input"]+estimate(json.dumps(obj,ensure_ascii=False))
            with self.db.db() as c:
                c.execute("UPDATE charges SET tokens=?,cost=?,state='settled' WHERE id=?",
                          (used,used*self.rate,ident))
            return obj
        send.metered=True
        return send
