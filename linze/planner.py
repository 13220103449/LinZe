"""Owner schedules in UTC+8. No shell commands or automatic external actions."""
import json
import re
from datetime import datetime,timedelta,timezone
from uuid import uuid4

from .memory import now
from .limits import blocked

CN=timezone(timedelta(hours=8))
COMMANDS=("计划列表","执行台账","渠道健康","到期清单")


def field(raw,low,high):
    out=set()
    for part in raw.split(","):
        base,sep,step=part.partition("/")
        stride=int(step) if sep else 1
        if base=="*":
            start,end=low,high
        else:
            a,_,b=base.partition("-")
            start,end=int(a),int(b or a)
        if not low<=start<=end<=high or not 1<=stride<=high+1:
            raise ValueError()
        out.update(range(start,end+1,stride))
    return sorted(out)


def occurrence(expr,after):
    parts=expr.split()
    if len(parts)!=5 or not re.fullmatch(r"[0-9*/ ,\-]{9,100}",expr):
        raise ValueError()
    minutes,hours,days,months,week=[field(x,*r) for x,r in zip(parts,[(0,59),(0,23),(1,31),(1,12),(0,6)])]
    base=datetime.fromtimestamp(after,CN).replace(hour=0,minute=0,second=0,microsecond=0)
    for n in range(366*8+2):
        d=base+timedelta(days=n)
        if d.month not in months:
            continue
        a,b=d.day in days,d.isoweekday()%7 in week
        if not ((a or b) if parts[2]!="*" and parts[4]!="*" else (a and b)):
            continue
        for h in hours:
            for m in minutes:
                t=d.replace(hour=h,minute=m).timestamp()
                if t>after:
                    return t
    raise ValueError()


def stamp(t):
    return datetime.fromtimestamp(t,CN).strftime("%Y-%m-%d %H:%M")


