"""Regression tests for Batch 2 & Batch 3 tickets (LZ-04..LZ-20)."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

from muse.agent import Agent
from muse.approval import approval_audit_summary, record_auto_approval
from muse.backup import create_snapshot
from muse.handover_sync import apply_handover_snapshot, rollback_handover_snapshot
from muse.jobs import _claim_next, enqueue, init_schema as init_jobs_schema
from muse.memory_v2 import hybrid_recall, init_memory_v2_schema, upsert_temporal_fact
from muse.node_mesh import (
    _canonical_url,
    aggregate_results,
    create_distributed_task,
    init_mesh_schema,
    list_distributed_tasks,
    parse_task_intent,
    register_gateway_worker,
    schedule_node,
)
from muse.nodes import create_node_invite
from muse.proactive import Scheduler
from muse.server import serve_in_thread
from muse.store import Store
from muse.tools import Toolbox
from muse.worker import _is_result_acked


class _TimeoutLLM:
    def chat(self, messages, tools=None, **kw):
        raise TimeoutError("simulated timeout")


class TestLZBatch2And3(unittest.TestCase):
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
        tb = Toolbox(cfg, store)
        return td, cfg, store, tb

    def _add_node(self, store, name, egress="us", caps=None, conn_mode="reverse_poll", dev_id=""):
        inv = create_node_invite(store, name, "http://127.0.0.1:8765", region=egress)
        tok = inv["pair_payload"]["invite_token"]
        code, r = register_gateway_worker(
            store, tok, device_id=dev_id or f"dev_{abs(hash((name, egress))) % 10000000}",
            conn_mode=conn_mode,
            profile={"verified_caps": caps or ["web_search", "ping"], "egress_region": egress},
        )
        assert code == 200 and r.get("ok"), (code, r)
        return r["node_id"]

    def test_lz04_device_vs_product_search_and_ambiguity(self):
        td, _, store, _ = self._env()
        try:
            init_mesh_schema(store)
            # Rename auto-seeded primary node to simulate a Linux host with NO Mac mini
            store._exec("UPDATE nodes SET name='Linux主控' WHERE id=1")
            # "去 Google 查 OpenClaw 的最新发布" is a global web search, NOT a local OpenClaw file op!
            it = parse_task_intent("去 Google 查 OpenClaw 的最新发布")
            self.assertFalse(it["require_local"])
            self.assertEqual(it["preferred_egress"], "us")

            # No Mac mini yet -> must NOT pick Linux controller!
            s_none = schedule_node(store, "在Mac mini上打开798的本地文件")
            self.assertFalse(s_none["ok"])
            self.assertEqual(s_none["error_code"], "NO_CAPABLE_NODE")

            mac_id = self._add_node(store, "家庭 Mac mini", egress="cn", caps=["local_file", "ping"])
            s_ok = schedule_node(store, "在Mac mini上打开798的本地文件")
            self.assertTrue(s_ok["ok"])
            self.assertEqual(s_ok["selected"]["id"], mac_id)

            # Duplicate matching Mac mini names -> AMBIGUOUS_NODE
            self._add_node(store, "办公室 Mac mini", egress="cn", caps=["local_file", "ping"])
            s_amb = schedule_node(store, "在Mac mini上打开798的本地文件")
            self.assertFalse(s_amb["ok"])
            self.assertEqual(s_amb["error_code"], "AMBIGUOUS_NODE")
        finally:
            td.cleanup()

    def test_lz05_strict_egress_never_falls_back_local(self):
        td, _, store, tb = self._env()
        try:
            init_mesh_schema(store)
            it = parse_task_intent("仅限美国节点用仅限Google查 AI 新闻")
            self.assertTrue(it["strict_egress"])
            self.assertTrue(it["strict_provider"])

            local_calls = []

            def _fake_local(*a, **kw):
                local_calls.append((a, kw))
                return {"ok": True, "items": [{"title": "x", "url": "https://x.test"}]}

            with patch("muse.search_providers.run_search", side_effect=_fake_local):
                out = tb.execute("web_search", {"query": "仅限美国节点用仅限Google查 AI 新闻"})
            self.assertFalse(out["ok"])
            self.assertEqual(len(local_calls), 0, "Strict egress must NEVER fall back to local search!")
        finally:
            td.cleanup()

    def test_lz06_ack_requires_exact_matching_task_id(self):
        self.assertTrue(_is_result_acked("dt_123", 200, {"ok": True, "task_id": "dt_123"}))
        self.assertFalse(_is_result_acked("dt_123", 200, {"ok": True}))  # missing task_id rejected!
        self.assertFalse(_is_result_acked("dt_123", 200, {"ok": True, "task_id": "dt_999"}))  # wrong task_id!
        self.assertFalse(_is_result_acked("dt_123", 503, {"ok": True, "task_id": "dt_123"}))

    def test_lz07_concurrent_idempotency_and_unique_seq(self):
        td, _, store, _ = self._env()
        try:
            init_mesh_schema(store)
            self._add_node(store, "US1", egress="us", caps=["web_search"])
            results = []
            errs = []

            def _submit():
                try:
                    results.append(create_distributed_task(
                        store, "web_search", {"query": "test"},
                        required_caps=["web_search"], idempotency_key="same_key_lz07",
                    ))
                except Exception as e:  # noqa: BLE001
                    errs.append(e)

            threads = [threading.Thread(target=_submit) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(errs, [], f"Concurrent same-key raised errors: {errs}")
            ids = {r["task"]["task_id"] for r in results}
            self.assertEqual(len(ids), 1)

            # 80 concurrent distinct tasks -> 80 strictly distinct monotonic seq values
            def _sub_distinct(i):
                create_distributed_task(store, "web_search", {"query": f"q{i}"}, required_caps=["web_search"])

            ts2 = [threading.Thread(target=_sub_distinct, args=(i,)) for i in range(80)]
            for t in ts2:
                t.start()
            for t in ts2:
                t.join()
            tasks = list_distributed_tasks(store, limit=100)
            seqs = {t["seq"] for t in tasks if t["action"] == "web_search" and t["task_id"] not in ids}
            self.assertEqual(len(seqs), 80)
        finally:
            td.cleanup()

    def test_lz08_paused_bot_jobs_do_not_starve_enabled_bot(self):
        td, _, store, _ = self._env()
        try:
            init_jobs_schema(store)
            paused_id = store.add_bot("暂停Bot", "duty")
            store.update_bot(paused_id, enabled=False)
            live_id = store.add_bot("正常Bot", "duty")
            for i in range(55):
                enqueue(store, "bot_task", f"paused {i}", {"bot_name": "暂停Bot", "task": "x"}, bot_id=paused_id, bot_name="暂停Bot")
            live_job = enqueue(store, "bot_task", "live job", {"bot_name": "正常Bot", "task": "go"}, bot_id=live_id, bot_name="正常Bot")
            claimed = _claim_next(store)
            self.assertIsNotNone(claimed)
            self.assertEqual(claimed["id"], live_job["id"])
        finally:
            td.cleanup()

    def test_lz09_today_pagination_overflow_and_dense_events(self):
        import urllib.request
        td, cfg, store, tb = self._env()
        try:
            agent = Agent(cfg, store, llm=None, toolbox=tb)
            store.add_message("user", "早期真消息")
            for i in range(205):
                store.add_message("event", f"内部事件 {i}")
            # Even after 205 internal events, first screen MUST still show the 1 real user message!
            httpd = serve_in_thread(agent, cfg, scheduler=False)
            port = httpd.server_address[1]
            try:
                st = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state?cid=1", timeout=5).read().decode("utf-8"))
                self.assertEqual([m["content"] for m in st["messages"]], ["早期真消息"])

                # Now add 204 more real user messages today (total 205 real today messages)
                for i in range(204):
                    store.add_message("user", f"消息 {i}")
                st2 = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state?cid=1", timeout=5).read().decode("utf-8"))
                self.assertEqual(len(st2["messages"]), 200)
                self.assertTrue(st2["has_earlier"], "Same-day overflow (>200) must set has_earlier=True!")
                self.assertEqual(st2["earlier_count"], 5)
            finally:
                httpd.shutdown()
                httpd.server_close()
        finally:
            td.cleanup()

    def test_lz10_future_fact_validity_and_middle_rollback(self):
        td, _, store, _ = self._env()
        try:
            init_memory_v2_schema(store)
            future_dt = (datetime.now() + timedelta(days=45)).replace(microsecond=0).isoformat()
            past_dt = (datetime.now() - timedelta(days=1)).replace(microsecond=0).isoformat()
            r1 = upsert_temporal_fact(store, "job_role", "当前岗位：咖啡师", valid_from=past_dt)
            r2 = upsert_temporal_fact(store, "job_role", "未来岗位：店长", valid_from=future_dt)
            self.assertTrue(r1["ok"] and r2["ok"])

            # Before effective date -> recall & prompt context see ONLY current job!
            rec_now = hybrid_recall(store, "岗位", include_history=False)
            contents_now = [m["content"] for m in rec_now["memories"]]
            self.assertIn("当前岗位：咖啡师", contents_now)
            self.assertNotIn("未来岗位：店长", contents_now)
            prompt_now = [m["content"] for m in store.memories_for_prompt("岗位")]
            self.assertIn("当前岗位：咖啡师", prompt_now)
            self.assertNotIn("未来岗位：店长", prompt_now)

            # After effective date -> list_memories(as_of=...) sees future job ONLY!
            after_dt = (datetime.now() + timedelta(days=50)).replace(microsecond=0).isoformat()
            as_of_list = [m["content"] for m in store.list_memories(as_of=after_dt)]
            self.assertIn("未来岗位：店长", as_of_list)
            self.assertNotIn("当前岗位：咖啡师", as_of_list)

            # Middle snapshot rollback leaves AT MOST ONE active version per (scope, entity_key)!
            v1 = upsert_temporal_fact(store, "store_name", "门店=A店")
            v2 = upsert_temporal_fact(store, "store_name", "门店=B店")
            v3 = upsert_temporal_fact(store, "store_name", "门店=C店")
            store._exec(
                "CREATE TABLE IF NOT EXISTS handover_snapshots("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, agent_id TEXT, manifest_json TEXT, "
                "sessions_json TEXT, summary_json TEXT, rollback_json TEXT, status TEXT, created_at TEXT)"
            )
            cur = store._exec(
                "INSERT INTO handover_snapshots(agent_id, manifest_json, sessions_json, summary_json, rollback_json, status, created_at) "
                "VALUES ('test','{}','{}','{}',?,'applied','2026-12-28T10:00:00')",
                (json.dumps({"created_memory_ids": [v2["id"]]}),),
            )
            rb = rollback_handover_snapshot(store, cur.lastrowid)
            self.assertTrue(rb["ok"])
            actives = store._all("SELECT id, content FROM memories WHERE entity_key='store_name' AND status='active'")
            self.assertEqual(len(actives), 1, f"Expected <=1 active after middle rollback, got {actives}")
            self.assertEqual(actives[0]["id"], v3["id"])
        finally:
            td.cleanup()

    def test_lz11_compaction_timeout_preserves_prior_constraints(self):
        td, cfg, store, tb = self._env()
        try:
            agent = Agent(cfg, store, llm=_TimeoutLLM(), toolbox=tb)
            store.set_setting(agent._summary_key(1), {
                "text": "重要约束：只做草稿，禁止发送给客户。",
                "upto": 0, "archived_count": 0, "updated_at": "2026-12-28T09:00:00",
            })
            for i in range(15):
                store.add_message("user", f"新消息 {i}")
            res = agent.compact_conversation(1, keep_recent=5)
            self.assertTrue(res["ok"])
            self.assertTrue(res["fallback"])
            self.assertIn("只做草稿", res["summary"])
            self.assertIn("禁止发送", res["summary"])
        finally:
            td.cleanup()

    def test_lz13_backup_db_only_excludes_secrets_and_full_migration_has_manifest(self):
        td, cfg, store, tb = self._env()
        try:
            (Path(cfg["data_dir"]) / "vault.key").write_text("SECRET_KEY", encoding="utf-8")
            (tb.workspace / "uploads").mkdir(parents=True, exist_ok=True)
            (tb.workspace / "uploads" / "img.png").write_bytes(b"PNGDATA")
            (tb.workspace / "skills").mkdir(parents=True, exist_ok=True)
            (tb.workspace / "skills" / "demo.md").write_text("# skill", encoding="utf-8")

            s_db = create_snapshot(store, cfg, tb.workspace, mode="db_only")
            with zipfile.ZipFile(s_db["path"]) as zf:
                names = set(zf.namelist())
                self.assertIn("muse.db", names)
                self.assertIn("skills/demo.md", names)
                self.assertNotIn("vault.key", names)
                self.assertNotIn("config.json", names)

            s_full = create_snapshot(store, cfg, tb.workspace, mode="full_migration", include_secrets=False)
            with zipfile.ZipFile(s_full["path"]) as zf:
                names = set(zf.namelist())
                self.assertIn("uploads/img.png", names)
                self.assertIn("manifest.json", names)
                self.assertNotIn("vault.key", names)
        finally:
            td.cleanup()

    def test_lz16_url_canonical_dedup_preserves_path_case_and_all_sources(self):
        self.assertNotEqual(
            _canonical_url("https://Example.COM/Docs/Page"),
            _canonical_url("https://example.com/docs/page"),
        )
        self.assertEqual(
            _canonical_url("https://Example.COM/post?id=1&utm_source=google"),
            _canonical_url("https://example.com/post?utm_campaign=x&id=1"),
        )
        agg = aggregate_results([
            {"ok": True, "node_name": "US1", "egress_region": "us", "result": {"actual_provider": "google", "items": [
                {"title": "A", "url": "https://example.com/item?id=1&utm_source=a"},
                {"title": "Case", "url": "https://example.com/Item"},
            ]}},
            {"ok": True, "node_name": "JP1", "egress_region": "jp", "result": {"actual_provider": "ddg", "items": [
                {"title": "A dup", "url": "https://example.com/item?id=1&utm_source=b"},
            ]}},
        ])
        self.assertEqual(agg["unique_count"], 2)
        self.assertEqual(agg["deduped_count"], 1)
        merged_a = [x for x in agg["items"] if "item?id=1" in x["url"]][0]
        self.assertEqual(len(merged_a["sources"]), 2)

    def test_lz17_approval_daily_counter_exceeds_300_rolling_log(self):
        td, _, store, _ = self._env()
        try:
            for i in range(325):
                record_auto_approval(store, "run_shell", f"cmd {i}", "low", "ok")
            audit = approval_audit_summary(store)
            self.assertEqual(audit["today_auto"], 325)
            self.assertEqual(len(store.get_setting("auto_approval_log")), 300)
        finally:
            td.cleanup()

    def test_lz18_memories_for_prompt_strict_budget_cap(self):
        td, _, store, _ = self._env()
        try:
            for i in range(120):
                store.add_memory("fact", f"高优事实 #{i}", importance=5)
            picked = store.memories_for_prompt("高优", budget=60)
            self.assertLessEqual(len(picked), 60)
        finally:
            td.cleanup()

    def test_lz19_missed_reminder_visible_summary_once(self):
        td, cfg, store, tb = self._env()
        try:
            agent = Agent(cfg, store, llm=None, toolbox=tb)
            old_due = (datetime.now() - timedelta(hours=13)).strftime("%Y-%m-%dT%H:%M")
            rid = store.add_reminder(old_due, "交周报")
            sched = Scheduler(agent, interval=30)
            fired = sched.tick()
            self.assertEqual(len(fired), 1)
            self.assertIn("错过", fired[0]["reply"])
            rem = store._one("SELECT status FROM reminders WHERE id=?", (rid,))
            self.assertEqual(rem["status"], "missed")
            # Second tick must NOT re-report!
            self.assertEqual(sched.tick(), [])
        finally:
            td.cleanup()

    def test_lz12_14_20_source_checks(self):
        java_main = Path("android-native/src/com/muse/agent/MainActivity.java").read_text(encoding="utf-8")
        java_svc = Path("android-native/src/com/muse/agent/NodeWorkerService.java").read_text(encoding="utf-8")
        self.assertIn("autonomous", java_main)
        self.assertIn("serverModes", java_main)
        self.assertNotIn('"3.16.0"', java_svc)
        self.assertIn("unsupported_action", java_svc)
        sh_txt = Path("scripts/install_node.sh").read_text(encoding="utf-8")
        ps_txt = Path("scripts/install_node.ps1").read_text(encoding="utf-8")
        self.assertIn("LINZE_INSTANCE", sh_txt)
        self.assertNotIn('pkill -f "muse worker --hub"', sh_txt)
        self.assertIn("LASTEXITCODE", ps_txt)
        readme = Path("README.md").read_text(encoding="utf-8")
        self.assertIn("Release-v3.21.0", readme)
        self.assertIn("linze-native-v3.17.0.apk", readme)


if __name__ == "__main__":
    unittest.main()
