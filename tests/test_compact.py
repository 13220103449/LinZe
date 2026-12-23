"""Tests for multi-conversation context compaction, /compact command, and history folding."""
import json
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

from muse.agent import Agent
from muse.server import make_handler
from muse.store import Store


class _SummaryLLM:
    model = "summary-fake"

    def chat(self, messages, tools=None, temperature=0.3, max_tokens=800):
        return {"content": "摘要：讨论了项目架构与发布计划。", "tool_calls": []}


class TestCompaction(unittest.TestCase):
    def _make(self):
        td = tempfile.TemporaryDirectory()
        cfg = {
            "bot_name": "林泽", "user_call": "哥",
            "workspace_dir": td.name + "/ws", "data_dir": td.name + "/data",
            "allow_shell": False, "server": {"host": "127.0.0.1", "port": 0, "access_token": ""},
            "history_messages": 20, "max_history_chars_per_msg": 200,
            "llm": {"provider": "openai", "base_url": "http://127.0.0.1:1/v1", "api_key": "", "model": "fake"},
        }
        store = Store(td.name + "/data")
        llm = _SummaryLLM()
        agent = Agent(cfg, store, llm, aux_llm=llm)
        return td, cfg, store, agent

    def test_per_conversation_compact_and_isolation(self):
        td, cfg, store, agent = self._make()
        try:
            cid2 = store.add_conversation("开发讨论")
            for i in range(16):
                store.add_message("user", f"主聊消息 {i}", conversation_id=1)
                store.add_message("user", f"开发消息 {i}", conversation_id=cid2)

            res = agent.compact_conversation(cid2, keep_recent=6)
            self.assertTrue(res["ok"])
            self.assertEqual(res["compressed"], 10)
            self.assertEqual(res["conversation_id"], cid2)
            # Conversation 1 MUST stay completely unaffected!
            self.assertEqual(store.get_setting("summary", {}), {})
            self.assertEqual(len(agent.history_messages(cid2)), 6)
            self.assertEqual(len(agent.history_messages(1)), 16)
        finally:
            td.cleanup()

    def test_oversized_older_history_message_is_folded(self):
        td, cfg, store, agent = self._make()
        try:
            store.add_message("user", "A" * 1200, conversation_id=1)
            store.add_message("user", "最新消息", conversation_id=1)
            hist = agent.history_messages(1)
            self.assertEqual(len(hist), 2)
            self.assertIn("已折叠", hist[0]["content"])
            self.assertLess(len(hist[0]["content"]), 350)
            self.assertEqual(hist[1]["content"], "最新消息")
        finally:
            td.cleanup()

    def test_compact_rest_endpoint_and_slash_command(self):
        td, cfg, store, agent = self._make()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(agent, cfg))
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            cid2 = store.add_conversation("归档测试")
            for i in range(14):
                store.add_message("user", f"消息 {i}", conversation_id=cid2)
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/conversations/compact",
                data=json.dumps({"conversation_id": cid2, "keep_recent": 4}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                data = json.loads(r.read().decode())
            self.assertTrue(data["ok"])
            self.assertEqual(data["compressed"], 10)
            agent._active_cid = cid2
            self.assertIn("摘要", agent.handle_command("/compact 2") or "")
        finally:
            srv.shutdown()
            srv.server_close()
            td.cleanup()


if __name__ == "__main__":
    unittest.main()
