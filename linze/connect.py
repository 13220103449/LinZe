"""Optional owner-only text channels. No inbound HTTP listener."""
import asyncio
import base64
import http.client
import json
import os
import secrets
import threading
import time
from uuid import uuid4

from .memory import now
from .vault import secret as credential,protect


class Hub:
    def __init__(self, rt, owners):
        self.rt = rt
        self.owners = owners
        self.status = {}
        self.started = now()
        self.last_sent = {}
        with rt.db.db() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS inbox(
                channel TEXT, sender TEXT, event TEXT, job TEXT UNIQUE,
                delivery TEXT, PRIMARY KEY(channel,sender,event))""")

            c.execute("""CREATE TABLE IF NOT EXISTS delivery_log(
                job TEXT PRIMARY KEY,channel TEXT,state TEXT,stamp TEXT)""")
            c.execute("UPDATE inbox SET delivery='unconfirmed' WHERE delivery='sending'")
            c.execute("""INSERT OR IGNORE INTO delivery_log
                SELECT job,channel,delivery,? FROM inbox WHERE delivery='unconfirmed'""",(now(),))
            self.last_sent.update(c.execute("SELECT channel,max(stamp) FROM delivery_log WHERE state='sent' GROUP BY channel"))

    def receive(self, channel, sender, event, text, direct):
        if (direct is not True or not sender or sender != self.owners.get(channel)
                or not event or not isinstance(text, str) or not 0 < len(text.strip()) <= 12000):
            return None
        with self.rt.db.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT job FROM inbox WHERE channel=? AND sender=? AND event=?",
                            (channel, sender, str(event))).fetchone()
            if row:
                return row[0]
            job = uuid4().hex
            c.execute("INSERT INTO inbox VALUES(?,?,?,?,'waiting')", (channel, sender, str(event), job))
            c.execute("INSERT INTO jobs VALUES(?,?,?,'queued',NULL,?,?)",
                      (job, "private", protect(text.strip()), now(), now()))
            c.execute("INSERT INTO policy VALUES(?,?)", (job, "balanced"))
            return job

    def answer(self, job, timeout=35):
        if not job:
            return
        end = time.monotonic() + timeout
        while True:
            with self.rt.db.db() as c:
                row = c.execute("""SELECT result,status,delivery FROM jobs JOIN inbox
                                 ON jobs.id=inbox.job WHERE jobs.id=?""", (job,)).fetchone()
            if not row or row["delivery"] != "waiting":
                return
            if (row["result"] and row["status"]!="working") or row["status"] in ("cancelled", "interrupted") or time.monotonic() >= end:
                with self.rt.db.db() as c:
                    if not c.execute("UPDATE inbox SET delivery='sending' WHERE job=? AND delivery='waiting'",
                                     (job,)).rowcount:
                        return
                msg = json.loads(row["result"])["answer"] if row["result"] and row["status"]!="working" else (
                    f"任务 {job[:8]} · {row['status']}，请在林泽查看。")
                return msg if len(msg) <= 1200 else msg[:1160] + "…完整内容见林泽。"
            if self.rt.stop.wait(.25):
                return

    def mark(self, job, state):
        with self.rt.db.db() as c:
            if c.execute("UPDATE inbox SET delivery=? WHERE job=? AND delivery='sending'", (state, job)).rowcount:
                channel=c.execute("SELECT channel FROM inbox WHERE job=?",(job,)).fetchone()[0]
                stamp=now()
                c.execute("INSERT INTO delivery_log VALUES(?,?,?,?)",(job,channel,state,stamp))
                if state=="sent":
                    self.last_sent[channel]=stamp

    def deliver(self, job, send):
        text = self.answer(job)
        if text:
            try:
                send(text)
            except Exception:
                self.mark(job, "unconfirmed")
                return
            self.mark(job, "sent")

    def overview(self):
        with self.rt.db.db() as c:
            rows = c.execute("""SELECT channel,delivery,status,substr(job,1,8) AS id
                FROM inbox JOIN jobs ON jobs.id=inbox.job ORDER BY jobs.ts DESC LIMIT 15""")
            health={}
            for channel in self.owners:
                last,pending,stale,unknown=c.execute("""SELECT max(ts),
                    count(case when delivery in ('waiting','sending') then 1 end),
                    count(case when delivery in ('waiting','sending') and
                      julianday(ts)<julianday('now','-5 minutes') then 1 end),
                    count(case when delivery='unconfirmed' then 1 end)
                    FROM inbox JOIN jobs ON job=id WHERE channel=?""",(channel,)).fetchone()
                health[channel]=dict(started=self.started,last=last,sent=self.last_sent.get(channel),
                                     pending=pending,stale=stale,unknown=unknown)
            return dict(channels=dict(self.status),health=health,messages=[dict(r) for r in rows])


def feishu(h):
    import lark_oapi as lark
    from lark_oapi.api.im.v1 import ReplyMessageRequest, ReplyMessageRequestBody

    app, secret = os.environ["FEISHU_APP_ID"], credential("FEISHU_APP_SECRET")
    client = lark.Client.builder().app_id(app).app_secret(secret).build()

    def handle(data):
        e = data.event
        m = e.message
        if m.message_type != "text" or e.sender.sender_type != "user":
            return
        job = h.receive("feishu", e.sender.sender_id.open_id, m.message_id,
                        json.loads(m.content).get("text"), m.chat_type == "p2p")
        if not job:
            return

        def send(text):
            body = ReplyMessageRequestBody.builder().msg_type("text").content(
                json.dumps({"text": text}, ensure_ascii=False)).build()
            req = ReplyMessageRequest.builder().message_id(m.message_id).request_body(body).build()
            if not client.im.v1.message.reply(req).success():
                raise OSError()

        threading.Thread(target=h.deliver, args=(job, send), daemon=True).start()

    events = lark.EventDispatcherHandler.builder("", "").register_p2_im_message_receive_v1(handle).build()
    lark.ws.Client(app, secret, event_handler=events).start()


def qq(h):
    import botpy

    class Bot(botpy.Client):
        async def on_c2c_message_create(self, message):
            sender = message.author.user_openid
            job = h.receive("qq", sender, message.id, message.content, True)
            text = await asyncio.to_thread(h.answer, job)
            if text:
                try:
                    await message._api.post_c2c_message(openid=sender, msg_type=0,
                                                        msg_id=message.id, content=text)
                except Exception:
                    h.mark(job, "unconfirmed")
                    return
                h.mark(job, "sent")

    Bot(intents=botpy.Intents(public_messages=True)).run(
        appid=os.environ["QQ_APP_ID"], secret=credential("QQ_SECRET"))


def ilink(action, **data):
    conn = http.client.HTTPSConnection("ilinkai.weixin.qq.com", timeout=55)
    try:
        data["base_info"] = {"channel_version": "3.0.0-beta-1"}
        headers = {"Authorization": "Bearer " + credential("WEIXIN_TOKEN"),
                   "AuthorizationType": "ilink_bot_token", "Content-Type": "application/json",
                   "iLink-App-Id": "bot", "iLink-App-ClientVersion": str(3 << 16),
                   "X-WECHAT-UIN": base64.b64encode(str(secrets.randbits(32)).encode()).decode()}
        conn.request("POST", "/ilink/bot/" + action, json.dumps(data).encode(), headers)
        resp = conn.getresponse()
        if resp.status != 200:
            raise OSError()
        raw = resp.read(4*1024*1024)
        out = json.loads(raw or b"{}")
        if out.get("ret", 0) or out.get("errcode", 0):
            raise OSError()
        return out
    finally:
        conn.close()


def wx_event(h, m):
    if (m.get("message_type") != 1 or m.get("group_id") or not m.get("context_token")
            or m.get("message_state", 2) != 2):
        return
    items = m.get("item_list", [])
    if len(items) != 1 or items[0].get("type") != 1:
        return
    sender = m.get("from_user_id")
    job = h.receive("weixin", sender, m.get("message_id"),
                    items[0].get("text_item", {}).get("text"), True)
    if job:
        def send(text):
            ilink("sendmessage", msg=dict(to_user_id=sender, from_user_id="", client_id=job,
                  message_type=2, message_state=2, context_token=m["context_token"],
                  item_list=[dict(type=1, text_item=dict(text=text))]))
        h.deliver(job, send)


def weixin(h):
    cursor = ""
    while not h.rt.stop.is_set():
        try:
            page = ilink("getupdates", get_updates_buf=cursor)
            h.status["weixin"] = "轮询中"
            for msg in page.get("msgs", []):
                wx_event(h, msg)
            cursor = page.get("get_updates_buf", cursor)
            h.rt.stop.wait(.5)
        except (OSError, ValueError, http.client.HTTPException):
            h.status["weixin"] = "连接异常，等待重试"
            h.rt.stop.wait(30)


def start(rt, channels):
    owners = {name: os.environ[name.upper()+"_OWNER"].strip() for name in channels}
    if not all(owners.values()):
        raise ValueError("缺少绑定账号")
    h = Hub(rt, owners)

    def run(name):
        asyncio.set_event_loop(asyncio.new_event_loop())
        try:
            h.status[name] = "已启动，待验证"
            {"qq": qq, "feishu": feishu, "weixin": weixin}[name](h)
            h.status[name] = "已停止"
        except Exception as exc:
            h.status[name] = "启动或运行失败 · " + type(exc).__name__

    for name in owners:
        threading.Thread(target=run, args=(name,), daemon=True).start()
    return h
