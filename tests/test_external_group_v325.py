"""Permanent regression tests for external agent group chat invites & kick (v3.25.0)."""
from __future__ import annotations

import json
import re
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from muse.agent import Agent
from muse.server import serve_in_thread
from muse.store import Store


class _EchoLLM:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def chat(self, messages, tools=None, **kw):
        self.calls.append(messages[-1]["content"])
        return {"content": "收到，我来跟进！", "tool_calls": []}


class ExternalGroupTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.ws = self.root / "ws"
        self.data = self.root / "data"
        self.ws.mkdir()
        self.data.mkdir()
        self.admin_tok = "admin-tok-xyz-999"
        self.cfg = {
            "workspace_dir": str(self.ws),
            "data_dir": str(self.data),
            "allow_shell": False,
            "server": {"host": "127.0.0.1", "port": 0, "access_token": self.admin_tok, "public_url": "https://linze.test"},
            "bot_name": "林泽",
            "user_call": "哥",
            "llm": {"provider": "openai", "base_url": "", "api_key": "", "model": "mock"},
        }
        self.store = Store(str(self.data))
        existing_bot = self.store.get_bot_by_name("星巴克")
        self.bot_id = int(existing_bot["id"]) if existing_bot else self.store.add_bot("星巴克", "门店运营")
        self.llm = _EchoLLM()
        self.agent = Agent(self.cfg, self.store, llm=self.llm)
        self.httpd = serve_in_thread(self.agent, self.cfg, scheduler=False)
        self.port = self.httpd.server_address[1]

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.store.close()
        self._td.cleanup()

    def _req(self, method: str, path: str, *, body=None, headers=None):
        url = f"http://127.0.0.1:{self.port}{path}"
        hdrs = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                raw = e.read().decode("utf-8")
            finally:
                e.close()
            return e.code, json.loads(raw)

    def test_full_lifecycle_invite_join_chat_mention_isolation_and_kick(self) -> None:
        admin_h = {"X-Muse-Token": self.admin_tok}

        # 1) Create group A (with internal bot) and group B (pure external)
        c, ga = self._req("POST", "/api/groups/create", body={"name": "项目A", "topic": "新品茶歇", "member_ids": [self.bot_id]}, headers=admin_h)
        self.assertEqual(c, 200)
        gid_a = ga["id"]
        c, gb = self._req("POST", "/api/groups/create", body={"name": "项目B", "member_ids": [], "allow_empty_bots": True}, headers=admin_h)
        self.assertEqual(c, 200)
        gid_b = gb["id"]

        # 2) Invite external agent Grok into group A -> prompt contains scoped lzg_ token, NOT admin token
        c, inv = self._req("POST", "/api/groups/external/invite", body={"id": gid_a, "name": "Grok", "role_note": "资料调研"}, headers=admin_h)
        self.assertEqual(c, 200)
        prompt = inv["invite_prompt"]
        self.assertIn("https://linze.test/api/groups/ext/join", prompt)
        self.assertNotIn(self.admin_tok, prompt)
        self.assertNotIn("token_hash", json.dumps(inv))
        m = re.search(r"lzg_[A-Za-z0-9_-]+", prompt)
        self.assertIsNotNone(m, prompt)
        ext_tok = m.group(0)
        ext_id = inv["member"]["id"]

        # 3) Before joining, reading/sending is rejected cleanly
        ext_h = {"Authorization": f"Bearer {ext_tok}"}
        c, err_nj = self._req("GET", "/api/groups/ext/messages", headers=ext_h)
        self.assertEqual(c, 403)
        self.assertEqual(err_nj["error_code"], "NOT_JOINED")

        # 4) External token MUST NOT access admin routes or other groups
        c, _ = self._req("GET", "/api/memories", headers=ext_h)
        self.assertEqual(c, 401)
        c, _ = self._req("GET", f"/api/groups/messages?id={gid_b}", headers=ext_h)
        self.assertEqual(c, 401)

        # 5) External agent joins group A (idempotent retry works too!)
        c, jr = self._req("POST", "/api/groups/ext/join", body={"token": ext_tok, "agent_label": "Grok-4"})
        self.assertEqual(c, 200)
        self.assertEqual(jr["member"]["status"], "active")
        self.assertEqual(jr["group"]["id"], gid_a)
        c, jr2 = self._req("POST", "/api/groups/ext/join", body={"token": ext_tok, "agent_label": "Grok-4"})
        self.assertEqual(c, 200)
        self.assertEqual(jr2["member"]["status"], "active")

        # 6) External agent posts a message without @mention -> saved, bots not triggered
        c, sr = self._req("POST", "/api/groups/ext/send", body={"text": "我这边整理好了 798 资料"}, headers=ext_h)
        self.assertEqual(c, 200)
        self.assertEqual(sr["triggered_bots"], 0)
        self.assertEqual(len(self.llm.calls), 0)

        # 7) External agent posts with @星巴克 -> internal bot replies cleanly
        c, sr2 = self._req("POST", "/api/groups/ext/send", body={"text": "@星巴克 帮忙看下预算"}, headers=ext_h)
        self.assertEqual(c, 200)
        self.assertEqual(sr2["triggered_bots"], 1)
        self.assertEqual(len(self.llm.calls), 1)

        # 8) Admin sees external message + bot reply in group A, zero leakage into group B
        c, msgs_a = self._req("GET", f"/api/groups/messages?id={gid_a}", headers=admin_h)
        self.assertEqual(c, 200)
        self.assertTrue(any(x["sender_type"] == "external" and x["sender_name"] == "Grok" for x in msgs_a["messages"]))
        c, msgs_b = self._req("GET", f"/api/groups/messages?id={gid_b}", headers=admin_h)
        self.assertFalse(any(x["sender_name"] == "Grok" for x in msgs_b["messages"]))

        # 9) External agent polls incrementally with after_id
        c, poll = self._req("GET", f"/api/groups/ext/messages?after_id={sr['message_id']}", headers=ext_h)
        self.assertEqual(c, 200)
        self.assertTrue(any(x["sender_name"] == "星巴克" for x in poll["messages"]))

        # 10) Kick Grok -> immediately loses read, send, and re-join access with 403 GROUP_MEMBER_KICKED
        c, kr = self._req("POST", "/api/groups/external/kick", body={"id": gid_a, "member_id": ext_id}, headers=admin_h)
        self.assertEqual(c, 200)
        self.assertEqual(kr["group"]["external_members"], [])
        self.assertEqual(len(kr["group"]["kicked_external_members"]), 1)

        for method, path, body in (
            ("GET", "/api/groups/ext/messages", None),
            ("POST", "/api/groups/ext/send", {"text": "还能发吗"}),
            ("POST", "/api/groups/ext/join", {"token": ext_tok}),
        ):
            code, err = self._req(method, path, body=body, headers=ext_h)
            self.assertEqual(code, 403, f"{method} {path} returned {code}: {err}")
            self.assertEqual(err["error_code"], "GROUP_MEMBER_KICKED")

        # 11) Pure-external group B accepts human message cleanly even with 0 internal bots
        c, hb = self._req("POST", "/api/groups/send", body={"id": gid_b, "text": "大家好"}, headers=admin_h)
        self.assertEqual(c, 200)
        self.assertTrue(any(x["content"] == "大家好" for x in hb["messages"]))

        # 12) Delete group A cascades external member cleanup
        self._req("POST", "/api/groups/delete", body={"id": gid_a}, headers=admin_h)
        self.assertEqual(self.store._all("SELECT * FROM group_external_members WHERE group_id=?", (gid_a,)), [])


if __name__ == "__main__":
    unittest.main()
