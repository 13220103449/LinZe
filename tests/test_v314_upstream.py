"""Tests for v3.14.0 upstream updates (OpenMausBot v0.1.218-221, OpenClaw v2026.12.21, Hermes 2026-12-27)."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from muse import __version__
from muse.agent import Agent
from muse.config import DEFAULTS
from muse.jobs import _claim_next, enqueue, init_schema
from muse.keepawake import KeepAwakeGuard
from muse.llm import ScriptedLLM
from muse.store import Store


def _cfg(tmp: str) -> dict:
    c = json.loads(json.dumps(DEFAULTS))
    c["data_dir"] = os.path.join(tmp, "data")
    c["workspace_dir"] = os.path.join(tmp, "ws")
    return c


class TestV314Upstream(unittest.TestCase):
    def test_keepawake_disabled_and_refcount(self):
        g = KeepAwakeGuard(enabled=False, linger_sec=0)
        g.acquire()
        g.release()
        self.assertFalse(g.is_holding())
        g.stop()

    def test_paused_bot_job_waits_for_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _cfg(tmp)
            with Store(cfg["data_dir"]) as store:
                init_schema(store)
                b_paused = store.add_bot("暂停兵", "测试暂停任务")
                store.update_bot(b_paused, enabled=False)
                b_active = store.add_bot("值班兵", "测试活跃任务")

                j1 = enqueue(store, "bot_task", "等恢复", {"bot_name": "暂停兵", "task": "hello"}, bot_id=b_paused, bot_name="暂停兵")
                j2 = enqueue(store, "bot_task", "立刻跑", {"bot_name": "值班兵", "task": "world"}, bot_id=b_active, bot_name="值班兵")

                claimed = _claim_next(store)
                self.assertIsNotNone(claimed)
                self.assertEqual(claimed["id"], j2["id"])
                # Paused bot job MUST still be queued, not dropped/failed
                self.assertIsNone(_claim_next(store))
                # Resume paused bot -> job becomes claimable immediately
                store.update_bot(b_paused, enabled=True)
                claimed2 = _claim_next(store)
                self.assertIsNotNone(claimed2)
                self.assertEqual(claimed2["id"], j1["id"])

    def test_pause_all_and_resume_all_bots(self):
        with tempfile.TemporaryDirectory() as tmp:
            with Store(tmp) as store:
                store.add_bot("甲", "职责甲")
                store.add_bot("乙", "职责乙")
                store.set_all_bots_enabled(False)
                self.assertTrue(all(not b["enabled"] for b in store.list_bots()))
                store.set_all_bots_enabled(True)
                self.assertTrue(all(b["enabled"] for b in store.list_bots()))

    def test_per_conversation_summarizing_set_and_version(self):
        parts = tuple(int(x) for x in __version__.split(".")[:3])
        self.assertGreaterEqual(parts, (3, 14, 0))
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _cfg(tmp)
            with Store(cfg["data_dir"]) as store:
                ag = Agent(cfg, store, ScriptedLLM([]))
                self.assertIsInstance(ag._summarizing_cids, set)
                ag._summarizing_cids.add(1)
                self.assertNotIn(2, ag._summarizing_cids)

    def test_stale_pending_auto_expires_and_dismiss_all(self):
        from datetime import datetime, timedelta
        with tempfile.TemporaryDirectory() as tmp:
            with Store(tmp) as store:
                old_id = store.add_pending("run_shell", {"command": "ls"}, "old cmd")
                old_ts = (datetime.now() - timedelta(days=4)).replace(microsecond=0).isoformat()
                store._exec("UPDATE pending_actions SET created_at=? WHERE id=?", (old_ts, old_id))
                fresh_id = store.add_pending("run_shell", {"command": "pwd"}, "fresh cmd")

                active = store.list_pending()
                self.assertEqual([p["id"] for p in active], [fresh_id])
                self.assertEqual(store.get_pending(old_id)["status"], "expired")

                store.add_pending("run_shell", {"command": "whoami"}, "fresh cmd 2")
                self.assertEqual(store.dismiss_all_pending(), 2)
                self.assertEqual(store.list_pending(), [])


if __name__ == "__main__":
    unittest.main()
