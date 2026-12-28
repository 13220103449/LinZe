"""Deep upstream-port regression tests for LinZe v3.9.0."""
import json
import tempfile
import unittest
from pathlib import Path

from muse.agent import Agent
from muse.approval import (
    MAX_ALWAYS_ALLOW,
    evaluate,
    grant_always_allow,
    list_always_allow,
    revoke_always_allow,
)
from muse.groups import BotLoopGuard
from muse.llm import LLMError, _backoff_delay, _parse_retry_after
from muse.llm_pool import (
    add_model,
    add_provider,
    clear_model_health,
    model_health,
    pick_model_for_task,
    report_model_outcome,
)
from muse.redact import redact_secrets, redact_url
from muse.routes_ops import handle_ops_get, handle_ops_post
from muse.search import build_fts_query, cjk_search_text, search_fts
from muse.store import Store
from muse.tool_repair import (
    coerce_tool_args,
    extract_plain_text_tool_calls,
    repair_json_args,
)


class _BrokenSummaryLLM:
    def chat(self, messages, tools=None, temperature=0.3, max_tokens=800):
        raise LLMError("HTTP 503 temporary outage", code="LLM_SERVER_ERROR")


class _PlainTextToolLLM:
    def __init__(self):
        self.n = 0

    def chat(self, messages, tools=None, temperature=0.5, max_tokens=1500):
        self.n += 1
        if self.n == 1:
            return {"content": '好的我先查一下\n[tool:remember] {"category": "fact", "content": "测试门店是丙店", "importance": "4",}', "tool_calls": []}
        return {"content": "已经记下啦！", "tool_calls": []}


