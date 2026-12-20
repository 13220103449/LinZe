"""Local evidence for bounded writing preferences. No generated instructions run here."""
import json
import os
import re
from .memory import now, norm
from .limits import blocked
from .skills import GROUPS

STYLES={
    "时长": {"十分钟以内":r"(?:10|十)\s*分钟(?:内|以内|之内)?"},
    "语气": {"口语化":r"口语化|像我说话|别太官方|别有ai味", "正式表达":r"正式一点|正式表达|公文风"},
    "篇幅": {"精简":r"精简|简短|太长了|少写点","详细":r"详细一点|展开讲|详细写"},
    "结构": {"分点列出":r"分点|列清单|分条写","连贯段落":r"不要分点|整段写|不分条"},
    "顺序": {"先复盘再安排":r"先复盘.{0,16}再安排|先回顾.{0,16}再讲"},
    "格式": {"表格呈现":r"用表格|做成表格","纯文字":r"纯文字|不要表格"},
}
TOPICS=GROUPS+(("推文","宣传文案"),("工作邮件","回复邮件"),("书稿","小说"),("周报","月报"))


def topic(goal):
    hits=[group[0] for group in TOPICS if any(x in norm(goal) for x in group)]
    return hits[0] if len(hits)==1 else None


def styles(text):
    text=norm(text)
    result={}
    for key,options in STYLES.items():
        matches=[value for value,pattern in options.items()
                 if re.search(r"(?<!不要)(?<!不用)(?<!别)(?<!不)(?:"+pattern+")",text)]
        if len(matches)==1:
            result[key]=matches[0]
    return result


