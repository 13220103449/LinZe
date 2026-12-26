"""Scoped text specialists. Only direct submissions can bind a job to a bot."""
import json
import re
from uuid import uuid4

from .budget import POLICIES
from .core import ROLES
from .memory import norm
from .vault import WARNING, protect

HELP = ("可以创建林泽内部的文字助手。比如「创建 Bot 周报，负责整理项目进度」，"
        "再说「让周报帮我整理这段记录」。也可以在「我的 Bot」旁点 ＋。"
        "助手只能处理交给它的文字，不能自行访问文件、设备或对外发送。")
KIND = r"(?:bot|agent|智能体|机器人|助手)"
EXTERNAL = r"telegram|discord|微信|钉钉|飞书|slack|whatsapp|外部平台|qq机器人"
STALE_ASSIGNMENT = "助手已暂停或设置发生变化。请核对后重新派单。"


def init(db):
    with db.db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS custom_bots(
            id TEXT PRIMARY KEY, scope TEXT NOT NULL, name TEXT NOT NULL,
            slug TEXT NOT NULL, duty TEXT NOT NULL, keyword TEXT NOT NULL,
            budget TEXT NOT NULL, enabled INTEGER NOT NULL, revision INTEGER NOT NULL,
            UNIQUE(scope,slug));
        CREATE TABLE IF NOT EXISTS bot_requests(
            job TEXT PRIMARY KEY, operation TEXT NOT NULL, payload TEXT NOT NULL);
        """)


def listing(c, scope):
    rows = c.execute("""SELECT id,name,duty,keyword,budget,enabled,revision
                        FROM custom_bots WHERE scope=? ORDER BY rowid""", (scope,))
    return [dict(row, enabled=bool(row["enabled"])) for row in rows]


def save(c, scope, *, name, duty, id="", revision=0, keyword="", budget="balanced", enabled=True):
    if not all(isinstance(v, str) for v in (name, duty, keyword, budget, id)):
        raise ValueError()
    name, duty, keyword = name.strip(), duty.strip(), keyword.strip()
    reserved = {"林泽", "linze", "bot", "agent", *ROLES, *(r.description for r in ROLES.values())}
    if (not re.fullmatch(r"[一-鿿a-zA-Z0-9][一-鿿a-zA-Z0-9 _-]{0,23}", name)
            or norm(name) in reserved or not 1 <= len(duty) <= 500
            or (keyword and not 2 <= len(keyword) <= 24)
            or budget not in POLICIES or type(enabled) is not bool or type(revision) is not int
            or any(protect(v) != v for v in (name, duty, keyword))):
        raise ValueError()
    rows = listing(c, scope)
    if any(r["id"] != id and norm(r["name"]) == norm(name) for r in rows):
        raise ValueError()
    values = (name, norm(name), duty, keyword, budget, int(enabled))
    if id:
        changed = c.execute("""UPDATE custom_bots SET name=?,slug=?,duty=?,keyword=?,budget=?,
                               enabled=?,revision=revision+1 WHERE id=? AND scope=? AND revision=?""",
                            (*values, id, scope, revision)).rowcount
        if not changed:
            raise ValueError()
    else:
        if revision or len(rows) >= 32:
            raise ValueError()
        id = "bot_" + uuid4().hex
        c.execute("INSERT INTO custom_bots VALUES(?,?,?,?,?,?,?,?,1)", (id, scope, *values))
    return id


def intent(message, rows):
    text = message.removeprefix("语音聊天 ").strip().rstrip("。！!")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"^(?:林泽[，, ]*)?(?:请你|请)?(?:帮我|给我|为我)?", "", text).strip()
    if re.fullmatch(r"(?:查看|列出|显示)?(?:我的|所有)?\s*(?:bot|agent|助手|智能体)\s*(?:列表|有哪些)?", text, re.I):
        return {"op":"list"}
    if re.match(r"^(?:你)?(?:能不能|会不会|可不可以|可以|能|会|如何|怎么)?(?:帮我|给我)?(?:创建|新建|添加|建)", text) and re.search(KIND, text, re.I):
        if re.search(EXTERNAL, text, re.I):
            return {"op":"external"}
        if re.search(r"[?？]|吗$|么$|能否|可不可以|可以吗|能不能|行不行", text) or text.startswith(("你","如何","怎么","可以","能","会")):
            return {"op":"help"}
        m = re.fullmatch(r"(?:创建|新建|添加|建)\s*(?:一个|个)?\s*([^，,：:。\n]*?)\s*"+KIND+
                         r"\s*(?:叫做|名叫|名字叫|叫|命名为)?\s*([^，,：:。\n]*)(?:[，,：:。\n]+(.*))?", text, re.I|re.S)
        if not m:
            return {"op":"help"}
        before, after, extra = m.groups()
        before = re.sub(r"^(?:专门)?(?:负责|用于|做|叫做|名叫|叫)", "", before).removesuffix("的").strip()
        name = (after or before).strip(" 「」“”\"")
        if not name or (before and after and not extra):
            return {"op":"help"}
        duty = re.sub(r"^(?:以后)?(?:让[他它])?(?:帮我)?(?:专门)?(?:负责)?", "", extra or "").strip()
        if before and after:
            duty = before + ("，" + duty if duty else "")
        return {"op":"create","name":name,"duty":duty or before or name}
    status = re.fullmatch(r"(暂停|启用|恢复)\s*"+KIND+r"\s*(.+)", text, re.I)
    if status:
        for row in rows:
            if norm(row["name"]) == norm(status[2]):
                return dict(op="toggle",name=row["name"],id=row["id"],revision=row["revision"],
                            enabled=status[1]!="暂停")
        return {"op":"unknown"}
    # Preserve the original assignment body, including code spacing and punctuation.
    direct = re.fullmatch(r"(?:林泽[，, ]*)?(?:请你|请)?(?:帮我|给我|为我)?\s*(@|＠|交给|让)\s*(.+)",
                          message.removeprefix("语音聊天 ").strip(), re.S)
    if direct:
        for row in sorted(rows, key=lambda r: -len(r["name"])):
            rest = re.fullmatch(re.escape(row["name"])+r"(?:[，,:：\s]+|帮我|来处理|负责)(.+)",
                                direct[2], re.S|re.I)
            if rest:
                return assign(row, rest[1]) if rest[1].strip() else {"op":"help"}
        if direct[1] in ("@","＠"):
            return {"op":"unknown"}
    if message.startswith(("记住","更正","回忆","查找","我说过","定时","每天","设备 ","/","取消","追加 ","任务 ",
                           "协作 ","语音备忘录","书稿素材","记忆历史","确认记忆","忽略记忆","定稿 ","纠正写法 ",
                           "回退学习 ","恢复学习 ","追问附件 ","附件分析 · ")):
        return None
    if text in ("今日简报","查看外援","团队进度","我的画像","检查更新","更新自己","更新林泽","去更新自己",
                "成长档案","模型用量","最近成果","每日成本","用量报告","今日日程","今天有什么安排",
                "今天有什么安排？","今天的日程","待确认记忆","主动复盘","本周简报","我的设备"):
        return None
    candidates = [r for r in rows if r["enabled"] and r["keyword"] and norm(r["keyword"]) in norm(text)]
    if len(candidates)>1:
        return {"op":"ambiguous"}
    if candidates:
        return assign(candidates[0], message)


def assign(row, text):
    return dict(op="assign", id=row["id"], revision=row["revision"], brief=text.strip())


def bind(c, scope, job, text):
    if text == WARNING or protect(text) != text:
        return
    request = intent(text, listing(c, scope))
    if request:
        c.execute("INSERT INTO bot_requests VALUES(?,?,?)", (job, request["op"], json.dumps(request, ensure_ascii=False)))


def load(c, job, scope):
    row = c.execute("SELECT payload FROM bot_requests WHERE job=?", (job,)).fetchone()
    if not row:
        return None, None
    request = json.loads(row[0])
    if request["op"] in ("assign","toggle"):
        for bot in listing(c, scope):
            if bot["id"] == request["id"] and bot["revision"] == request["revision"] and (bot["enabled"] or request["op"]=="toggle"):
                return request, bot if request["op"]=="assign" else None
        return {"op":"stale"}, None
    return request, None


def assignment_current(c, scope, request):
    return c.execute(
        "SELECT 1 FROM custom_bots WHERE scope=? AND id=? AND revision=? AND enabled=1",
        (scope, request["id"], request["revision"]),
    ).fetchone() is not None


def manage(c, scope, request):
    op = request["op"]
    if op == "help":
        return HELP
    if op == "external":
        return "这里可以创建林泽内部助手，尚未接入第三方平台的机器人部署。"
    if op == "stale":
        return STALE_ASSIGNMENT
    if op == "unknown":
        return "当前分区没有这个助手。请在「我的 Bot」核对名称。"
    if op == "ambiguous":
        return "有多个助手匹配，请用「@助手名 具体任务」指定一个。"
    rows = listing(c, scope)
    if op == "list":
        return "\n".join(["林泽 · 总协调", *(r.description for r in ROLES.values()),
                          *(r["name"] + (" · 已启用" if r["enabled"] else " · 已暂停") for r in rows)])
    name = request["name"]
    found = next((r for r in rows if norm(r["name"]) == norm(name)), None)
    if op == "toggle":
        if not found or found["id"]!=request["id"] or found["revision"]!=request["revision"]:
            return "助手已变更，请核对后重试。"
        save(c, scope, **dict(found,enabled=request["enabled"]))
        return ("已启用" if request["enabled"] else "已暂停") + name + "。"
    if found:
        return "已有同名助手，保留原设置。"
    try:
        save(c, scope, name=name, duty=request["duty"])
    except ValueError:
        return "未创建。请在「我的 Bot」检查名称、职责和数量限制。"
    return f"已在当前分区创建「{name}」。职责为{request['duty']}。发送「@{name} 具体任务」即可派单。"
