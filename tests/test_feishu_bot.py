"""Unit tests for the real-time Feishu IM bidirectional bridge (`muse/feishu_bot.py`)."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest.mock import patch

from muse.agent import Agent
from muse.config import DEFAULTS
from muse.feishu_bot import FeishuBotBridge
from muse.llm import ScriptedLLM
from muse.store import Store


class TestFeishuBotBridge(unittest.TestCase):
    def _make(self, tmp: str):
        cfg = json.loads(json.dumps(DEFAULTS))
        cfg["data_dir"] = os.path.join(tmp, "data")
        cfg["workspace_dir"] = os.path.join(tmp, "ws")
        cfg["feishu"] = {"bot_enabled": True, "allowed_open_ids": ["ou_owner"], "conversation_id": 1}
        store = Store(cfg["data_dir"])
        agent = Agent(cfg, store, ScriptedLLM([{"content": "在呢，哥！", "tool_calls": []}]))
        bridge = FeishuBotBridge(agent, cfg)
        bridge._ensure_allowlist()
        return store, agent, bridge

    def test_blocks_stranger_and_bot_self_messages(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, _, bridge = self._make(tmp)
            try:
                with patch("muse.feishu_bot.send_feishu_reply") as mock_send:
                    r1 = bridge.handle_event({"sender_type": "bot", "sender_id": "ou_owner", "message_id": "om_1", "content": "hi"})
                    r2 = bridge.handle_event({"sender_type": "user", "sender_id": "ou_stranger", "message_id": "om_2", "content": "hi"})
                    self.assertFalse(r1["handled"])
                    self.assertEqual(r2["reason"], "sender_not_allowed")
                    mock_send.assert_not_called()
            finally:
                store.close()

    def test_p2p_replies_once_and_deduplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, _, bridge = self._make(tmp)
            try:
                with patch("muse.feishu_bot.send_feishu_reply", return_value=(True, "")) as mock_send:
                    ev = {"sender_type": "user", "sender_id": "ou_owner", "chat_type": "p2p", "message_id": "om_100", "content": "你还在吗"}
                    r1 = bridge.handle_event(ev)
                    r2 = bridge.handle_event(ev)
                    self.assertTrue(r1["replied"])
                    self.assertEqual(r2["reason"], "duplicate")
                    mock_send.assert_called_once()
                    self.assertEqual(mock_send.call_args[0][0], "om_100")
                    self.assertIn("在呢", mock_send.call_args[0][1])
            finally:
                store.close()

    def test_group_requires_mention_and_strips_placeholder(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, _, bridge = self._make(tmp)
            try:
                with patch("muse.feishu_bot.send_feishu_reply", return_value=(True, "")) as mock_send:
                    r_skip = bridge.handle_event({"sender_type": "user", "sender_id": "ou_owner", "chat_type": "group", "message_id": "om_g1", "content": "随便聊聊"})
                    self.assertEqual(r_skip["reason"], "group_no_mention")
                    r_ok = bridge.handle_event({
                        "sender_type": "user", "sender_id": "ou_owner", "chat_type": "group",
                        "message_id": "om_g2", "content": "@_user_1 帮我看看时间",
                        "mentions": [{"id": "ou_bot", "key": "@_user_1"}],
                    })
                    self.assertTrue(r_ok["replied"])
                    mock_send.assert_called_once()
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
