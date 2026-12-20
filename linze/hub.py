"""Bounded model routing, local delegation and job-local replay."""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from .budget import Pause
from .memory import now


def classify(name):
    for kind, pattern in [
        ("身份", "名字|称呼|昵称|岗位|职业|身份"),
        ("目标", "目标|计划|愿望"),
        ("偏好", "喜欢|偏好|习惯|风格"),
        ("关系", "朋友|家人|同事|上级|伙伴"),
        ("经验", "经验|复盘|方法"),
        ("经历", "经历|事件|经历过"),
        ("观点", "观点|看法"),
    ]:
        if re.search(pattern, name):
            return kind
    return "事实"


def remember(db, scope, match, goal):
    op, name, value = match.groups()
    name, value = name.strip(), value.strip()
    versions = db.history(scope, name)
    old = versions[0] if versions else None
    if old and old["state"] == "confirmed" and (
        not old["expires"] or old["expires"] > now()
    ):
        if old["value"] == value:
            return dict(status="saved", answer=f"已有相同记录 · #{old['id']}")
        if op != "更正":
            return dict(status="conflict", answer=f"{name} 与已有记录 #{old['id']} 冲突，旧值已保留。确认后发送「更正 {name}={value}」。")
    rev = db.write(scope, name, value, raw=goal, expected=old["id"] if old else 0,
                   pinned=bool(old and old["pinned"] and old["state"] == "confirmed"))
    return dict(status="saved", answer=f"已更新 {name} · #{rev} · {classify(name)}")


class Router:
    metered = True

    def __init__(self, primary, fast=None, expert=None, specialists=None, local=None, vision=None):
        self.strict=os.getenv("LINZE_STRICT_ROLES")=="1"
        if self.strict:
            shared={getattr(m,"credential_id",None) for m in (primary,fast,expert,vision,local)}
            for endpoint in (specialists or {}).values():
                credential=getattr(endpoint,"credential_id",None)
                if not credential or credential in shared:
                    raise ValueError("严格模式要求各专业模型配置独立密钥。")
                shared.add(credential)
        self.vision=vision
        self.local = local
        self.specialists = specialists or {}
        self.primary, self.fast, self.expert = primary, fast, expert

    def select(self, system, data, mode, promote=False):
        from .provider import pictures
        if pictures.get():
            return (self.vision or self.primary), "视觉" if self.vision else "主模型", "图片输入"
        if "brief" in data and "draft" not in data:
            from .core import ROLES
            for role, endpoint in self.specialists.items():
                if system.startswith("你是"+ROLES[role].description+"。"):
                    return endpoint, ROLES[role].description, "专业分工"
            if self.strict:
                raise Pause("该专业助手未配置独立模型，已暂停派单。")
        if self.local and mode=="eco" and "question" in data:
            return self.local,"本机","经济模式本机优先"
        q=str(data.get("question",data.get("goal",data.get("brief",""))))
        size=len(json.dumps(data,ensure_ascii=False))
        hard=re.search(r"财务|亏损|核算|报表|人工成本|合同|医疗|用药|法律|权限|审计|部署|生产环境|安全|架构|调试|代码|推理|深度|多步|交叉|对比|分析|计算|风险|debug|security|tax|financial|diagnos",q,re.I)
        review="draft" in data or "revision" in data or "requirements" in data
        if promote or review or mode=="deep" or hard or size>4500:
            reason=("轻量回答未通过" if promote else "验收或返工" if review else
                    "深度模式" if mode=="deep" else "复杂或敏感问题" if hard else "长上下文")
            return (self.expert or self.primary), "专家" if self.expert else "主模型", reason
        if "documents" in data or "tasks" in data:
            return self.primary,"主模型","材料处理或整合"
        if "roles" in data and self.fast:
            return self.fast,"快速","常规拆单"
        if data.get("recent_escalations") and "question" in data:
            return self.primary,"主模型","同类轻量任务连续升级"
        if "question" in data and not data.get("recent_dialogue") and size<1800 and not data.get("approved_methods"):
            simple=2<=len(q.strip())<=90 or re.search(r"翻译|改写|纠错|润色|提取|归类|整理成|摘要|分类",q)
            if simple or mode=="eco":
                if self.local and (mode=="eco" or not self.fast):
                    return self.local,"本机","轻量本机处理"
                if self.fast:
                    return self.fast,"快速","短问答或文本整理"
        return self.primary,"主模型","常规任务或未配置轻量模型"

    def choose(self, system, data, mode):
        return self.select(system,data,mode)[:2]

    def __call__(self, system, data, cap, row):
        model,label,reason=self.select(system,data,row.get("policy"),row.get("promote",False))
        name=getattr(model,"model_name",None)
        row.update(route=label,reason=reason,model=name if isinstance(name,str) else label)
        if label=="快速" and "question" in data and (self.expert or self.primary) is not model:
            row["can_promote"]=True
            system+=' 若问题超出能力，返回 JSON {"escalate":true}，不要猜测。'
            try:
                return model(system,data,cap,row)
            except json.JSONDecodeError:
                return {"escalate":True}
        return model(system,data,cap,row)


