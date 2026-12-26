"""Unit and integration tests for LinZe Harness² recursive harnessing (v3.11.0)."""
import tempfile
import unittest
from pathlib import Path

from muse.agent import Agent
from muse.evolve import list_lessons
from muse.harness2 import (
    Library,
    assign_anon_ids,
    autotrigger,
    delete_library_entry,
    list_library_entries,
    promote_library_entry,
    run_recursion,
    validate_tree,
)
from muse.routes_content import handle_content_get, handle_content_post
from muse.store import Store


class _DummyLLM:
    def chat(self, messages, tools=None, temperature=0.5, max_tokens=1500):
        return {"content": '{"guardrails.md": "- [LLM-INV] 核对门店日期、口径与异常项。"}', "tool_calls": []}


class TestV311Harness2(unittest.TestCase):
    def _make(self):
        td = tempfile.TemporaryDirectory()
        cfg = {
            "bot_name": "林泽", "user_call": "哥",
            "workspace_dir": td.name + "/ws", "data_dir": td.name + "/data",
            "allow_shell": False, "history_messages": 20,
            "server": {"port": 8765},
            "routing": {"local_zero_token": True, "lazy_tools": True, "max_calls_per_day": 0},
            "llm": {"provider": "openai", "base_url": "http://127.0.0.1:1/v1", "api_key": "", "model": "fake"},
        }
        store = Store(td.name + "/data")
        agent = Agent(cfg, store, _DummyLLM(), aux_llm=_DummyLLM())
        return td, cfg, store, agent

    def test_tree_validation_and_autotrigger(self):
        with self.assertRaises(ValueError):
            validate_tree({"../escape.md": "bad"})
        with self.assertRaises(ValueError):
            validate_tree({"guardrails.md": "key sk-abcdefghijklmnopqrstuvwxyz"})
        with self.assertRaises(ValueError):
            validate_tree({"scripts/bad.py": "def broken(:"})
        tree = {
            "persona.md": "林泽",
            "guardrails.md": "安全",
            "tool_guidance.md": "",
            "skills/sbux_weekly/SKILL.md": "---\ntitle: 周报\ndescription: 汇总星巴克周报\n---\n1. 汇总\n",
        }
        fixed = autotrigger(tree)
        self.assertEqual(fixed, ["sbux_weekly"])
        self.assertIn("sbux_weekly", tree["tool_guidance.md"])
        validate_tree(tree)

    def test_budget_ledger_parallel_and_sequential(self):
        td, cfg, store, agent = self._make()
        try:
            for mode in ("parallel", "sequential"):
                for k in (1, 2):
                    res = run_recursion(
                        store, agent.tools.workspace,
                        f"优化 {mode} k={k} 门店报损分析", domain="starbucks", mode=mode, k=k,
                    )
                    self.assertTrue(res["ok"])
                    lg = res["ledger"]
                    self.assertEqual(lg["R"], 4 * k)
                    self.assertEqual(lg["expected_R"], 4 * k)
                    self.assertEqual(lg["P"], 3 * k)
                    self.assertEqual(lg["expected_P"], 3 * k)
                    self.assertIn(res["chosen_id"], res["id_map"])
            # Deterministic blind selection mapping
            m1 = assign_anon_ids(["agg1", "agg2"], task="same", k=2, mode="agg")
            m2 = assign_anon_ids(["agg1", "agg2"], task="same", k=2, mode="agg")
            self.assertEqual(m1, m2)
        finally:
            store.close()
            td.cleanup()

    def test_library_evidence_gate_promote_and_delete(self):
        td, cfg, store, agent = self._make()
        try:
            lib = Library(Path(store.data_dir) / "harness2_library", "starbucks")
            # Missing evidence must be rejected
            self.assertIsNone(lib.add("bad", {"persona.md": "x"}, task="t", why="w", label="agg1",
                                      experience={"cue": "c", "lesson": "l", "evidence": ""}))

            res = run_recursion(
                store, agent.tools.workspace, "整理星巴克周报与报损归因", domain="starbucks", mode="parallel", k=1
            )
            libs = list_library_entries(Path(store.data_dir))
            self.assertEqual(len(libs), 1)
            eid = res["entry_id"]

            # Promote writes live skill + records evolve lesson
            pr = promote_library_entry(store, agent.tools.workspace, "starbucks", eid)
            self.assertTrue(pr["ok"])
            self.assertTrue(pr["promoted_skills"])
            skill_file = agent.tools.workspace / "skills" / pr["promoted_skills"][0] / "SKILL.md"
            self.assertTrue(skill_file.is_file())
            self.assertGreaterEqual(len(list_lessons(store, domain="starbucks")), 1)

            # Second promote backs up previous SKILL.md
            pr2 = promote_library_entry(store, agent.tools.workspace, "starbucks", eid)
            self.assertTrue(pr2["ok"])
            bdir = agent.tools.workspace / ".skill_backups" / pr["promoted_skills"][0]
            self.assertTrue(bdir.is_dir())
            self.assertGreaterEqual(len(list(bdir.glob("SKILL-*.md"))), 1)

            # Delete removes entry and rebuilds INDEX.md
            self.assertTrue(delete_library_entry(store, "starbucks", eid)["ok"])
            self.assertEqual(list_library_entries(Path(store.data_dir)), [])
            self.assertIn("empty", lib.index.read_text(encoding="utf-8"))
        finally:
            store.close()
            td.cleanup()

    def test_routes_and_agent_tool(self):
        td, cfg, store, agent = self._make()
        try:
            c1, g1 = handle_content_get("/api/harness2", {}, cfg, store, agent)
            self.assertEqual(c1, 200)
            self.assertIn("inventory", g1)

            c2, r2 = handle_content_post(
                "/api/harness2/run",
                {"task": "优化日报模板", "domain": "ops", "mode": "sequential", "k": 1, "use_llm": True},
                cfg, store, agent,
            )
            self.assertEqual(c2, 200)
            self.assertTrue(r2["ok"])
            self.assertEqual(len(r2["library"]), 1)

            c3, p3 = handle_content_post(
                "/api/harness2/promote", {"domain": "ops", "entry_id": r2["entry_id"]}, cfg, store, agent
            )
            self.assertEqual(c3, 200)
            self.assertTrue(p3["ok"])

            # Direct agent tool invocation
            tr = agent.tools.execute("run_harness2", {"task": "复盘本周任务", "domain": "review", "mode": "parallel", "k": 1})
            self.assertTrue(tr["ok"])
            self.assertIn("R=4/4 P=3/3", tr["result"])
        finally:
            store.close()
            td.cleanup()


if __name__ == "__main__":
    unittest.main()
