"""Unit tests for official Feishu/Lark CLI (`lark-cli`) integration."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from muse import feishu
from muse.agent import Agent
from muse.config import DEFAULTS
from muse.llm import ScriptedLLM
from muse.router import select_tool_names
from muse.store import Store
from muse.tools import Toolbox


class TestFeishuIntegration(unittest.TestCase):
    def _cfg(self, tmp: str) -> dict:
        c = json.loads(json.dumps(DEFAULTS))
        c["data_dir"] = os.path.join(tmp, "data")
        c["workspace_dir"] = os.path.join(tmp, "ws")
        return c

    def test_status_and_create_doc_via_mocked_cli(self):
        with patch.object(feishu, "find_lark_cli", return_value="/fake/bin/lark-cli"), \
             patch.object(feishu, "_run_lark") as mock_run:
            mock_run.return_value = (True, {"ok": True, "url": "https://feishu.cn/docx/abc123", "title": "周报"})
            res = feishu.feishu_create_doc("周报", "# 内容\n你好")
            self.assertTrue(res["ok"])
            self.assertEqual(res["url"], "https://feishu.cn/docx/abc123")
            called_args = mock_run.call_args[0][0]
            self.assertEqual(called_args[:2], ["docs", "+create"])
            self.assertIn("--content", called_args)
            self.assertEqual(called_args[called_args.index("--content") + 1], "-")
            self.assertEqual(mock_run.call_args[1]["stdin_text"], "# 内容\n你好")

    def test_unconfigured_status_returns_hint(self):
        with patch.object(feishu, "find_lark_cli", return_value="/fake/bin/lark-cli"), \
             patch.object(feishu, "_run_lark", return_value=(False, {"ok": False, "error": "not configured", "hint": "run lark-cli config init --new"})):
            st = feishu.feishu_status()
            self.assertTrue(st["installed"])
            self.assertFalse(st["configured"])
            self.assertIn("config init", st["hint"])

    def test_import_file_blocks_secret_and_supports_trash_move(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)
            ws = Path(cfg["workspace_dir"])
            ws.mkdir(parents=True, exist_ok=True)
            doc = ws / "weekly.md"
            doc.write_text("# 周报", encoding="utf-8")
            with Store(cfg["data_dir"]) as store:
                tb = Toolbox(cfg, store)
                with self.assertRaises(PermissionError):
                    tb._safe_read_path("~/.ssh/id_rsa")
                with patch("muse.feishu.feishu_import_file", return_value={"ok": True, "url": "https://feishu.cn/docx/xyz"}):
                    out = tb.execute("feishu_import_file", {"path": "weekly.md", "doc_type": "docx", "delete_local": True})
                    self.assertTrue(out["ok"])
                    self.assertFalse(doc.exists())
                    self.assertTrue(any((ws / ".linze_trash").glob("uploaded-*weekly.md")))

    def test_router_and_system_prompt_prefer_feishu_online(self):
        avail = {"remember", "feishu_status", "feishu_create_doc", "feishu_fetch_doc", "feishu_search_docs", "feishu_import_file"}
        sel = select_tool_names("帮我整理一份星巴克门店周报文档", avail)
        self.assertIn("feishu_create_doc", sel)
        self.assertIn("feishu_import_file", sel)

        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._cfg(tmp)
            with Store(cfg["data_dir"]) as store:
                ag = Agent(cfg, store, ScriptedLLM([]))
                sys_txt = ag.build_system("写周报")
                self.assertIn("feishu_create_doc", sys_txt)
                self.assertIn("在线文档优先", sys_txt)


if __name__ == "__main__":
    unittest.main()