class Journal:
    def __init__(self, db):
        self.db = db
        with db.db() as c:
            c.execute("CREATE TABLE IF NOT EXISTS running_steps(job TEXT PRIMARY KEY, attempt TEXT)")
            c.execute("""CREATE TABLE IF NOT EXISTS checkpoints(
                job TEXT,step INTEGER,signature TEXT,response TEXT,usage TEXT,
                PRIMARY KEY(job,step))""")

    def resume(self, scope, ident, mode):
        from .budget import POLICIES
        if mode not in POLICIES:
            raise ValueError()
        with self.db.db() as c:
            c.execute("BEGIN IMMEDIATE")
            changed = c.execute("""UPDATE jobs SET status='queued',result=NULL,due=?
                WHERE scope=? AND id=? AND substr(goal,1,3)='任务 '
                AND status IN ('paused','failed','interrupted')""", (now(), scope, ident))
            if not changed.rowcount:
                raise ValueError("Not resumable")
            c.execute("INSERT OR REPLACE INTO policy VALUES(?,?)", (ident, mode))
        return ident

    def step(self, job, meter, system, data):
        # A failed transport attempt consumes budget, but no checkpoint.
        pos = sum(not row.get("retry_failure") for row in meter.calls)
        key = hashlib.sha256(json.dumps([system,data], sort_keys=True).encode()).hexdigest()
        with self.db.db() as c:
            saved = c.execute("SELECT * FROM checkpoints WHERE job=? AND step=?", (job,pos)).fetchone()
        if saved:
            if saved["signature"] != key:
                raise Pause("上下文已改变，旧成果未复用。请新建任务。")
            try:
                row = json.loads(saved["usage"])
                response = json.loads(saved["response"])
                if not isinstance(response,dict) or not isinstance(row,dict) or "stage" not in row:
                    raise ValueError()
            except (TypeError,ValueError):
                raise Pause("检查点不完整，已暂停。请核对历史后新建任务。") from None
            row["replayed"] = True
            meter.calls.append(row)
            meter.used += row.get("total", row.get("estimated_total", 0))
            return response
        # A process kill during a paid call leaves a marker. Do not automatically
        # retry on startup. A manual resume supersedes the old attempt.
        from uuid import uuid4
        attempt = uuid4().hex
        with self.db.db() as c:
            c.execute("BEGIN IMMEDIATE")
            if not c.execute("SELECT 1 FROM jobs WHERE id=? AND status='working'",(job,)).fetchone():
                raise InterruptedError()
            c.execute("INSERT OR REPLACE INTO running_steps VALUES(?,?)",(job,attempt))
        try:
            reply = meter(system,data)
        except InterruptedError:
            with self.db.db() as c:
                c.execute("DELETE FROM running_steps WHERE job=? AND attempt=?",(job,attempt))
            raise
        with self.db.db() as c:
            c.execute("BEGIN IMMEDIATE")
            if not c.execute("DELETE FROM running_steps WHERE job=? AND attempt=?",(job,attempt)).rowcount:
                raise InterruptedError()
            state=c.execute("SELECT status FROM jobs WHERE id=?",(job,)).fetchone()
            if not state or state[0] not in ("working","paused"):
                raise InterruptedError()
            c.execute("INSERT INTO checkpoints VALUES(?,?,?,?,?)",
                      (job,pos,key,json.dumps(reply),json.dumps(meter.calls[-1])))
        return reply


def installed():
    if sys.platform != "darwin":
        return []
    return [name for name in ("ChatGPT", "Z Code", "ZCode", "Codex")
            if any((root / (name+".app")).is_dir()
                   for root in (Path("/Applications"),Path.home()/"Applications"))]


def consult(text):
    if sys.platform != "darwin" or not text.strip() or len(text)>5000:
        raise Pause("协作需要在 Mac 上运行，任务正文限 5000 字。")
    code = re.search(r"编程|开发|代码|修复|重构|调试|程序|网站|bug|python",text,re.I)
    target = "CODE" if code else "CHAT"
    shortcut = os.getenv("LINZE_SHORTCUT_"+target)
    if not shortcut or shortcut.startswith("-"):
        raise Pause(f"未配置 {target} 快捷指令，未发送内容。")
    with tempfile.TemporaryDirectory() as tmp:
        src, dest = Path(tmp)/"input.txt", Path(tmp)/"result.txt"
        src.write_text(text,encoding="utf-8")
        subprocess.run(["/usr/bin/shortcuts","run",shortcut,"-i",str(src),"-o",str(dest)],
                       timeout=90,check=True,stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                       env={k:os.environ[k] for k in ("HOME","PATH","USER","LANG","TMPDIR") if k in os.environ})
        if not dest.is_file() or dest.is_symlink() or dest.stat().st_size>64000:
            raise Pause("快捷指令未返回可读取的文本。")
        answer=dest.read_text(encoding="utf-8").strip()
        if not answer:
            raise Pause("没有收到文本结果。")
        return dict(status="needs_review",answer=f"外部建议 · {target} · 待核实\n{answer}")
