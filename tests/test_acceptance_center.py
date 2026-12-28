"""Permanent regression tests for the v3.24.0 Delivery Acceptance Center."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from muse import __version__ as SRC_VER
from muse.acceptance import (
    compare_acceptance_runs,
    get_acceptance_run,
    list_acceptance_runs,
    run_acceptance,
)
from muse.routes_ops import handle_ops_get, handle_ops_post
from muse.store import Store


class AcceptanceCenterTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.data_dir = str(Path(self._td.name) / "data")
        self.ws_dir = str(Path(self._td.name) / "ws")
        self.store = Store(self.data_dir)
        self.cfg = {"data_dir": self.data_dir, "workspace_dir": self.ws_dir, "server": {"host": "127.0.0.1", "port": 18765}}

    def tearDown(self) -> None:
        self.store.close()
        self._td.cleanup()

    def test_full_run_separates_statuses_and_tags_simulated(self) -> None:
        with patch("muse.acceptance._probe_running_version", return_value={"ok": True, "url": "http://127.0.0.1:18765/api/ping", "version": SRC_VER, "http": 200}):
            res = run_acceptance(self.store, hub_url="http://127.0.0.1:18765")
        self.assertTrue(res["ok"])
        run = res["run"]
        self.assertTrue(run["version_match"])
        self.assertEqual(run["failed_count"], 0)
        self.assertEqual(run["unverified_count"], 1)
        self.assertEqual(run["passed_count"], 10)
        self.assertEqual(run["simulated_count"], 3)

        by_id = {it["check_id"]: it for it in run["items"]}
        self.assertEqual(by_id["unverified_real_devices"]["status"], "unverified")
        self.assertEqual(by_id["version_consistency"]["status"], "passed")
        sim_ids = {cid for cid, it in by_id.items() if it["is_simulated"]}
        self.assertEqual(sim_ids, {"approve_then_fail_reopen", "approval_id_isolation", "device_strict_match"})

    def test_version_mismatch_and_unreachable_are_honest(self) -> None:
        with patch("muse.acceptance._probe_running_version", return_value={"ok": True, "url": "http://127.0.0.1:18765/api/ping", "version": "3.20.0", "http": 200}):
            r_mis = run_acceptance(self.store, check_id="version_consistency", hub_url="http://127.0.0.1:18765")["run"]
        self.assertEqual(r_mis["failed_count"], 1)
        self.assertEqual(r_mis["passed_count"], 0)
        self.assertFalse(r_mis["version_match"])

        with patch("muse.acceptance._probe_running_version", return_value={"ok": False, "url": "http://127.0.0.1:18765/api/ping", "version": "", "error": "ConnectionRefusedError"}):
            r_down = run_acceptance(self.store, check_id="version_consistency", hub_url="http://127.0.0.1:18765")["run"]
        self.assertEqual(r_down["unverified_count"], 1)
        self.assertEqual(r_down["passed_count"], 0)
        self.assertEqual(r_down["failed_count"], 0)

    def test_compare_runs_detects_fixed_and_regressed(self) -> None:
        with patch("muse.acceptance._probe_running_version", return_value={"ok": True, "url": "http://127.0.0.1:18765/api/ping", "version": "3.20.0", "http": 200}):
            r1 = run_acceptance(self.store, check_id="version_consistency", hub_url="http://127.0.0.1:18765")["run"]
        with patch("muse.acceptance._probe_running_version", return_value={"ok": True, "url": "http://127.0.0.1:18765/api/ping", "version": SRC_VER, "http": 200}):
            r2 = run_acceptance(self.store, check_id="version_consistency", hub_url="http://127.0.0.1:18765")["run"]
        c_fix = compare_acceptance_runs(self.store, r1["id"], r2["id"])
        self.assertTrue(c_fix["ok"])
        self.assertEqual([x["check_id"] for x in c_fix["fixed"]], ["version_consistency"])
        self.assertEqual(c_fix["regressed"], [])

        c_reg = compare_acceptance_runs(self.store, r2["id"], r1["id"])
        self.assertEqual([x["check_id"] for x in c_reg["regressed"]], ["version_consistency"])
        self.assertEqual(c_reg["fixed"], [])

    def test_ops_routes_end_to_end(self) -> None:
        class _DummyAgent:
            pass

        with patch("muse.acceptance._probe_running_version", return_value={"ok": True, "url": "http://127.0.0.1:18765/api/ping", "version": SRC_VER, "http": 200}):
            code, bad = handle_ops_post("/api/acceptance/run", {"check_id": "nonexistent"}, self.cfg, self.store, _DummyAgent())
            self.assertEqual(code, 400)
            self.assertFalse(bad["ok"])

            code, post_res = handle_ops_post("/api/acceptance/run", {"check_id": "task_missing_file"}, self.cfg, self.store, _DummyAgent())
            self.assertEqual(code, 200)
            self.assertTrue(post_res["ok"])
            rid = post_res["run"]["id"]

            code, overview = handle_ops_get("/api/acceptance", {}, self.cfg, self.store, _DummyAgent())
            self.assertEqual(code, 200)
            self.assertEqual(overview["latest"]["id"], rid)
            self.assertGreaterEqual(len(overview["catalog"]), 11)

            code, got = handle_ops_get("/api/acceptance/run", {"id": [str(rid)]}, self.cfg, self.store, _DummyAgent())
            self.assertEqual(code, 200)
            self.assertEqual(got["run"]["id"], rid)

            code, hist = handle_ops_get("/api/acceptance/history", {"limit": ["5"]}, self.cfg, self.store, _DummyAgent())
            self.assertEqual(code, 200)
            self.assertEqual(len(hist["history"]), 1)

            code, miss = handle_ops_get("/api/acceptance/run", {"id": ["99999"]}, self.cfg, self.store, _DummyAgent())
            self.assertEqual(code, 404)
            self.assertFalse(miss["ok"])

    def test_before_after_evidence_file_integrity(self) -> None:
        ev_path = Path(__file__).resolve().parent.parent / "docs" / "evidence" / "lz01-before-after-20261228.json"
        self.assertTrue(ev_path.is_file(), f"missing evidence file: {ev_path}")
        ev = json.loads(ev_path.read_text(encoding="utf-8"))
        self.assertEqual(ev["before_v3192"]["git_sha"], "b3b2dad")
        self.assertTrue(ev["before_v3192"]["scenario_missing_file"]["ok"])
        self.assertEqual(ev["before_v3192"]["scenario_approve_then_fail_empty_llm"]["reply"], "搞定了。")
        after_items = {it["check_id"]: it for it in ev["after_v3240"]["items"]}
        self.assertEqual(after_items["task_missing_file"]["status"], "passed")
        self.assertEqual(after_items["approve_then_fail_reopen"]["status"], "passed")
        self.assertTrue(after_items["approve_then_fail_reopen"]["is_simulated"])
        self.assertEqual(after_items["unverified_real_devices"]["status"], "unverified")

    def test_acceptance_records_survive_store_reopen(self) -> None:
        with patch("muse.acceptance._probe_running_version", return_value={"ok": False, "url": "http://127.0.0.1:18765/api/ping", "version": "", "error": "down"}):
            rid = run_acceptance(self.store, check_id="security_red_lines", hub_url="http://127.0.0.1:18765")["run"]["id"]
        self.store.close()
        s2 = Store(self.data_dir)
        try:
            self.assertEqual(len(list_acceptance_runs(s2, 10)), 1)
            loaded = get_acceptance_run(s2, rid)
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["items"][0]["status"], "passed")
        finally:
            s2.close()
            self.store = Store(self.data_dir)  # let tearDown close cleanly


if __name__ == "__main__":
    unittest.main()