class TestV39DeepUpstream(unittest.TestCase):
    def _make(self, llm):
        td = tempfile.TemporaryDirectory()
        cfg = {
            "bot_name": "林泽", "user_call": "哥",
            "workspace_dir": td.name + "/ws", "data_dir": td.name + "/data",
            "allow_shell": True, "history_messages": 10,
            "server": {"port": 8765},
            "routing": {"local_zero_token": True, "max_calls_per_day": 0},
            "llm": {"provider": "openai", "base_url": "http://127.0.0.1:1/v1", "api_key": "", "model": "fake"},
        }
        store = Store(td.name + "/data")
        agent = Agent(cfg, store, llm, aux_llm=llm)
        return td, cfg, store, agent

    def test_redact_url_and_secrets(self):
        u = "https://alice:s3cret@api.example.com/hook?api_key=XYZ999&keep=ok&x_amz_security_token=AAA&%61ccess_token=BBB"
        r = redact_url(u)
        self.assertNotIn("s3cret", r)
        self.assertNotIn("XYZ999", r)
        self.assertNotIn("AAA", r)
        self.assertNotIn("BBB", r)
        self.assertIn("keep=ok", r)

        tg = "https://api.telegram.org/bot12345678:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw/getMe"
        self.assertIn("/bot***/getMe", redact_url(tg))

        blob = "fail key=sk-abcdefghijklmnopqrstuvwxyz token=ghp_123456789012345678901234 Authorization: Bearer supersecrettoken123456"
        out = redact_secrets(blob)
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", out)
        self.assertNotIn("123456789012345678901234", out)
        self.assertNotIn("supersecrettoken123456", out)
        # LLMError automatically redacts message
        err = LLMError(f"bad request to {u}")
        self.assertNotIn("XYZ999", str(err))

    def test_tool_repair_and_coercion(self):
        raw = "```json\n{\"count\": \"42\", \"ok\": \"true\", \"tags\": \"[\\\"a\\\", \\\"b\\\"]\",}\n```"
        parsed = repair_json_args(raw)
        self.assertEqual(parsed["count"], "42")
        schema = {
            "type": "object",
            "properties": {
                "count": {"type": "integer"},
                "ok": {"type": "boolean"},
                "tags": {"type": "array"},
                "note": {"type": "string"},
            },
        }
        coerced = coerce_tool_args({**parsed, "note": "123"}, schema)
        self.assertIs(coerced["count"], 42)
        self.assertIs(coerced["ok"], True)
        self.assertEqual(coerced["tags"], ["a", "b"])
        self.assertEqual(coerced["note"], "123")  # string field preserved!

        txt = '让我查一下\n<function=remember>{"category":"fact","content":"hi"}</function>\n[tool:evil] {"x":1}'
        cleaned, calls = extract_plain_text_tool_calls(txt, {"remember"})
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["function"]["name"], "remember")
        self.assertIn("[tool:evil]", cleaned)

    def test_agent_executes_repaired_plain_text_tool_and_blocks_when_disallowed(self):
        llm = _PlainTextToolLLM()
        td, cfg, store, agent = self._make(llm)
        try:
            res = agent.chat("帮我记下丙店", conversation_id=1)
            self.assertEqual(res["reply"], "已经记下啦！")
            mems = [m for m in store.list_memories() if "丙店" in m["content"]]
            self.assertEqual(len(mems), 1)
            self.assertEqual(mems[0]["importance"], 4)  # coerced from "4"!

            # Proactive allow_tools=False MUST still block plain-text tool calls
            llm2 = _PlainTextToolLLM()
            agent.llm = llm2
            agent.proactive("companion", "打个招呼")
            self.assertEqual(len([m for m in store.list_memories() if "丙店" in m["content"]]), 1)
        finally:
            store.close()
            td.cleanup()

    def test_cjk_fts5_search(self):
        td = tempfile.TemporaryDirectory()
        store = Store(td.name)
        try:
            self.assertIn("\u200b", cjk_search_text("星巴克茶歇报价"))
            self.assertTrue(build_fts_query("帮我查一下茶歇报价方案"))
            store.add_memory("goal", "年底前上线星巴克茶歇自动报价小程序")
            store.add_message("user", "昨天讨论了星巴克门店报损流程和咖啡豆库存", conversation_id=1)
            r = search_fts(store, "茶歇报价")
            self.assertEqual(r["engine"], "fts5-cjk")
            self.assertEqual(len(r["memories"]), 1)
            self.assertIn("茶歇", r["memories"][0]["content"])
            self.assertNotIn("\u200b", r["memories"][0]["content"])
            r2 = search_fts(store, "门店报损")
            self.assertEqual(len(r2["messages"]), 1)
            self.assertIn("报损", r2["messages"][0]["content"])
        finally:
            store.close()
            td.cleanup()

    def test_retry_after_and_backoff_helpers(self):
        self.assertEqual(_parse_retry_after({"Retry-After": "3"}), 3.0)
        self.assertIsNone(_parse_retry_after({"Retry-After": "invalid"}))
        d = _backoff_delay(0, base=1.0, cap=4.0)
        self.assertGreaterEqual(d, 0.8)
        self.assertLessEqual(d, 1.2)

    def test_llm_pool_health_quarantine_and_failover(self):
        clear_model_health()
        td = tempfile.TemporaryDirectory()
        store = Store(td.name)
        try:
            p = add_provider(store, "Primary", "https://api1.example/v1", "k1", "gpt-4o-mini", "fast")
            add_model(store, p["id"], "deepseek-chat", "fast")
            first = pick_model_for_task(store, preferred_tier="fast")
            self.assertEqual(first["model"], "gpt-4o-mini")
            report_model_outcome(p["id"], "gpt-4o-mini", False, "LLM_RATE_LIMIT")
            h = model_health(p["id"], "gpt-4o-mini")
            self.assertFalse(h["healthy"])
            self.assertGreater(h["cooldown_sec"], 0)
            # Routes around quarantined model to healthy sibling!
            second = pick_model_for_task(store, preferred_tier="fast")
            self.assertEqual(second["model"], "deepseek-chat")
            # Auth failure triggers longer quarantine
            report_model_outcome(p["id"], "deepseek-chat", False, "LLM_AUTH")
            self.assertGreater(model_health(p["id"], "deepseek-chat")["cooldown_sec"], 1000)
            # Recovery clears health
            report_model_outcome(p["id"], "gpt-4o-mini", True)
            self.assertTrue(model_health(p["id"], "gpt-4o-mini")["healthy"])
        finally:
            clear_model_health()
            store.close()
            td.cleanup()

    def test_group_bot_loop_guard(self):
        g = BotLoopGuard(max_events=4, window_sec=60, cooldown_sec=60, max_hops=3)
        g.reset_for_human(1)
        self.assertEqual(g.admit_bot_turn(1, "A", "msg1"), (True, "ok"))
        self.assertEqual(g.admit_bot_turn(1, "A", "msg1"), (False, "duplicate"))
        self.assertEqual(g.admit_bot_turn(1, "B", "msg2"), (True, "ok"))
        self.assertEqual(g.admit_bot_turn(1, "C", "msg3"), (True, "ok"))
        self.assertEqual(g.admit_bot_turn(1, "D", "msg4"), (False, "max_hops"))
        g.hold(1, "LLM_AUTH")
        self.assertEqual(g.admit_bot_turn(1, "A", "msg5"), (False, "held"))
        g.reset_for_human(1)
        self.assertEqual(g.admit_bot_turn(1, "A", "msg5"), (True, "ok"))

    def test_always_allow_bounds_red_lines_and_revoke(self):
        td = tempfile.TemporaryDirectory()
        store = Store(td.name)
        ws = Path(td.name) / "ws"
        ws.mkdir()
        try:
            # Hard red lines rejected
            self.assertFalse(grant_always_allow(store, "delete_file", {"path": "a.txt"})["ok"])
            self.assertFalse(grant_always_allow(store, "publish_site", {"slug": "demo"})["ok"])
            self.assertFalse(grant_always_allow(store, "run_shell", {"command": "rm -rf /tmp/x"})["ok"])
            self.assertFalse(grant_always_allow(store, "run_shell", {"command": "cat ~/.ssh/id_rsa"})["ok"])
            from muse.approval import set_policy
            set_policy(store, "strict")
            # Safe custom command can be always-allowed even in strict mode, and revoked cleanly
            gr = grant_always_allow(store, "run_shell", {"command": "python3 scripts/daily.py"})
            self.assertTrue(gr["ok"])
            ok, risk, reason = evaluate(store, ws, "run_shell", {"command": "python3 scripts/daily.py"})
            self.assertTrue(ok)
            self.assertEqual(risk, "low")
            self.assertIn("始终允许", reason)
            rev = revoke_always_allow(store, gr["key"])
            self.assertTrue(rev["ok"])
            ok2, _, _ = evaluate(store, ws, "run_shell", {"command": "python3 scripts/daily.py"})
            self.assertFalse(ok2)
            # Bound enforced
            self.assertEqual(MAX_ALWAYS_ALLOW, 200)
            self.assertEqual(list_always_allow(store), [])
        finally:
            store.close()
            td.cleanup()

    def test_context_budget_deterministic_fallback_and_storage_maintain(self):
        llm = _BrokenSummaryLLM()
        td, cfg, store, agent = self._make(llm)
        try:
            for i in range(15):
                store.add_message("user", f"测试长对话内容 {i} 截止日期 2026-12-31", conversation_id=1)
            code, budget = handle_ops_get("/api/context/budget", {"cid": ["1"]}, cfg, store, agent)
            self.assertEqual(code, 200)
            self.assertGreater(budget["estimated_tokens"], 0)
            self.assertEqual(budget["context_window"], 128_000)

            comp = agent.compact_conversation(conversation_id=1, keep_recent=4)
            self.assertTrue(comp["ok"])
            self.assertTrue(comp["fallback"])
            self.assertIn("2026-12-31", comp["summary"])

            c2, maint = handle_ops_post("/api/storage/maintain", {"force": True}, cfg, store, agent)
            self.assertEqual(c2, 200)
            self.assertTrue(maint["vacuumed"])
            self.assertGreater(maint["db_bytes"], 0)
        finally:
            store.close()
            td.cleanup()


if __name__ == "__main__":
    unittest.main()
