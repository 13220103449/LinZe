"""On-demand local brief. Never send search terms or records to a provider."""
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import json
import shutil
import sqlite3

from .memory import now


def excerpt(text, query):
    start = max(0, text.casefold().find(query)-55) if query else 0
    return ("…" if start else "") + text[start:start+260] + ("…" if len(text)>start+260 else "")


def timeline(rt, scope, ident):
    with rt.db.db() as c:
        c.execute("BEGIN")
        job = c.execute("SELECT ts,status FROM jobs WHERE scope=? AND id=?",(scope,ident)).fetchone()
        if not job:
            raise ValueError()
        rows = c.execute("""SELECT ts,state FROM transitions WHERE job=?
                            ORDER BY seq DESC LIMIT 100""",(ident,)).fetchall()
        events = [dict(at=job[0],state="queued")]
        events.extend(dict(at=ts.replace(" ","T")+"Z",state=state) for ts,state in reversed(rows))
        if events[-1]["state"]!=job[1]:
            events.append(dict(at=None,state=job[1]))
        return events


def daily(rt,scope,ident):
    with rt.db.db() as c:
        rows = c.execute("""SELECT status,count(*) FROM jobs WHERE scope=? AND id<>?
                         GROUP BY status""",(scope,ident))
        counts = Counter(dict(rows))
        review = sum(counts[k] for k in ("failed","paused","interrupted","needs_review","held"))
        pending = sum(counts[k] for k in ("working","queued","waiting_node","dispatched"))
        active = c.execute("SELECT count(*) FROM plans WHERE scope=? AND stage NOT IN ('等待','归档')",(scope,)).fetchone()[0]
    # Windows Python 3.10 may reject non-ASCII strftime patterns.
    local = datetime.now()
    return (f"截至 {local.month:02d}月{local.day:02d}日 {local.hour:02d}:{local.minute:02d}，当前空间有 {pending} 项进行中，"
            f"{review} 项需关注，{active} 个想法可以推进。打开网页「今日简报与搜索」查看详情。")


