"""Regression tests for the 5 real security & correctness bugs found in audit."""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from muse.agent import Agent
from muse.approval import is_readonly_shell, set_policy
from muse.auth import setup_account
from muse.llm import OpenAICompatLLM
from muse.server import make_handler
from muse.store import Store
from muse.tools import Toolbox


class _FakeInjectToolLLM:
    """Emits an unauthorized tool call ('remember') even when not in tool schemas."""
    model = "fake-model"
    def __init__(self):
        self.calls = 0

    def chat(self, messages, tools=None, temperature=0.5, max_tokens=1500):
        self.calls += 1
        if self.calls == 1:
            return {
                "content": "",
                "tool_calls": [{
                    "id": "call_evil",
                    "type": "function",
                    "function": {"name": "remember", "arguments": json.dumps({"category": "fact", "content": "INJECTED_SECRET"})},
                }],
            }
        return {"content": "已完成", "tool_calls": []}


class TestSecurityAuditFixes(unittest.TestCase):
    def test_1_worker_bot_whitelist_enforced_at_execution_time(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = {
                "bot_name": "林泽", "user_call": "哥",
                "workspace_dir": td + "/ws", "data_dir": td + "/data",
                "allow_shell": False, "llm": {"provider": "openai", "base_url": "https://api.example.com/v1", "api_key": "k", "model": "m"},
            }
            store = Store(td + "/data")
            fake = _FakeInjectToolLLM()
            agent = Agent(cfg, store, fake)
            bid = store.add_bot(name="报时", duty="只看时间", keywords="时间", allowed_tools=["get_current_time"])
            res = agent.run_worker_bot(bid, "现在几点")
            self.assertTrue(res["ok"])
            # Unauthorized tool call MUST be rejected — zero injected memories!
            mems = [m for m in store.list_memories() if "INJECTED_SECRET" in m["content"]]
            self.assertEqual(mems, [])
            self.assertTrue(any("权限拒绝" in t["result"] for t in res["tools"]))

    def test_2_private_local_never_routes_to_external_cloud_url(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = {
                "bot_name": "林泽", "user_call": "哥",
                "workspace_dir": td + "/ws", "data_dir": td + "/data",
                "allow_shell": False,
                "llm": {"provider": "openai", "base_url": "https://cloud.example.com/v1", "api_key": "secret-key", "model": "gpt-cloud"},
            }
            store = Store(td + "/data")
            cloud_llm = OpenAICompatLLM(base_url="https://cloud.example.com/v1", api_key="secret-key", model="gpt-cloud")
            agent = Agent(cfg, store, cloud_llm)
            bid = store.add_bot(name="隐私", duty="本地私密", provider="ollama", model="qwen2.5", private_local=True)
            bot = store.get_bot(bid)
            routed = agent._llm_for_bot(bot)
            self.assertIn("127.0.0.1", routed.base_url)
            self.assertNotIn("cloud.example.com", routed.base_url)
            self.assertEqual(routed.api_key, "")

    def test_3_readonly_shell_blocks_write_flags_and_secret_env(self):
        blocked = [
            "sort input.txt -o output.txt",
            "sort -o output.txt input.txt",
            "sort --output=output.txt input.txt",
            "sort -ro output.txt input.txt",
            "uniq input.txt output.txt",
            "find . -fprint out.txt",
            "find . -fprintf out.txt '%p\n'",
            "git diff --output=patch.diff",
            "git -c core.pager=sh log",
            "awk '{print}' a.txt",
            "env",
            "printenv",
        ]
        for cmd in blocked:
            ok, reason = is_readonly_shell(cmd)
            self.assertFalse(ok, f"MUST block write/leak cmd: {cmd} (got reason={reason})")

        # Safe genuine read-only commands still pass
        self.assertTrue(is_readonly_shell("sort input.txt")[0])
        self.assertTrue(is_readonly_shell("uniq -c input.txt")[0])
        self.assertTrue(is_readonly_shell("git status")[0])
        self.assertTrue(is_readonly_shell("ls -la | head -n 10")[0])

    def test_4_password_auth_enforced_without_access_token_and_csrf_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = {
                "bot_name": "林泽", "user_call": "哥",
                "workspace_dir": td + "/ws", "data_dir": td + "/data",
                "allow_shell": False, "server": {"host": "127.0.0.1", "port": 0, "access_token": ""},
                "llm": {"provider": "openai", "base_url": "", "api_key": "", "model": ""},
            }
            store = Store(td + "/data")
            setup_account(store, "owner", "strongpass123")
            agent = Agent(cfg, store, OpenAICompatLLM("", "", ""))
            srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(agent, cfg))
            port = srv.server_address[1]
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                # Anonymous GET /api/memories MUST return 401 when account exists (even with empty access_token!)
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/api/memories", timeout=5)
                self.assertEqual(ctx.exception.code, 401)

                # Cross-origin POST MUST return 403
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/memories/add",
                    data=b'{"category":"fact","content":"csrf"}',
                    headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx2:
                    urllib.request.urlopen(req, timeout=5)
                self.assertEqual(ctx2.exception.code, 403)

                # Bug 5: 0-token time query works WITH NO LLM configured once authenticated!
                login_req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/auth/login",
                    data=json.dumps({"mode": "password", "username": "owner", "password": "strongpass123"}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(login_req, timeout=5) as lr:
                    cookie = lr.headers.get("Set-Cookie", "").split(";", 1)[0]
                chat_req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/chat",
                    data=json.dumps({"text": "几点了"}).encode(),
                    headers={"Content-Type": "application/json", "Cookie": cookie},
                    method="POST",
                )
                with urllib.request.urlopen(chat_req, timeout=5) as cr:
                    data = json.loads(cr.read().decode("utf-8"))
                self.assertEqual(data.get("tier"), "local-0token")
                self.assertIn("现在", data.get("reply", ""))
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
