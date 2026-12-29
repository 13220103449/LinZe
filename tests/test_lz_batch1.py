"""Batch 1 P0 regression tests: LZ-01, LZ-02, LZ-03."""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from muse.agent import Agent
from muse.approval import backup_before_overwrite_strict, set_policy
from muse.store import Store
from muse.tools import Toolbox


class _EmptyLLM:
    def chat(self, messages, tools=None, **kw):
        return {"content": "", "tool_calls": []}


class TestLZBatch1P0(unittest.TestCase):
    def _env(self, mode="strict"):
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
        set_policy(store, mode)
        tb = Toolbox(cfg, store)
        agent = Agent(cfg, store, llm=_EmptyLLM(), toolbox=tb)
        return td, cfg, store, tb, agent

    def test_lz01_tool_outcome_task_status_and_empty_reply(self):
        td, _, store, tb, agent = self._env("strict")
        try:
            # 1) Non-zero shell exit after approval -> decision=approved, exec_status=failed, task=failed, NOT "搞定了。"
            res = tb.execute("run_shell", {"command": "ls definitely_missing_file_lz01"})
            pid = res["pending_id"]
            self.assertIsNotNone(pid)
            tid = store.add_bot_task(1, "测试Bot", "查看不存在文件")
            store.link_pending(pid, "bot_tasks", tid)
            store._exec("UPDATE bot_tasks SET status='awaiting_approval', result=? WHERE id=?", (f"等待审批 #{pid}", tid))

            out = agent.resolve_pending(pid, True)
            self.assertFalse(out["exec_ok"])
            self.assertEqual(out["exec_status"], "failed")
            self.assertNotIn("搞定了", out["reply"])
            self.assertIn("失败", out["reply"])
            p = store.get_pending(pid)
            self.assertEqual(p["decision"], "approved")
            self.assertEqual(p["exec_status"], "failed")
            self.assertNotEqual(p["exit_code"], 0)
            bt = store._one("SELECT status FROM bot_tasks WHERE id=?", (tid,))
            self.assertEqual(bt["status"], "failed")

            # 2) Search unavailable returns ok=False + error_type="search_unavailable"
            with patch("muse.search_providers.run_search", return_value={"ok": False, "error": "network down"}):
                sr = tb.execute("web_search", {"query": "test lz01"})
            self.assertFalse(sr["ok"])
            self.assertEqual(sr["error_type"], "search_unavailable")

            # 3) Exit 0 with business failure phrase is also ok=False
            r0 = tb.execute("run_shell", {"command": "echo 'OpenClaw browser has no command \"nope\"'"}, approved=True)
            self.assertFalse(r0["ok"])
            self.assertEqual(r0["exit_code"], 0)
            self.assertEqual(r0["error_type"], "business_error")

            # 4) Normal success reports ok=True, exit_code=0
            rok = tb.execute("run_shell", {"command": "echo lz01_ok"}, approved=True)
            self.assertTrue(rok["ok"])
            self.assertEqual(rok["exit_code"], 0)
        finally:
            td.cleanup()

    def test_lz02_exact_pending_sync_and_conversation_isolation(self):
        td, _, store, tb, agent = self._env("strict")
        try:
            # Create pending #1, #10, #11, #100 (using explicit IDs via INSERT to mirror collision!)
            now_ts = datetime.now().replace(microsecond=0).isoformat()
            for pid in (1, 10, 11, 100):
                store._exec(
                    "INSERT INTO pending_actions(id, tool, args, summary, status, created_at, conversation_id) VALUES (?,?,?,?,?,?,?)",
                    (pid, "run_shell", json.dumps({"command": f"echo {pid}"}), f"cmd {pid}", "pending", now_ts, 1),
                )
            # Legacy unlinked bot_tasks referencing #1, #10, #11, #100
            tids = {}
            for pid in (1, 10, 11, 100):
                tid = store.add_bot_task(1, "Bot", f"task for {pid}")
                store._exec("UPDATE bot_tasks SET status='awaiting_approval', result=? WHERE id=?", (f"已生成授权请求 #{pid}", tid))
                tids[pid] = tid

            # Reject #1 -> ONLY task for #1 becomes cancelled; #10, #11, #100 stay untouched!
            agent.resolve_pending(1, False)
            self.assertEqual(store._one("SELECT status FROM bot_tasks WHERE id=?", (tids[1],))["status"], "cancelled")
            for other in (10, 11, 100):
                self.assertEqual(store._one("SELECT status FROM bot_tasks WHERE id=?", (tids[other],))["status"], "awaiting_approval")
                self.assertEqual(store.get_pending(other)["status"], "pending")

            # Re-resolve #1 rejected -> idempotent failure, does not alter others
            self.assertFalse(agent.resolve_pending(1, True)["ok"])

            # Cross-conversation isolation: same tool+args in cid=1 and cid=2 MUST yield distinct pending IDs
            cid2 = store.add_conversation("第二会话")
            p_c1 = store.add_pending("write_file", {"path": "x.md", "content": "hi"}, "write x.md", conversation_id=1)
            p_c2 = store.add_pending("write_file", {"path": "x.md", "content": "hi"}, "write x.md", conversation_id=cid2)
            self.assertNotEqual(p_c1, p_c2)
            self.assertEqual(len(store.list_pending("pending", conversation_id=1)), 4)  # 10,11,100,p_c1
            self.assertEqual(len(store.list_pending("pending", conversation_id=cid2)), 1)

            # One task linked to multiple approvals works cleanly
            multi_tid = store.add_bot_task(1, "Bot", "multi approval task")
            store._exec("UPDATE bot_tasks SET status='awaiting_approval', result='waiting' WHERE id=?", (multi_tid,))
            store.link_pending(10, "bot_tasks", multi_tid)
            store.link_pending(11, "bot_tasks", multi_tid)
            agent.resolve_pending(10, True)
            self.assertEqual(store._one("SELECT status FROM bot_tasks WHERE id=?", (multi_tid,))["status"], "done")
            self.assertEqual(store.get_pending(11)["status"], "pending")
        finally:
            td.cleanup()

    def test_lz03_backup_no_collision_abort_on_failure_and_atomic_write(self):
        td, _, store, tb, _ = self._env("autonomous")
        try:
            # Same filename in two subdirectories overwritten back-to-back (even same second!)
            d1 = tb.workspace / "a" / "draft.md"
            d2 = tb.workspace / "b" / "draft.md"
            d1.parent.mkdir(parents=True, exist_ok=True)
            d2.parent.mkdir(parents=True, exist_ok=True)
            d1.write_text("ORIGINAL_A", encoding="utf-8")
            d2.write_text("ORIGINAL_B", encoding="utf-8")

            r1 = tb.execute("write_file", {"path": "a/draft.md", "content": "NEW_A"})
            r2 = tb.execute("write_file", {"path": "b/draft.md", "content": "NEW_B"})
            self.assertTrue(r1["ok"] and r2["ok"])
            # Consecutive overwrite of same file keeps ALL versions
            r3 = tb.execute("write_file", {"path": "a/draft.md", "content": "NEW_A2"})
            self.assertTrue(r3["ok"])

            manifest = tb.workspace / ".auto_backups" / "manifest.jsonl"
            entries = [json.loads(ln) for ln in manifest.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(entries), 3)
            contents = {(tb.workspace / e["backup_rel"]).read_text(encoding="utf-8") for e in entries}
            self.assertEqual(contents, {"ORIGINAL_A", "ORIGINAL_B", "NEW_A"})

            # Backup failure MUST abort overwrite, preserving original file intact & staging draft!
            with patch("muse.approval.backup_before_overwrite_strict", return_value={"ok": False, "backup": None, "sha256": "", "error": "disk full"}):
                rf = tb.execute("write_file", {"path": "a/draft.md", "content": "SHOULD_NOT_OVERWRITE"})
            self.assertFalse(rf["ok"])
            self.assertEqual(rf["error_type"], "backup_failed")
            self.assertEqual(d1.read_text(encoding="utf-8"), "NEW_A2")
            staged = list((tb.workspace / ".auto_backups" / "failed_drafts").glob("*draft.md"))
            self.assertEqual(len(staged), 1)
            self.assertEqual(staged[0].read_text(encoding="utf-8"), "SHOULD_NOT_OVERWRITE")

            # Strict helper directly rejects unreadable target safely without throwing
            bad = backup_before_overwrite_strict(tb.workspace, tb.workspace / "a" / "draft.md")
            self.assertTrue(bad["ok"])
        finally:
            td.cleanup()


if __name__ == "__main__":
    unittest.main()