def init(db):
    with db.db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS schedules(id INTEGER PRIMARY KEY,expr TEXT,body TEXT,
          due INTEGER,active INTEGER,UNIQUE(expr,body));
        CREATE TABLE IF NOT EXISTS runs(plan INTEGER,slot INTEGER,job TEXT UNIQUE,
          PRIMARY KEY(plan,slot));
        CREATE INDEX IF NOT EXISTS due_plans ON schedules(active,due);
        CREATE TABLE IF NOT EXISTS transitions(seq INTEGER PRIMARY KEY,job TEXT,ts TEXT,state TEXT);
        CREATE TRIGGER IF NOT EXISTS job_change AFTER UPDATE OF status ON jobs
          WHEN old.status<>new.status BEGIN
          INSERT INTO transitions VALUES(NULL,new.id,datetime('now'),new.status);
          END;
        CREATE TABLE IF NOT EXISTS notices(fact INTEGER,lead INTEGER,job TEXT,PRIMARY KEY(fact,lead));
        """)


def deadlines(c,t):
    for row in c.execute("""SELECT id,name,value FROM facts WHERE id IN
        (SELECT max(id) FROM facts WHERE scope='private' GROUP BY name)
        AND state='confirmed' AND (expires IS NULL OR expires>?) AND
        (name LIKE '%到期%' OR name LIKE '%截止%')""",(now(),)):
        match=re.search(r"(?<!\d)(20\d\d-\d\d-\d\d)(?!\d)",row[2])
        if match and not blocked(row[1]+row[2]):
            try:
                day=datetime.strptime(match[1],"%Y-%m-%d").date()
            except ValueError:
                continue
            yield row[0],(day-t.date()).days,row[1]+" · "+match[1]


def command(c,goal,t):
    if goal=="到期清单":
        return "\n".join(f"{label} · 剩余 {days} 天" for _,days,label in sorted(deadlines(c,t),key=lambda x:x[1]) if days>=0) or "暂无到期事项"
    if goal=="渠道健康":
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='inbox'").fetchone():
            return "当前没有渠道记录"
        rows=c.execute("""SELECT channel,max(ts),sum(delivery IN ('sending','waiting')),
          sum(delivery='unconfirmed'),max(case when delivery='sent' then ts end)
          FROM inbox JOIN jobs ON job=id GROUP BY channel""")
        return "\n".join(f"{k} · 最近入站 {a} · 积压 {b} · 待核实 {d} · 已送达消息的最近入站 {e or '无'}" for k,a,b,d,e in rows) or "暂无收发记录"
    if goal=="执行台账":
        rows=c.execute("""SELECT substr(id,1,8),status,substr(goal,1,65),plan FROM jobs
            LEFT JOIN runs ON runs.job=jobs.id WHERE scope='private' AND
            (plan IS NOT NULL OR goal LIKE '任务 %' OR goal LIKE '设备 %') ORDER BY ts DESC LIMIT 30""")
        return "\n".join(f"{i} · {s} · {g}"+(f" · 计划 #{p}" if p else "") for i,s,g,p in rows) or "暂无执行记录"
    if goal=="计划列表":
        return "\n".join(f"#{i} {stamp(d)} · {expr} · {b}" for i,expr,b,d in c.execute(
            "SELECT id,expr,body,due FROM schedules WHERE active ORDER BY due")) or "暂无计划"
    if goal.startswith("取消计划 "):
        ident=int(goal.split()[1].strip("#"))
        if not 0<ident<2**63:
            raise ValueError()
        return "已取消未来触发" if c.execute("UPDATE schedules SET active=0 WHERE id=? AND active=1",(ident,)).rowcount else "计划不存在"
    if goal.startswith("每天 "):
        _,hm,body=goal.split(maxsplit=2)
        h,m=map(int,hm.split(":"))
        expr=f"{m} {h} * * *"
    else:
        _,*parts,body=goal.split(maxsplit=6)
        expr=" ".join(parts)
    if not body.startswith(("任务 ","提醒 ")) or not body[3:].strip() or blocked(body) or len(body)>1200:
        raise ValueError()
    due=occurrence(expr,t.timestamp())
    c.execute("""INSERT INTO schedules VALUES(NULL,?,?,?,1) ON CONFLICT(expr,body)
        DO UPDATE SET active=1,due=excluded.due WHERE active=0""",(expr,body,due))
    i,d=c.execute("SELECT id,due FROM schedules WHERE expr=? AND body=?",(expr,body)).fetchone()
    return f"计划 #{i} · 下次 {stamp(d)} 北京时间"


def enqueue(c,body):
    job=uuid4().hex
    ts=now()
    notice=body.startswith("提醒 ")
    result=json.dumps({"answer":body[3:]},ensure_ascii=False) if notice else None
    c.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?)",(job,"private",body,"recalled" if notice else "queued",result,ts,ts))
    c.execute("INSERT INTO policy VALUES(?,'eco')",(job,))
    return job


def advance(db,t=None):
    t=t or datetime.now(CN)
    with db.db() as c:
        c.execute("BEGIN IMMEDIATE")
        if c.execute("SELECT halted FROM interlock").fetchone()[0]:
            return
        for i,expr,body,due in c.execute("SELECT id,expr,body,due FROM schedules WHERE active AND due<=? ORDER BY due LIMIT 32",(t.timestamp(),)).fetchall():
            if not c.execute("SELECT 1 FROM runs WHERE plan=? AND slot=?",(i,due)).fetchone():
                busy=c.execute("""SELECT 1 FROM runs JOIN jobs ON runs.job=jobs.id
                    WHERE plan=? AND status IN ('queued','working','held') LIMIT 1""",(i,)).fetchone()
                job=enqueue(c,"提醒 上轮任务仍在进行，本次不重复派单。" if busy else body)
                c.execute("INSERT INTO runs VALUES(?,?,?)",(i,due,job))
            c.execute("UPDATE schedules SET due=? WHERE id=?",(occurrence(expr,t.timestamp()),i))
        if t.hour>=8:
            for ident,days,label in deadlines(c,t):
                if days in (7,3,1,0) and not c.execute("SELECT 1 FROM notices WHERE fact=? AND lead=?",(ident,days)).fetchone():
                    job=enqueue(c,f"提醒 {label} · 剩余 {days} 天")
                    c.execute("INSERT INTO notices VALUES(?,?,?)",(ident,days,job))
