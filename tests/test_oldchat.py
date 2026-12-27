"""Synthetic fixtures only. No locally installed agent or paid provider is needed."""

import contextlib
import copy
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

from muse import ask_handover as interview
from muse import oldchat as oc
from muse.agent import Agent
from muse.config import DEFAULTS
from muse.handover import scan_and_register
from muse.llm import ScriptedLLM
from muse.server import serve_in_thread
from muse.store import Store


def sql(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(path)) as c:
        c.executescript(text)
        c.commit()


def msg(role, text):
    return (
        json.dumps(
            {
                "type": "message",
                "timestamp": "2026-12-25T12:00:00+08:00",
                "message": {
                    "role": role,
                    "content": [
                        {"type": "thinking", "thinking": "314内部隐藏"},
                        {"type": "text", "text": text},
                    ],
                },
            },
            ensure_ascii=False,
        )
        + "\n"
    )


class TestOldChat(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.home = h = Path(td.name).resolve()
        env = patch.dict(
            os.environ, HOME=str(h), NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost"
        )
        env.start()
        self.addCleanup(env.stop)
        self.oc = f = h / ".openclaw/agents/main/sessions/demo.jsonl"
        f.parent.mkdir(parents=True)
        f.write_text(
            msg("user", "314茶歇最终按蓝桉47人预留。")
            + msg("assistant", "314茶歇我先建议60人。")
            + msg("toolResult", "314不可见工具")
            + msg("system", "314不可见规则")
            + msg("user", "314 密码=hidden123 sk-1234567890abcdef"),
            encoding="utf-8",
        )
        (f.parent / "private.jsonl").write_text(msg("user", "314未授权内容"), encoding="utf-8")
        self.db = h / ".hermes/state.db"
        sql(
            self.db,
            """CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT, role TEXT,content TEXT,timestamp REAL);
        INSERT INTO messages VALUES(1,'hs','user','314团建记得预留二楼。',1314173000),
         (2,'hs','assistant','314团建初稿。',1314173001),(3,'hs','tool','314不可见',1314173003),
         (4,'other','user','314未授权内容',1314173004);""",
        )
        sql(
            h / ".openclaw/agents/support/agent/openclaw-agent.sqlite",
            """
        CREATE VIRTUAL TABLE session_transcript_fts USING fts5(text,session_id UNINDEXED,
        message_id UNINDEXED,role UNINDEXED,timestamp UNINDEXED);
        INSERT INTO session_transcript_fts VALUES ('314画廊改到下午了','ocs','m1','user',1314173000000),
        ('314不可见','ocs','m2','tool',1314173000001);""",
        )
        sql(
            h / ".zcode/cli/db/db.sqlite",
            """
        CREATE TABLE session(id TEXT,time_updated INTEGER,time_deleted INTEGER,parent_id TEXT);
        CREATE TABLE message(id TEXT,session_id TEXT,time_created INTEGER,data TEXT);
        CREATE TABLE part(message_id TEXT,session_id TEXT,data TEXT);
        INSERT INTO session VALUES('zs',1314173000000,NULL,NULL),('gone',1314173000000,15,NULL);
        INSERT INTO message VALUES('m1','zs',1314173000000,'{"role":"user"}');
        INSERT INTO part VALUES('m1','zs','{"type":"text","text":"314附件上传要保留原图"}'),
         ('m1','zs','{"type":"reasoning","text":"314不可见"}'),
         ('m1','zs','{"type":"text","synthetic":true,"text":"314不可见"}');""",
        )
        cat, w = oc.catalogue()
        self.assertEqual(w, [])
        self.keys = {sid: k for k, (_, _, sid, _) in cat.items()}
        self.cfg = copy.deepcopy(DEFAULTS)
        self.cfg.update(
            data_dir=str(h / "data"),
            workspace_dir=str(h / "workspace"),
            allow_shell=False,
            _config_path=str(h / "cfg.json"),
        )
        self.cfg["server"].update(host="127.0.0.1", port=0, access_token="fixture-access")
        self.cfg["llm"].update(base_url="http://127.0.0.1:1/v1", model="fixture", api_key="")
        self.store = Store(self.cfg["data_dir"])
        self.addCleanup(self.store.close)
        self.llm = ScriptedLLM(["林泽测试答复"])
        self.agent = Agent(self.cfg, self.store, self.llm, aux_llm=self.llm)

    def start(self):
        s = serve_in_thread(self.agent, self.cfg, scheduler=False)
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        self.url = "http://127.0.0.1:" + str(s.server_address[1])

    def send(self, q):
        req = urllib.request.Request(
            self.url + "/api/chat",
            json.dumps({"text": q}).encode(),
            headers={
                "Content-Type": "application/json",
                "X-Muse-Token": "fixture-access",
                "Origin": self.url,
            },
        )
        with urllib.request.urlopen(req, timeout=4) as r:
            return json.load(r)

    def allow(self, *sids, model=False):
        oc.choose([self.keys[k] for k in sids], model)

    def test_no_selection(self):
        self.assertFalse(oc.search("314")[0])
        self.assertNotIn("gone", self.keys)
        with self.assertRaises(ValueError):
            oc.choose(["bad"])
        self.assertFalse(oc.config().exists())

    def test_scan_separates_candidates_from_permission(self):
        rows = {r["agent_id"]: r["report"] for r in scan_and_register(self.store)}
        for k in ("openclaw", "hermes", "zcode"):
            self.assertEqual(rows[k]["history"], {"candidate_file": True, "selected_sessions": 0})
        self.assertNotIn("蓝桉", str(rows))
        self.allow("hs")
        again = {r["agent_id"]: r["report"] for r in scan_and_register(self.store)}
        self.assertEqual(again["hermes"]["history"]["selected_sessions"], 1)

    def test_session_role_and_secret_filters(self):
        self.allow("demo")
        s = oc.render(*oc.search("之前我跟 OpenClaw 聊过的314茶歇"))
        for v in ["蓝桉47人", "先建议60人", "旧 AI", "你", "2026-12-25"]:
            self.assertIn(v, s)
        for v in ["未授权内容", "不可见", "内部隐藏", "hidden123", "1234567890abcdef"]:
            self.assertNotIn(v, s)
        self.assertFalse(oc.search("Hermes 314")[0])

    def test_sqlite_formats_and_filtering(self):
        self.allow("hs", "ocs", "zs")
        before = self.db.read_bytes()
        for term, v in [
            ("爱马仕 314", "预留二楼"),
            ("Z Code 314", "保留原图"),
            ("OpenClaw 314", "改到下午"),
        ]:
            s = oc.render(*oc.search(term))
            self.assertIn(v, s)
            self.assertNotIn("未授权内容", s)
            self.assertNotIn("不可见", s)
        self.assertEqual(self.db.read_bytes(), before)
        with contextlib.closing(oc.db(self.db)) as d:
            self.assertEqual(d.execute("PRAGMA query_only").fetchone()[0], 1)

    def test_append_repeat_delete_and_revoke(self):
        self.allow("demo")
        with self.oc.open("a", encoding="utf-8") as f:
            f.write("bad line\n" + msg("user", "茶歇改成52位嘉宾") * 2)
        hits, w = oc.search("茶歇")
        self.assertEqual(sum("52位" in r["text"] for r in hits), 1)
        self.assertTrue(w)
        self.oc.unlink()
        hits, w = oc.search("茶歇")
        self.assertFalse(hits)
        self.assertTrue(w)
        with patch.object(sys, "argv", ["oldchat", "off"]), contextlib.redirect_stdout(io.StringIO()):
            oc.main()
        self.assertFalse(oc.config().exists())

    def test_web_natural_recall_no_storage_no_llm(self):
        self.allow("demo")
        self.start()
        r = self.send("我上次跟 OpenClaw 说的314茶歇最终预留多少人？")
        self.assertTrue(r["oldchat"])
        self.assertIn("蓝桉47人", r["reply"])
        self.assertNotIn("蓝桉", str(self.store.recent_messages(10)))
        self.assertEqual(self.llm.calls, [])
        self.assertNotIn("oldchat", self.send("现在几点了"))

    def test_private_when_login_not_configured(self):
        self.allow("demo")
        self.cfg["server"]["access_token"] = ""
        self.start()
        r = self.send("/查旧聊 OpenClaw 314")
        self.assertNotIn("蓝桉", r["reply"])
        self.assertIn("设置登录凭据", r["reply"])

    def test_opt_in_main_model_and_manual_only(self):
        self.allow("demo", model=True)
        self.start()
        calls = []

        def reply(messages, tools):
            calls.append(tools)
            return {"content": "我查到用户定案[1]", "tool_calls": []}

        self.llm.script = reply
        self.send("/查旧聊 314")
        self.assertFalse(self.llm.calls)
        r = self.send("上次我跟 OpenClaw 谈的314茶歇最终预留多少人？")
        self.assertIn("用户定案", r["reply"])
        self.assertEqual(calls, [None])
        self.assertIn("蓝桉47人", str(self.llm.calls[0]))
        self.assertNotIn("未授权内容", str(self.llm.calls))
        self.assertNotIn("蓝桉", str(self.store.recent_messages(10)))
        self.assertNotIn("蓝桉", str(self.store.list_memories()))

    def test_interview_draft_runs_nothing(self):
        with (
            patch.object(sys, "argv", ["ask", "hermes", "314 茶歇"]),
            patch("subprocess.run") as send,
            contextlib.redirect_stdout(io.StringIO()) as f,
        ):
            interview.main()
        send.assert_not_called()
        self.assertIn("只预览", f.getvalue())

    def test_interview_claims_are_not_delivery(self):
        self.allow("demo")
        inp = {
            "ticket": "T",
            "items": [
                {"kind": "用户定案", "claim": "确认人数", "source": "s1", "quote": "最终按蓝桉47人预留"},
                {"kind": "用户定案", "claim": "确认60人", "source": "s1", "quote": "我先建议60人"},
                {"kind": "交付物", "claim": "已发出报价", "source": "s1", "quote": "我把报价发出去了"},
            ],
        }
        data = interview.unpack(json.dumps({"result": {"payloads": [{"text": json.dumps(inp)}]}}))
        with self.assertRaises(ValueError):
            interview.validate(data, "other", "openclaw", "314 茶歇")
        r = interview.validate(data, "T", "openclaw", "314 茶歇")
        self.assertEqual([len(i["matches"]) for i in r["items"]], [1, 0, 0])
        self.assertFalse(r["control_changed"])
        self.assertEqual(r["status"], "待人工核对")
        self.assertEqual(
            interview.validate({"ticket": "T", "items": []}, "T", "openclaw", "314")["status"],
            "未收到有效条目",
        )

    def test_three_local_interview_processes(self):
        self.allow("demo", "hs", "zs")
        b = self.home / "sample-cli"
        b.mkdir()
        for app in ["openclaw", "hermes", "zcode"]:
            path = b / app
            path.write_text(
                """#!/usr/bin/env python3
import json,sys,re
from pathlib import Path
app=Path(sys.argv[0]).name
args=sys.argv[1:]
if app=="zcode":
    assert args[args.index("--mode")+1]=="plan"
    text=args[args.index("--prompt")+1]
else:
    text=sys.stdin.read()
    if app=="openclaw":
        assert "--deliver" not in args and "--session-key" in args and "--message-file" in args
    else:
        assert "--oneshot" in args and "--query-file" in args
assert "314" in text
assert "蓝桉" not in text
ticket=re.search(r"编号 ([0-9a-f]{16})",text).group(1)
quote={"openclaw":"最终按蓝桉47人预留","hermes":"团建记得预留二楼","zcode":"附件上传要保留原图"}[app]
reply=json.dumps({"ticket":ticket,"items":[{"kind":"用户定案","claim":"模拟回信","source":"s1","quote":quote}]})
print(json.dumps({"result":{"payloads":[{"text":reply}]}}) if app=="openclaw" else reply)
""",
                encoding="utf-8",
            )
            path.chmod(0o700)
            argv = ["ask", app, "314", "--project", str(self.home), "--request"]
            env = {"PATH": str(b) + os.pathsep + os.environ["PATH"]}
            with (
                patch.object(sys, "argv", argv),
                patch.dict(os.environ, env),
                contextlib.redirect_stdout(io.StringIO()) as out,
            ):
                interview.main()
            r = json.loads(out.getvalue())
            self.assertFalse(r["control_changed"])
            self.assertEqual(len(r["items"][0]["matches"]), 1)
            self.assertEqual(r["items"][0]["matches"][0]["role"], "user")
