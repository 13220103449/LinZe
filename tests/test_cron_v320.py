"""Tests for LinZe v3.20.0 OpenClaw-compatible Cron & recurring job scheduler."""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

from muse import __version__
from muse.cron_sched import (
    create_cron_job,
    delete_cron_job,
    import_openclaw_cron_jobs,
    list_cron_jobs,
    list_cron_runs,
    next_cron_time,
    parse_cron,
    tick_cron_jobs,
    update_cron_job,
)
from muse.router import select_tool_names
from muse.routes_ops import handle_ops_get, handle_ops_post
from muse.store import Store
from muse.tools import Toolbox


class TestCronV320(unittest.TestCase):
    def _env(self):
        td = tempfile.TemporaryDirectory()
        cfg = {"workspace_dir": str(Path(td.name) / "ws"), "data_dir": str(Path(td.name) / "data"), "allow_shell": True}
        store = Store(cfg["data_dir"])
        tb = Toolbox(cfg, store)
        return td, cfg, store, tb

    def test_version_and_cron_parser(self):
        self.assertGreaterEqual(tuple(int(x) for x in __version__.split(".")[:3]), (3, 20, 0))
        # Every 2 hours
        self.assertEqual(next_cron_time("0 */2 * * *", datetime(2026, 12, 28, 21, 15)), datetime(2026, 12, 28, 22, 0))
        # Weekdays 09:30 (2026-12-28 is Monday)
        self.assertEqual(next_cron_time("30 9 * * 1-5", datetime(2026, 12, 25, 10, 0)), datetime(2026, 12, 28, 9, 30))
        # Weekday 7 == Sunday (2026-12-27)
        self.assertEqual(next_cron_time("0 8 * * 7", datetime(2026, 12, 26, 9, 0)), datetime(2026, 12, 27, 8, 0))
        # Shortcuts
        self.assertEqual(parse_cron("@daily")["expr"], "0 0 * * *")
        self.assertEqual(parse_cron("@hourly")["expr"], "0 * * * *")
        # Invalid expressions rejected
        for bad in ("* * *", "60 * * * *", "0 25 * * *", "0 */0 * * *"):
            with self.assertRaises(ValueError):
                parse_cron(bad)

    def test_crud_tick_no_double_fire_and_one_shot(self):
        td, cfg, store, tb = self._env()
        try:
            agent = MagicMock()
            agent.cfg = cfg
            agent.tools = tb
            agent.run_worker_bot.return_value = {"ok": True, "result": "FSA 周报已生成"}
            agent.proactive.return_value = {"reply": "ok"}

            base = datetime(2026, 12, 28, 8, 55)
            r = create_cron_job(
                store, "FSA周报", "拉取上周 FSA 报告",
                expr="0 9 * * 1", target_bot="星巴克", payload_kind="bot_task", now=base,
            )
            self.assertTrue(r["ok"])
            jid = r["job"]["id"]
            self.assertEqual(r["job"]["next_run_at"], "2026-12-28T09:00")

            # Not due yet
            self.assertEqual(tick_cron_jobs(store, agent, now=datetime(2026, 12, 28, 8, 59), async_exec=False), [])
            # Due -> fires once, advances next_run_at to next Monday!
            fired = tick_cron_jobs(store, agent, now=datetime(2026, 12, 28, 9, 0), async_exec=False)
            self.assertEqual(len(fired), 1)
            self.assertTrue(fired[0]["ok"])
            # Same minute second tick -> does NOT double-fire!
            self.assertEqual(tick_cron_jobs(store, agent, now=datetime(2026, 12, 28, 9, 0), async_exec=False), [])
            j_after = list_cron_jobs(store)[0]
            self.assertEqual(j_after["next_run_at"], "2027-01-04T09:00")
            self.assertEqual(j_after["run_count"], 1)
            self.assertEqual(len(list_cron_runs(store, jid)), 1)

            # One-shot `at` disables itself after firing
            ra = create_cron_job(
                store, "一次性巡检", "提醒交单",
                schedule_kind="at", at_iso="2026-12-28T09:10", payload_kind="reminder", now=base,
            )
            self.assertTrue(ra["ok"])
            fired_at = tick_cron_jobs(store, agent, now=datetime(2026, 12, 28, 9, 10), async_exec=False)
            self.assertEqual(len(fired_at), 1)
            self.assertFalse([x for x in list_cron_jobs(store) if x["id"] == ra["job"]["id"]][0]["enabled"])

            # Toggle & delete
            self.assertTrue(update_cron_job(store, jid, enabled=False)["ok"])
            self.assertTrue(delete_cron_job(store, jid))
        finally:
            td.cleanup()

    def test_shell_cron_respects_approval_boundary(self):
        td, cfg, store, tb = self._env()
        try:
            agent = MagicMock()
            agent.cfg = cfg
            agent.tools = tb
            r_ok = create_cron_job(
                store, "只读状态", "git status",
                schedule_kind="every", every_seconds=300, payload_kind="shell",
                now=datetime(2026, 12, 28, 9, 0),
            )
            r_bad = create_cron_job(
                store, "危险删除", "rm -rf /tmp/boom",
                schedule_kind="every", every_seconds=300, payload_kind="shell",
                now=datetime(2026, 12, 28, 9, 0),
            )
            self.assertTrue(r_ok["ok"] and r_bad["ok"])
            fired = tick_cron_jobs(store, agent, now=datetime(2026, 12, 28, 9, 5), async_exec=False)
            by_name = {f["name"]: f for f in fired}
            self.assertFalse(by_name["危险删除"]["ok"])
            self.assertIn("审批拦截", by_name["危险删除"]["error"])
        finally:
            td.cleanup()

    def test_openclaw_importer_and_router_and_routes(self):
        td, cfg, store, tb = self._env()
        try:
            fake_oc = Path(td.name) / "jobs.json"
            fake_oc.write_text(json.dumps({
                "jobs": [
                    {
                        "name": "两小时心跳检查",
                        "enabled": True,
                        "agentId": "main",
                        "schedule": {"kind": "cron", "expr": "0 */2 * * *", "tz": "Asia/Shanghai"},
                        "payload": {"kind": "agentTurn", "message": "检查记忆", "timeoutSeconds": 120},
                    },
                    {
                        "name": "Memory Dreaming Promotion",
                        "enabled": True,
                        "schedule": {"kind": "cron", "expr": "0 3 * * *"},
                        "payload": {"kind": "agentTurn", "message": "__openclaw_memory_core_short_term_promotion_dream__"},
                    },
                    {
                        "name": "每5分钟星巴克巡检",
                        "enabled": True,
                        "agentId": "starbucks",
                        "schedule": {"kind": "every", "everyMs": 300000},
                        "payload": {"kind": "agentTurn", "message": "检查送货单"},
                    },
                ]
            }, ensure_ascii=False), encoding="utf-8")

            imp = import_openclaw_cron_jobs(store, fake_oc, enable_imported=False)
            self.assertTrue(imp["ok"])
            self.assertEqual(len(imp["imported"]), 2)
            # Re-import skips duplicates cleanly
            imp2 = import_openclaw_cron_jobs(store, fake_oc, enable_imported=False)
            self.assertEqual(len(imp2["imported"]), 0)

            # Router wakes cron tools naturally
            woken = select_tool_names("帮我建一个每周一9点的FSA周报定时任务", set(tb.tools.keys()))
            for t in ("schedule_cron_job", "list_cron_jobs", "import_openclaw_cron"):
                self.assertIn(t, woken)

            # HTTP routes
            c1, res = handle_ops_get("/api/cron", {}, cfg, store, None)
            self.assertEqual(c1, 200)
            self.assertEqual(len(res["jobs"]), 2)
            c2, added = handle_ops_post(
                "/api/cron/add",
                {"name": "晨检", "expr": "0 8 * * *", "payload_text": "早安汇总"},
                cfg, store, None,
            )
            self.assertEqual(c2, 200)
            self.assertTrue(added["ok"])
            c3, del_r = handle_ops_post("/api/cron/delete", {"id": added["job"]["id"]}, cfg, store, None)
            self.assertEqual(c3, 200)
            self.assertTrue(del_r["ok"])
        finally:
            td.cleanup()


if __name__ == "__main__":
    unittest.main()
