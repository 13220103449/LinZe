"""Resumable deterministic note processing. No external writes in replayable steps."""
import json
import re
import secrets

ACTION="整理笔记"


def create(c,job,text):
    sentences=[x.strip() for x in re.split(r"[。！？；\n]+",text) if x.strip()]
    if not sentences:
        sentences=[text]
    parts=[]
    for line in sentences:
        if parts and len(parts[-1])+len(line)<650:
            parts[-1]+="\n"+line
        else:
            parts.append(line)
    for i,part in enumerate(parts):
        c.execute("INSERT INTO segments(job,pos,body) VALUES(?,?,?)",(job,i,part))


def claim(c,job,ts):
    pos,body=c.execute("SELECT pos,body FROM segments WHERE job=? AND output IS NULL ORDER BY pos LIMIT 1",(job,)).fetchone()
    lease=secrets.token_hex(16)
    c.execute("UPDATE segments SET lease=? WHERE job=? AND pos=?",(lease,job,pos))
    c.execute("UPDATE dispatch SET until=? WHERE job=?",(ts+45,job))
    return dict(job=job,action=ACTION,body=body,lease=lease,part=pos)


def organize(body):
    buckets={"待办":[],"待核实":[],"资料":[]}
    for line in body.splitlines():
        key="待办" if re.search("需要|安排|记得|跟进|待办|完成|提醒",line) else "待核实" if re.search("是否|可能|待确认|不确定",line) else "资料"
        buckets[key].append(line)
    return json.dumps(buckets,ensure_ascii=False)


def record(c,data,ts):
    job=data["job"]
    row=c.execute("SELECT pos,body FROM segments WHERE job=? AND lease=? AND output IS NULL",
                  (job,data.get("lease"))).fetchone()
    if not row:
        return
    if data.get("ok") is not True or data.get("message")!=organize(row[1]):
        c.execute("UPDATE jobs SET status='failed',result=? WHERE id=?",
                  (json.dumps({"answer":"笔记片段未通过验收"}),job))
        return
    c.execute("UPDATE segments SET output=?,lease=NULL WHERE job=? AND pos=?",(data["message"],job,row[0]))
    total,done=c.execute("SELECT count(*),count(output) FROM segments WHERE job=?",(job,)).fetchone()
    if done<total:
        c.execute("UPDATE dispatch SET until=? WHERE job=?",(ts+900,job))
        c.execute("UPDATE jobs SET status='waiting_node',result=? WHERE id=?",
                  (json.dumps({"partial":True,"answer":f"笔记已处理 {done}/{total} 段"}),job))
        return
    buckets={}
    for r in c.execute("SELECT output FROM segments WHERE job=? ORDER BY pos",(job,)):
        for k,lines in json.loads(r[0]).items():
            buckets.setdefault(k,[]).extend(lines)
    answer="\n\n".join(k+"\n"+"\n".join(dict.fromkeys(v)) for k,v in buckets.items() if v)
    c.execute("UPDATE jobs SET status='completed',result=? WHERE id=?",
              (json.dumps({"answer":answer,"segments":total},ensure_ascii=False),job))
