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

    def choose(self, system, data, mode):
        from .provider import pictures
        if pictures.get():
            return (self.vision or self.primary), "视觉" if self.vision else "主模型"
        if "brief" in data and "draft" not in data:
            from .core import ROLES
            for role, endpoint in self.specialists.items():
                if system.startswith("你是"+ROLES[role].description+"。"):
                    return endpoint, ROLES[role].description
            if self.strict:
                raise Pause("该专业助手未配置独立模型，已暂停派单。")
        if self.expert and (mode == "deep" or "draft" in data or "revision" in data):
            return self.expert, "专家"
        if self.local and mode=="eco" and "question" in data:
            return self.local, "本机"
        if self.fast and ("roles" in data or ("question" in data and mode == "eco")):
            return self.fast, "快速"
        return self.primary, "主模型"

    def __call__(self, system, data, cap, row):
        model, label = self.choose(system, data, row.get("policy"))
        row["route"] = label
        return model(system, data, cap, row)


class Journal:
    def __init__(self, db):
        self.db = db
        with db.db() as c:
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
        pos = len(meter.calls)
        key = hashlib.sha256(json.dumps([system,data], sort_keys=True).encode()).hexdigest()
        with self.db.db() as c:
            saved = c.execute("SELECT * FROM checkpoints WHERE job=? AND step=?", (job,pos)).fetchone()
        if saved:
            if saved["signature"] != key:
                raise Pause("上下文已改变，旧成果未复用。请新建任务。")
            row = json.loads(saved["usage"])
            row["replayed"] = True
            meter.calls.append(row)
            meter.used += row.get("total", row.get("estimated_total", 0))
            return json.loads(saved["response"])
        reply = meter(system,data)
        with self.db.db() as c:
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