def overview(rt, life, scope, query=""):
    if not isinstance(query,str) or len(query)>128:
        raise ValueError()
    q = query.strip().casefold()
    today = datetime.now().astimezone().replace(hour=0,minute=0,second=0,microsecond=0)
    since = today.astimezone(timezone.utc).isoformat()
    items = []
    models = {}
    with rt.db.db() as c:
        c.execute("BEGIN")
        counts = Counter()
        for status,n in c.execute("SELECT status,count(*) FROM jobs WHERE scope=? GROUP BY status",(scope,)):
            counts[status] = n
        summary = dict(pending=sum(counts[k] for k in ("working","queued","waiting_node","dispatched")),
                       review=sum(counts[k] for k in ("failed","interrupted","needs_review","paused","held")),
                       today=c.execute("SELECT count(*) FROM jobs WHERE scope=? AND ts>=?",(scope,since)).fetchone()[0])
        result = dict(counts=summary,items=items,date=today.date().isoformat())
        if scope=="private":
            result["health"] = dict(free=shutil.disk_usage(rt.db.path.parent).free,
                locked=rt.settings.locked, live=bool(rt.model),
                halted=bool(c.execute("SELECT halted FROM interlock").fetchone()[0]),
                reserved=c.execute("SELECT count(*) FROM charges WHERE state='reserved'").fetchone()[0])
        # Match visible answer text only, never internal JSON metadata.
        c.create_function("contains_text",1,lambda text: int(q in str(text or "").casefold()))
        clause = """ AND (contains_text(j.goal) OR contains_text(t.title) OR
            contains_text(CASE WHEN json_valid(j.result) THEN json_extract(j.result,'$.answer') END))""" if q else ""
        order = "" if q else "CASE WHEN j.status IN ('paused','failed','interrupted','needs_review','held') THEN 0 WHEN j.status IN ('working','queued','waiting_node','dispatched') THEN 1 ELSE 2 END,"
        rows = c.execute("""SELECT j.*,coalesce(t.title,'默认会话') title,coalesce(t.id,'') chat
            FROM jobs j LEFT JOIN chat_jobs m ON j.id=m.job
            LEFT JOIN chats t ON t.id=m.chat AND t.scope=j.scope
            WHERE j.scope=?""" + clause + " ORDER BY "+order+" j.ts DESC,j.rowid DESC LIMIT 30",(scope,))
        for row in rows:
            try:
                answer = (json.loads(row["result"] or "{}") or {}).get("answer","")
            except (TypeError,ValueError,AttributeError):
                answer = ""
            if row["status"]=="failed" and str(answer).startswith("处理失败，未自动重试。"):
                answer = "请求失败，请核对服务配置和任务记录。"
            items.append(dict(kind="job",title=row["title"],id=row["id"],chat=row["chat"],at=row["ts"],
                              state=row["status"],text=excerpt(row["goal"]+"\n"+str(answer or ""),q)))
        if q:
            for row in c.execute("""SELECT * FROM facts WHERE id IN
                    (SELECT max(id) FROM facts WHERE scope=? AND ts<=? GROUP BY name)
                    AND state='confirmed' AND (expires IS NULL OR expires>?)
                    AND (contains_text(name) OR contains_text(value)) ORDER BY id DESC LIMIT 20""",(scope,now(),now())):
                items.append(dict(kind="memory",title=row["name"],at=row["ts"],text=excerpt(row["value"],q)))
            if scope=="private":
                for row in c.execute("""SELECT l.names,l.stamp,coalesce(m.chat,'') chat FROM library l
                        LEFT JOIN shared_files s ON s.job=l.job AND s.expires>strftime('%s','now')
                        LEFT JOIN chat_jobs m ON m.job=l.job
                        WHERE (l.owner='web' OR s.grant_id IS NOT NULL) AND contains_text(l.names)
                        ORDER BY l.stamp DESC LIMIT 20"""):
                    items.append(dict(kind="file",title="附件",text=excerpt(row["names"],q),chat=row["chat"],
                                      at=datetime.fromtimestamp(row["stamp"],timezone.utc).isoformat()))
        for row in c.execute("""SELECT * FROM plans WHERE scope=? AND stage!='归档'
                AND (contains_text(topic) OR contains_text(step)) ORDER BY updated DESC LIMIT 12""",(scope,)):
            items.append(dict(kind="plan",title=row["topic"],text=excerpt(row["step"],q),at=row["updated"]))
        if not q:
            for raw, in c.execute("""SELECT result FROM jobs WHERE scope=? AND result IS NOT NULL
                    ORDER BY ts DESC,rowid DESC LIMIT 100""",(scope,)):
                try:
                    calls = json.loads(raw)["usage"]["calls"]
                except (TypeError,KeyError,ValueError):
                    continue
                for call in calls:
                    if call.get("replayed") or not call.get("model"):
                        continue
                    key = call["model"]
                    meter = models.setdefault(key,dict(name=key,calls=0,tokens=0,estimated=False,retries=0,measured=0,returned=0,ms=0))
                    meter["calls"] += 1
                    if "duration_ms" in call:
                        meter["measured"] += 1
                        meter["ms"] += call["duration_ms"]
                        meter["returned"] += int(call["returned"])
                    meter["tokens"] += call.get("total",call.get("estimated_total",call.get("estimated_input",0)))
                    meter["estimated"] |= "total" not in call
                    meter["retries"] += bool(call.get("retry_failure"))
            result["models"] = list(models.values())
    if q and scope=="private" and life.path.is_file():
        with closing(sqlite3.connect(life.path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            db.row_factory = sqlite3.Row
            for row in db.execute("""SELECT e.* FROM life_entries e JOIN life_heads h USING(source,key,version)
                    JOIN life_sources s ON s.name=e.source WHERE s.enabled=1 AND h.archived=0
                    AND instr(e.searchable,?)>0 ORDER BY e.at DESC LIMIT 20""",(q,)):
                record = json.loads(life.checked(row))
                items.append(dict(kind="life",title=row["source"]+" · "+row["kind"],at=row["at"],
                                  text=excerpt(json.dumps(record["data"],ensure_ascii=False),q)))
    return result
