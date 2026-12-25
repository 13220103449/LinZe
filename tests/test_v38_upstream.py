"""Regression tests for upstream-inspired v3.8.0 improvements."""
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from muse.agent import Agent
from muse.jobs import enqueue, get_job, retry_job, steer_job
from muse.llm import LLMError
from muse.proactive import _log_once, goal_opportunity_hints
from muse.routes_content import handle_content_get, handle_content_post
from muse.store import Store


class _CountingLLM:
    model = "counting-fake"

    def __init__(self, reply="收到", raise_err=None):
        self.calls = 0
        self.reply = reply
        self.raise_err = raise_err

    def chat(self, messages, tools=None, temperature=0.5, max_tokens=1500):
        self.calls += 1
        if self.raise_err is not None:
            raise self.raise_err
        return {"content": self.reply, "tool_calls": []}


class TestV38Upstream(unittest.TestCase):
    def _make(self, llm):
        td = tempfile.TemporaryDirectory()
        cfg = {
            "bot_name": "林泽", "user_call": "哥",
            "workspace_dir": td.name + "/ws", "data_dir": td.name + "/data",
            "allow_shell": False, "history_messages": 10,
            "server": {"port": 8765},
            "routing": {"local_zero_token": True, "max_calls_per_day": 0},
            "llm": {"provider": "openai", "base_url": "http://127.0.0.1:1/v1", "api_key": "", "model": "fake"},
        }
        store = Store(td.name + "/data")
        agent = Agent(cfg, store, llm, aux_llm=llm)
        return td, cfg, store, agent

    def test_store_context_manager_and_indexes(self):
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / "data") as s:
                idx_names = {r["name"] for r in s._all(
                    "SELECT name FROM sqlite_master WHERE type='index'"
                )}
                for expected in (
                    "idx_messages_conv_id",
                    "idx_messages_client_id",
                    "idx_memories_status_cat",
                    "idx_usage_created_at",
                    "idx_bot_tasks_bot_id",
                    "idx_reminders_status_due",
                ):
                    self.assertIn(expected, idx_names)

    def test_client_msg_id_idempotency(self):
        llm = _CountingLLM(reply="只回复一次")
        td, cfg, store, agent = self._make(llm)
        try:
            r1 = agent.chat("帮我看看今天的计划", conversation_id=1, client_msg_id="req-abc-123")
            r2 = agent.chat("帮我看看今天的计划", conversation_id=1, client_msg_id="req-abc-123")
            self.assertEqual(llm.calls, 1)
            self.assertEqual(r1["reply"], "只回复一次")
            self.assertEqual(r2["reply"], "只回复一次")
            self.assertTrue(r2.get("deduplicated"))
            self.assertEqual(r1["message_id"], r2["message_id"])
            self.assertEqual(r1["user_message_id"], r2["user_message_id"])
        finally:
            store.close()
            td.cleanup()

    def test_error_codes_propagated(self):
        llm = _CountingLLM(raise_err=LLMError("HTTP 429 rate limit", code="LLM_RATE_LIMIT"))
        td, cfg, store, agent = self._make(llm)
        try:
            r = agent.chat("触发限流", conversation_id=1)
            self.assertEqual(r.get("error_code"), "LLM_RATE_LIMIT")
            self.assertIn("429", r.get("error", ""))

            cfg["routing"]["max_calls_per_day"] = 1
            store.log_llm_usage("fake", "openai", "chat", 10, True)
            rb = agent.chat("触发预算熔断", conversation_id=1)
            self.assertEqual(rb.get("error_code"), "BUDGET_EXCEEDED")
        finally:
            store.close()
            td.cleanup()

    def test_skill_catalog_cache_and_usage_tracking(self):
        llm = _CountingLLM()
        td, cfg, store, agent = self._make(llm)
        try:
            res = agent.tools.execute("save_skill", {
                "slug": "sbux-check",
                "title": "星巴克巡检",
                "description": "门店日检流程",
                "content": "1. 查销售\n2. 查报损",
            })
            self.assertTrue(res["ok"])
            lines1 = agent._skill_catalog_lines()
            self.assertEqual(len(lines1), 1)
            sig1 = agent._skill_cache_sig
            # Second call hits cache with identical signature
            lines2 = agent._skill_catalog_lines()
            self.assertEqual(lines2, lines1)
            self.assertEqual(agent._skill_cache_sig, sig1)
            # Load skill records durable hit count in a single setting dict
            loaded = agent.tools.execute("load_skill", {"slug": "sbux-check"})
            self.assertTrue(loaded["ok"])
            self.assertIn("查销售", loaded["result"])
            agent.tools.execute("load_skill", {"slug": "sbux-check"})
            usage = store.get_setting("skill_usage", {})
            self.assertEqual(usage["sbux-check"]["count"], 2)
            # Invalidate + add another skill updates catalog
            agent.tools.execute("save_skill", {
                "slug": "git-release", "title": "发布流程", "content": "打标签发布",
            })
            lines3 = agent._skill_catalog_lines()
            self.assertEqual(len(lines3), 2)
        finally:
            store.close()
            td.cleanup()

    def test_compaction_cooldown_prevents_churn(self):
        llm = _CountingLLM(reply="滚动摘要内容")
        td, cfg, store, agent = self._make(llm)
        try:
            for i in range(36):
                store.add_message("user", f"消息 {i}", conversation_id=1)
            store.set_setting("summary", {
                "text": "刚刚压缩过", "upto": 1, "archived_count": 1,
                "updated_at": datetime.now().isoformat(),
            })
            agent._maybe_summarize(sync=False, conversation_id=1)
            self.assertEqual(llm.calls, 0)
            # sync=True bypasses cooldown for explicit compaction verification
            agent._maybe_summarize(sync=True, conversation_id=1)
            self.assertEqual(llm.calls, 1)
        finally:
            store.close()
            td.cleanup()

    def test_steer_job_and_retry_needs_review(self):
        llm = _CountingLLM()
        td, cfg, store, agent = self._make(llm)
        try:
            j = enqueue(store, kind="bot_task", title="整理周报",
                        payload={"bot_name": "星巴克", "task": "整理周报"}, bot_name="星巴克")
            sr = steer_job(store, j["id"], "记得加上杯量环比")
            self.assertTrue(sr["ok"])
            updated = get_job(store, j["id"])
            self.assertIn("杯量环比", updated["payload"]["context"])
            # Mark needs_review and verify retry_job accepts it
            store._exec("UPDATE jobs SET status='needs_review' WHERE id=?", (j["id"],))
            self.assertTrue(retry_job(store, j["id"]))
            self.assertEqual(get_job(store, j["id"])["status"], "queued")
        finally:
            store.close()
            td.cleanup()

    def test_goal_opportunity_hints_and_log_once(self):
        import io
        from contextlib import redirect_stderr
        llm = _CountingLLM()
        td, cfg, store, agent = self._make(llm)
        try:
            store.add_memory("goal", "年底前开发星巴克茶歇自动报价小程序")
            hints = goal_opportunity_hints(store, limit=3)
            self.assertGreaterEqual(len(hints), 1)
            self.assertIn("茶歇", hints[0]["goal"])
            buf = io.StringIO()
            with redirect_stderr(buf):
                _log_once("test-v38-key-unique", "hello", cooldown_sec=60.0)
                _log_once("test-v38-key-unique", "hello again", cooldown_sec=60.0)
            self.assertEqual(buf.getvalue().strip().splitlines(), ["hello"])
        finally:
            store.close()
            td.cleanup()

    def test_routes_content_endpoints(self):
        llm = _CountingLLM()
        td, cfg, store, agent = self._make(llm)
        try:
            store.add_memory("goal", "每周练三次篮球提升体能")
            code, body = handle_content_post(
                "/api/notes/add", {"kind": "idea", "title": "新点子", "content": "测试内容"}, cfg, store, agent
            )
            self.assertEqual(code, 200)
            self.assertTrue(body["ok"])
            c2, notes = handle_content_get("/api/notes", {}, cfg, store, agent)
            self.assertEqual(c2, 200)
            self.assertEqual(len(notes["notes"]), 1)
            c3, opps = handle_content_get("/api/opportunities", {"limit": ["3"]}, cfg, store, agent)
            self.assertEqual(c3, 200)
            self.assertGreaterEqual(len(opps["hints"]), 1)
            c4, pool = handle_content_get("/api/llm/pool", {}, cfg, store, agent)
            self.assertEqual(c4, 200)
            self.assertIn("providers", pool)
            self.assertIsNone(handle_content_get("/api/does_not_exist", {}, cfg, store, agent))
        finally:
            store.close()
            td.cleanup()


if __name__ == "__main__":
    unittest.main()