def init(db):
    with db.db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS route_history(job TEXT PRIMARY KEY,scope TEXT,topic TEXT,
            promoted INTEGER,stamp TEXT);
        CREATE INDEX IF NOT EXISTS route_recent ON route_history(scope,topic,stamp);
        CREATE TABLE IF NOT EXISTS training_outcomes(job TEXT,habit INTEGER,passed INTEGER,
            PRIMARY KEY(job,habit));
        CREATE TABLE IF NOT EXISTS examples(scope TEXT,topic TEXT,kind TEXT,value TEXT,source TEXT,
            stamp TEXT,PRIMARY KEY(scope,topic,kind,source));
        CREATE INDEX IF NOT EXISTS example_lookup ON examples(scope,topic,kind,stamp);
        CREATE TABLE IF NOT EXISTS habits(id INTEGER PRIMARY KEY,scope TEXT,topic TEXT,kind TEXT,
            value TEXT,stamp TEXT,source TEXT,active INTEGER);
        CREATE INDEX IF NOT EXISTS habits_lookup ON habits(scope,topic,active);
        CREATE TABLE IF NOT EXISTS habit_freeze(scope TEXT,topic TEXT,kind TEXT,
            PRIMARY KEY(scope,topic,kind));
        CREATE TABLE IF NOT EXISTS learning_feedback(job TEXT PRIMARY KEY,source TEXT,response TEXT);
        """)


def enabled():
    return os.getenv("LINZE_LEARN","1")=="1"


def record(c,scope,goal,source,values):
    name=topic(goal)
    if not enabled() or not name or blocked(goal):
        return
    for kind,value in values.items():
        if not c.execute("INSERT OR IGNORE INTO examples VALUES(?,?,?,?,?,?)",
                         (scope,name,kind,value,source,now())).rowcount:
            continue
        args=(scope,name,kind)
        if c.execute("SELECT 1 FROM habit_freeze WHERE scope=? AND topic=? AND kind=?",args).fetchone():
            continue
        examples=[r[0] for r in c.execute("""SELECT value FROM examples WHERE scope=? AND topic=? AND kind=?
                            ORDER BY stamp DESC,rowid DESC LIMIT 5""",args)]
        current=c.execute("SELECT value FROM habits WHERE scope=? AND topic=? AND kind=? AND active=1",args).fetchone()
        # Two independent consecutive examples and a strict majority over recent examples.
        if examples[:2]!=[value,value] or examples.count(value)*2<=len(examples) or (current and current[0]==value):
            continue
        c.execute("UPDATE habits SET active=0 WHERE scope=? AND topic=? AND kind=?",args)
        c.execute("INSERT INTO habits VALUES(NULL,?,?,?,?,?,?,1)",(*args,value,now(),source))


def observe(c,scope,goal,job):
    if goal.removeprefix("任务 ").startswith(("请分析这条阅读笔记","根据书名和位置","不用技能","不使用技能","不要用技能","附件分析","追问附件","协作 ","/skill ","语音聊天 ")) or re.search("这次|本次|仅限|临时|只需这回",goal):
        return
    record(c,scope,goal,job,styles(goal))


def methods(db,scope,goal):
    name=topic(goal)
    if not enabled() or not name or goal.removeprefix("任务 ").startswith(("请分析这条阅读笔记","根据书名和位置","不用技能","不使用技能","不要用技能","/skill ")):
        return []
    override=styles(goal)
    with db.db() as c:
        rows=c.execute("SELECT id,kind,value FROM habits WHERE scope=? AND topic=? AND active=1 ORDER BY id",(scope,name))
        return [(r[0],r[2]) for r in rows if r[1] not in override]


def command(db,scope,job,goal):
    if goal not in ("成长档案","模型用量","最近成果") and not goal.startswith(("定稿 ","纠正写法 ","回退学习 ","恢复学习 ")):
        return None
    with db.db() as c:
        c.execute("BEGIN IMMEDIATE")
        if goal=="成长档案":
            checks=c.execute("""SELECT count(*),coalesce(sum(passed),0) FROM training_outcomes o
                JOIN habits h ON h.id=o.habit WHERE h.scope=?""",(scope,)).fetchone()
            rows=c.execute("SELECT id,topic,kind,value,active FROM habits WHERE scope=? ORDER BY id DESC LIMIT 30",(scope,))
            count=c.execute("SELECT count(DISTINCT source) FROM examples WHERE scope=?",(scope,)).fetchone()[0]
            lines=[f"#{i} {t} · {k} · {v} · {'使用中' if a else '历史'}" for i,t,k,v,a in rows]
            return ("学习开启" if enabled() else "学习关闭")+f" · {count} 份样本 · 团队验收关联 {checks[1]}/{checks[0]}\n"+("\n".join(lines) or "尚无稳定偏好。")
        if goal in ("最近成果","模型用量"):
            rows=c.execute("""SELECT id,goal,result FROM jobs WHERE scope=? AND status='completed'
                          ORDER BY ts DESC,rowid DESC LIMIT 30""",(scope,))
            lines=[]
            for ident,title,raw in rows:
                result=json.loads(raw or "{}")
                if goal=="最近成果":
                    if topic(title) and not title.startswith(("附件分析","追问附件","协作 ")):
                        lines.append(ident[:10]+" · "+title[:52])
                else:
                    for row in result.get("usage",{}).get("calls",[]):
                        if row.get("route") and not row.get("replayed"):
                            lines.append(f"{ident[:10]} · {row['route']} · {row.get('model','')} · {row.get('reason','')} · {row.get('total',row.get('estimated_total','未知'))} Token")
            return "\n".join(lines[:20]) or "暂无匹配记录。"
        if not enabled():
            return "学习已关闭。"
        prev=c.execute("SELECT response FROM learning_feedback WHERE job=?",(job,)).fetchone()
        if prev:
            return prev[0]
        m=re.fullmatch(r"(回退|恢复)学习 #?(\d{1,15})",goal)
        if m:
            r=c.execute("SELECT topic,kind,active FROM habits WHERE id=? AND scope=?",(m[2],scope)).fetchone()
            if not r:
                return "未找到学习编号。"
            args=(scope,r[0],r[1])
            if m[1]=="恢复":
                c.execute("DELETE FROM habit_freeze WHERE scope=? AND topic=? AND kind=?",args)
                reply="已允许继续学习该项。"
            elif r[2]:
                c.execute("UPDATE habits SET active=0 WHERE id=?",(m[2],))
                c.execute("""UPDATE habits SET active=1 WHERE id=(SELECT max(id) FROM habits
                             WHERE scope=? AND topic=? AND kind=? AND id<?)""",(*args,m[2]))
                c.execute("INSERT OR IGNORE INTO habit_freeze VALUES(?,?,?)",args)
                reply="已退回上一版并暂停该项学习。"
            else:
                return "该版本已停用。"
            source=m[2]
        else:
            m=re.fullmatch(r"(定稿|纠正写法) ([a-f0-9]{10}) (.+)",goal,re.S)
            if not m or blocked(goal):
                return "请发送「最近成果」，然后用「纠正写法 十位编号 口语化」或「定稿 十位编号 修改后的正文」。"
            rows=c.execute("""SELECT id,goal,result FROM jobs WHERE scope=? AND status='completed'
                            AND id LIKE ? LIMIT 2""",(scope,m[2]+"%")).fetchall()
            if len(rows)!=1 or not topic(rows[0][1]) or rows[0][1].startswith(("附件分析","追问附件","协作 ")):
                return "找不到唯一的可学习成果。"
            source,title,raw=rows[0]
            before=json.loads(raw)["answer"]
            final=m[3].strip()
            values={}
            if m[1]=="定稿":
                if len(before)>=40 and len(final)>=15:
                    if len(final)<len(before)*.7:
                        values["篇幅"]="精简"
                    elif len(final)>len(before)*1.5:
                        values["篇幅"]="详细"
                def bullets(s):
                    return len(re.findall(r"(?m)^\s*(?:[-*•]|\d+[、.])\s*",s))>=2
                if bullets(before)!=bullets(final):
                    values["结构"]="分点列出" if bullets(final) else "连贯段落"
            else:
                values=styles(final)
            if not values:
                return "没有识别出可复用的写法差异。"
            record(c,scope,title,"edit-"+source,values)
            reply="本次识别到 "+ "、".join(values.values())+"。同一原稿只计一次，可查看「成长档案」。"
        c.execute("INSERT INTO learning_feedback VALUES(?,?,?)",(job,source,reply))
        return reply


# Only these reviewed checks can be promoted; never save free-form model text as instructions.
CHECKS={
    "数据核对":("核对数据来源和统计口径，标明缺失值。",r"数据来源|统计口径|核对数据|引用来源"),
    "行动计划":("列明负责人、时间和验收条件。",r"负责人|验收条件|截止时间"),
    "发布检查":("列出兼容测试和回滚方案。",r"回滚|兼容测试"),
    "阅读依据":("标明原文位置，区分原文与推断。",r"标明页码|原文位置|区分原文"),
}


def review(c,scope,goal,job,result,habits):
    if not enabled() or not goal.startswith("任务 ") or blocked(goal):
        return
    if result["status"] not in ("completed","needs_review"):
        return
    passed=int(result["status"]=="completed")
    for ident,_ in habits:
        c.execute("INSERT OR IGNORE INTO training_outcomes VALUES(?,?,?)",(job,ident,passed))
        if passed:
            continue
        scores=[r[0] for r in c.execute("""SELECT passed FROM training_outcomes
                    WHERE habit=? ORDER BY rowid DESC LIMIT 2""",(ident,))]
        if scores==[0,0]:
            row=c.execute("SELECT topic,kind FROM habits WHERE id=? AND scope=? AND active=1",
                          (ident,scope)).fetchone()
            if row:
                c.execute("UPDATE habits SET active=0 WHERE id=?",(ident,))
                c.execute("""UPDATE habits SET active=1 WHERE id=(SELECT max(id) FROM habits
                       WHERE scope=? AND topic=? AND kind=? AND id<?)""",(scope,*row,ident))
                c.execute("INSERT OR IGNORE INTO habit_freeze VALUES(?,?,?)",(scope,*row))
    if not passed or goal[3:].startswith(("不用技能","不使用技能","不要用技能","/skill ")):
        return
    reasons=[e["reason"] for e in result.get("events",[]) if e["stage"]=="reviewed" and not e["ok"]]
    values={key:text for key,(text,pattern) in CHECKS.items()
            if any(re.search(pattern,reason) for reason in reasons)}
    record(c,scope,goal,job,values)


def avoid_fast(db,scope,goal):
    name=topic(goal)
    if not enabled() or not name:
        return False
    with db.db() as c:
        recent=c.execute("""SELECT promoted FROM route_history WHERE scope=? AND topic=?
            AND julianday(stamp)>julianday('now','-7 days') ORDER BY stamp DESC,rowid DESC LIMIT 2""",
            (scope,name))
        return [r[0] for r in recent]==[1,1]


def routing_result(c,scope,goal,job,calls):
    if not enabled() or not topic(goal) or not calls or goal.startswith("任务 "):
        return
    first=calls[0]
    if not first.get("can_promote") and first.get("reason")!="同类轻量任务连续升级":
        return
    c.execute("INSERT OR IGNORE INTO route_history VALUES(?,?,?,?,?)",
              (job,scope,topic(goal),int(any(r.get("promote") for r in calls)),now()))
