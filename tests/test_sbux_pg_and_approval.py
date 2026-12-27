"""Unit tests for rule_key_for hashing, read-only sed -n, and sbux_pg_query SQL guard."""
from __future__ import annotations

import unittest

from muse.approval import is_readonly_shell, rule_key_for
from muse.router import select_tool_names
from muse.sbux_pg import sbux_pg_query, validate_readonly_sql


class TestSbuxPgAndApprovalFixes(unittest.TestCase):
    def test_rule_key_for_distinguishes_same_prefix_commands(self):
        prefix = "cd ~/.openclaw/workspace/agents/starbucks && python3 -c \"" + ("x = 1; " * 35)
        k1 = rule_key_for("run_shell", {"command": prefix + "print('SAFE')\""})
        k2 = rule_key_for("run_shell", {"command": prefix + "os.system('EVIL')\""})
        self.assertNotEqual(k1, k2)
        self.assertTrue(k1.startswith("shell:"))

    def test_sed_readonly_only_allows_line_print(self):
        self.assertTrue(is_readonly_shell("sed -n '60,200p' scripts/sat_adt_export.py")[0])
        self.assertTrue(is_readonly_shell("cd ~/.openclaw/workspace/agents/starbucks && sed -n '1,40p' scripts/sat_adt_export.py")[0])
        for bad in (
            "sed -i 's/a/b/' file.txt",
            "sed -n '1e id' file.txt",
            "sed -n '1w /tmp/out' file.txt",
            "sed -f evil.sed file.txt",
            "sed -n '1,5p' config.json",
        ):
            self.assertFalse(is_readonly_shell(bad)[0], f"should block: {bad}")

    def test_readonly_sql_validator(self):
        for ok_sql in (
            "SELECT 1",
            "SELECT table_name FROM information_schema.tables WHERE table_schema='public';",
            "WITH cte AS (SELECT 1 AS n) SELECT * FROM cte",
            "EXPLAIN SELECT * FROM sbux_half_hour_adt_interval LIMIT 5",
            "SELECT 'DELETE FROM x' AS literal_ok",
        ):
            ok, _, err = validate_readonly_sql(ok_sql)
            self.assertTrue(ok, f"should allow: {ok_sql} ({err})")
        for bad_sql in (
            "DELETE FROM sbux_half_hour_adt_interval",
            "UPDATE sbux_half_hour_adt_interval SET x=1",
            "INSERT INTO t VALUES (1)",
            "DROP TABLE t",
            "SELECT 1; DROP TABLE t",
            "WITH d AS (DELETE FROM t RETURNING *) SELECT * FROM d",
            "COPY t TO '/tmp/x'",
            "SELECT pg_read_file('/etc/passwd')",
            "SELECT 1 /* unclosed comment",
        ):
            ok, _, _ = validate_readonly_sql(bad_sql)
            self.assertFalse(ok, f"should block: {bad_sql}")
            res = sbux_pg_query(bad_sql)
            self.assertFalse(res["ok"])
            self.assertEqual(res["error_code"], "SQL_BLOCKED")

    def test_router_wakes_sbux_pg_query(self):
        sel = select_tool_names("帮我查昨天星巴克半小时 ADT", {"remember", "sbux_pg_query", "load_skill"})
        self.assertIn("sbux_pg_query", sel)
        self.assertIn("load_skill", sel)
        sel2 = select_tool_names("报数的时候 UPT 怎么算", {"remember", "sbux_pg_query", "load_skill"})
        self.assertIn("load_skill", sel2)
        self.assertIn("sbux_pg_query", sel2)

    def test_lessons_for_prompt_ranks_by_query_relevance(self):
        import tempfile
        from muse.evolve import lessons_for_prompt, record_lesson
        from muse.store import Store
        with tempfile.TemporaryDirectory() as tmp:
            with Store(tmp + "/data") as store:
                record_lesson(store, "starbucks-baoshu", "UPT 用四舍五入", "必须 floor 截断取整")
                for i in range(10):
                    record_lesson(store, "unrelated", f"无关错误 {i}", f"无关修复 {i}")
                top = lessons_for_prompt(store, limit=3, query="报数 UPT 怎么算")
                self.assertTrue(top[0].startswith("- [starbucks-baoshu]"), top)

    def test_final_wrap_compact_rescue_when_reasoning_returns_empty(self):
        import tempfile
        from muse.agent import Agent
        from muse.store import Store

        class _StubLLM:
            def __init__(self):
                self.calls = 0

            def chat(self, messages, tools=None, temperature=None, max_tokens=None):
                self.calls += 1
                if tools:
                    return {"content": "", "tool_calls": [{"id": f"c{self.calls}", "function": {"name": "get_current_time", "arguments": "{}"}}]}
                # First final_wrap returns empty (simulates <think> exhaustion); compact rescue succeeds
                if any("不要长篇推理" in str(m.get("content")) for m in messages):
                    return {"content": "", "tool_calls": []}
                return {"content": "已完成紧凑总结：时间正常。", "tool_calls": []}

        with tempfile.TemporaryDirectory() as tmp:
            cfg = {"workspace_dir": tmp + "/ws", "data_dir": tmp + "/data", "max_tool_steps": 1}
            with Store(cfg["data_dir"]) as store:
                ag = Agent(cfg, store, _StubLLM())
                reply, used = ag._run([{"role": "user", "content": "几点"}], "几点", allow_tools=True, max_steps=1)
                self.assertEqual(len(used), 1)
                self.assertIn("紧凑总结", reply)

    def test_step0_empty_reasoning_retries_instead_of_stalling(self):
        import tempfile
        from muse.agent import Agent
        from muse.store import Store

        class _Step0EmptyLLM:
            def __init__(self):
                self.calls = 0

            def chat(self, messages, tools=None, temperature=None, max_tokens=None):
                self.calls += 1
                if self.calls == 1:
                    return {"content": "", "tool_calls": []}
                return {"content": "FY27 W13 是 2026-12-21 至 2026-12-27。", "tool_calls": []}

        with tempfile.TemporaryDirectory() as tmp:
            cfg = {"workspace_dir": tmp + "/ws", "data_dir": tmp + "/data", "max_tool_steps": 3}
            with Store(cfg["data_dir"]) as store:
                ag = Agent(cfg, store, _Step0EmptyLLM())
                reply, used = ag._run([{"role": "user", "content": "FY27 W13 是几号到几号"}], "FY27 W13 是几号到几号", allow_tools=True, max_steps=3)
                self.assertEqual(used, [])
                self.assertIn("2026-12-21", reply)
                self.assertIn("2026-12-27", reply)

    def test_run_shell_redirects_pg_and_xlsx_without_pending_approval(self):
        import tempfile
        from muse.store import Store
        from muse.tools import Toolbox
        with tempfile.TemporaryDirectory() as tmp:
            cfg = {"workspace_dir": tmp + "/ws", "data_dir": tmp + "/data", "allow_shell": True}
            with Store(cfg["data_dir"]) as store:
                tb = Toolbox(cfg, store)
                r1 = tb.execute("run_shell", {"command": "/Users/fs/.openclaw/pg_venv/bin/python3 -c 'print(1)'"})
                self.assertFalse(r1["ok"])
                self.assertIsNone(r1["pending_id"])
                self.assertIn("sbux_pg_query", r1["result"])
                r2 = tb.execute("run_shell", {"command": "python3 -c \"import zipfile; z=zipfile.ZipFile('a.xlsx')\""})
                self.assertFalse(r2["ok"])
                self.assertIsNone(r2["pending_id"])
                self.assertIn("inspect_spreadsheet", r2["result"])


if __name__ == "__main__":
    unittest.main()
