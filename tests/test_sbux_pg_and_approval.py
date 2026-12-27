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
        sel = select_tool_names("帮我查昨天星巴克半小时 ADT", {"remember", "sbux_pg_query"})
        self.assertIn("sbux_pg_query", sel)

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
