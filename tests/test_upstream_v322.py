"""Tests for LinZe v3.22.0 verified upstream ports.

Covers:
1. OpenMausBot v0.1.223: `read_file_lines`, `edit_file` (exact match, backup, atomic), `welcome.json`
2. OpenClaw v2026.12.18: `/btw` & `/side` isolated side-question channel, cron suggestions
3. Hermes Agent Desktop: file version history, unified diff & safe reversible restore
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from muse import __version__
from muse.agent import Agent
from muse.approval import set_policy
from muse.router import select_tool_names
from muse.routes_content import handle_content_get, handle_content_post
from muse.store import Store
from muse.tools import Toolbox


class _MockLLM:
    def chat(self, messages, tools=None, **kw):
        last = messages[-1]["content"] if messages else ""
        return {"content": f"SIDE_ANSWER:{last[:30]}", "tool_calls": []}


class TestUpstreamV322(unittest.TestCase):
    def _env(self):
        td = tempfile.TemporaryDirectory()
        cfg = {
            "workspace_dir": str(Path(td.name) / "ws"),
            "data_dir": str(Path(td.name) / "data"),
            "allow_shell": True,
            "server": {"host": "127.0.0.1", "port": 0, "access_token": ""},
            "bot_name": "林泽",
            "user_call": "哥",
            "llm": {"provider": "openai", "base_url": "", "api_key": "", "model": "mock"},
        }
        store = Store(cfg["data_dir"])
        set_policy(store, "autonomous")
        tb = Toolbox(cfg, store)
        agent = Agent(cfg, store, llm=_MockLLM(), toolbox=tb)
        return td, cfg, store, tb, agent

    def test_partial_edit_line_read_and_version_diff_restore(self):
        self.assertGreaterEqual(tuple(int(x) for x in __version__.split(".")[:3]), (3, 22, 0))
        td, cfg, store, tb, agent = self._env()
        try:
            f = tb.workspace / "app.py"
            f.write_text("line1\nline2\nOLD_VAL = 1\nline4\n", encoding="utf-8")

            # Router wakes both new tools
            woken = select_tool_names("帮我局部修改代码文件 app.py", set(tb.tools.keys()))
            self.assertIn("read_file_lines", woken)
            self.assertIn("edit_file", woken)

            # L0 line-range read
            lr = tb.execute("read_file_lines", {"path": "app.py", "start_line": 2, "end_line": 3})
            self.assertTrue(lr["ok"])
            self.assertIsNone(lr["pending_id"])
            ldata = json.loads(lr["result"])
            self.assertIn("2: line2", ldata["content"])
            self.assertIn("3: OLD_VAL = 1", ldata["content"])

            # L1 partial edit auto-runs with backup & atomic replace
            er = tb.execute("edit_file", {"path": "app.py", "old_text": "OLD_VAL = 1", "new_text": "NEW_VAL = 42"})
            self.assertTrue(er["ok"])
            self.assertIsNone(er["pending_id"])
            self.assertIn("NEW_VAL = 42", f.read_text(encoding="utf-8"))

            # Ambiguous match fails cleanly without touching file
            bad = tb.execute("edit_file", {"path": "app.py", "old_text": "line", "new_text": "X"})
            self.assertFalse(bad["ok"])
            self.assertEqual(bad["error_type"], "ambiguous_match")

            # Self-edit approval boundary still hard-blocked as L3!
            blk = tb.execute("edit_file", {"path": "muse/approval.py", "old_text": "a", "new_text": "b"})
            self.assertIsNotNone(blk["pending_id"])

            # Hermes version history, diff, and reversible restore
            c1, vers = handle_content_get("/api/files/versions", {"path": ["app.py"]}, cfg, store, agent)
            self.assertEqual(c1, 200)
            self.assertEqual(len(vers["versions"]), 1)
            bak_rel = vers["versions"][0]["backup_rel"]

            c2, df = handle_content_get("/api/files/diff", {"path": ["app.py"], "backup": [bak_rel]}, cfg, store, agent)
            self.assertEqual(c2, 200)
            self.assertIn("-OLD_VAL = 1", df["diff"])
            self.assertIn("+NEW_VAL = 42", df["diff"])

            c3, rst = handle_content_post("/api/files/restore", {"path": "app.py", "backup": bak_rel}, cfg, store, agent)
            self.assertEqual(c3, 200)
            self.assertTrue(rst["ok"])
            self.assertIn("OLD_VAL = 1", f.read_text(encoding="utf-8"))
        finally:
            td.cleanup()

    def test_side_question_btw_does_not_pollute_chat_history(self):
        td, cfg, store, _, agent = self._env()
        try:
            store.add_message("user", "主线程消息")
            before_n = len(store.recent_messages(50))
            ans = agent.handle_command("/btw 刚才说的是啥", conversation_id=1)
            self.assertIn("旁路快问", ans)
            self.assertIn("SIDE_ANSWER", ans)
            # Primary chat history count MUST remain completely unchanged!
            self.assertEqual(len(store.recent_messages(50)), before_n)

            # REST endpoint too
            c, r = handle_content_post("/api/chat/side", {"question": "顺便问下", "conversation_id": 1}, cfg, store, agent)
            self.assertEqual(c, 200)
            self.assertFalse(r["persisted"])
            self.assertEqual(len(store.recent_messages(50)), before_n)
        finally:
            td.cleanup()

    def test_cron_suggestions_and_custom_welcome_json(self):
        td, cfg, store, _, agent = self._env()
        try:
            store.add_message("user", "帮我拉昨天的半小时 ADT")
            store.add_message("user", "再看一下半小时 ADT 报表")
            store.add_message("user", "帮我生成本周 FSA 周报")
            store.add_message("user", "每周一记得做 FSA 周报")
            c, sg = handle_content_get("/api/cron/suggestions", {"min_hits": ["2"]}, cfg, store, agent)
            self.assertEqual(c, 200)
            names = [s["name"] for s in sg["suggestions"]]
            self.assertIn("日报 / ADT 巡检", names)
            self.assertIn("周报", names)

            # Custom welcome.json
            (Path(cfg["data_dir"]) / "welcome.json").write_text(json.dumps({
                "title": "哥，今天搞点什么",
                "starters": [{"label": "测一下", "prompt": "测试启动项"}],
            }, ensure_ascii=False), encoding="utf-8")
            cw, w = handle_content_get("/api/welcome", {}, cfg, store, agent)
            self.assertEqual(cw, 200)
            self.assertEqual(w["title"], "哥，今天搞点什么")
            self.assertTrue(w.get("custom"))
        finally:
            td.cleanup()


if __name__ == "__main__":
    unittest.main()
