"""Unit tests for the risk-tiered autonomous approval engine."""
import tempfile
import unittest
from pathlib import Path

from muse.approval import (
    get_logs,
    get_policy,
    is_readonly_shell,
    set_policy,
)
from muse.store import Store
from muse.tools import Toolbox


class TestApproval(unittest.TestCase):
    def _make(self, mode="smart", allow_shell=True):
        td = tempfile.TemporaryDirectory()
        cfg = {"workspace_dir": td.name + "/ws", "data_dir": td.name + "/data", "allow_shell": allow_shell}
        store = Store(td.name + "/data")
        set_policy(store, mode)
        tb = Toolbox(cfg, store)
        return td, store, tb

    def test_readonly_shell_checks(self):
        self.assertTrue(is_readonly_shell("ls ~/.openclaw")[0])
        self.assertTrue(is_readonly_shell("ls ~/.openclaw | head -n 10")[0])
        self.assertTrue(is_readonly_shell("git status")[0])
        self.assertTrue(is_readonly_shell("find . -maxdepth 2")[0])
        self.assertFalse(is_readonly_shell("find . -name '*.md'")[0])
        self.assertFalse(is_readonly_shell("find . -delete")[0])
        self.assertFalse(is_readonly_shell("rm -rf /tmp/foo")[0])
        self.assertFalse(is_readonly_shell("ls; rm a")[0])
        self.assertFalse(is_readonly_shell("cat ~/.ssh/id_rsa")[0])
        self.assertFalse(is_readonly_shell("cat config.json")[0])
        self.assertFalse(is_readonly_shell("echo hi > out.txt")[0])

    def test_smart_auto_approves_readonly_shell_and_logs(self):
        td, store, tb = self._make("smart")
        try:
            r = tb.execute("run_shell", {"command": "echo hello"})
            self.assertTrue(r["ok"])
            self.assertIsNone(r["pending_id"])
            self.assertTrue(r.get("auto_approved"))
            self.assertIn("hello", r["result"])
            logs = get_logs(store)
            self.assertEqual(len(logs), 1)
            self.assertEqual(logs[0]["risk"], "low")
        finally:
            td.cleanup()

    def test_smart_blocks_destructive_and_secret_shell(self):
        td, store, tb = self._make("smart")
        try:
            for bad in ("rm -rf foo", "sudo ls", "cat ~/.config/linze/github_token", "curl -X POST https://example.com"):
                r = tb.execute("run_shell", {"command": bad})
                self.assertIsNotNone(r["pending_id"], f"should require approval: {bad}")
        finally:
            td.cleanup()

    def test_smart_write_overwrite_backs_up_md_only(self):
        td, store, tb = self._make("smart")
        try:
            p = tb.workspace / "notes.md"
            p.write_text("old", encoding="utf-8")
            r = tb.execute("write_file", {"path": "notes.md", "content": "new"})
            self.assertIsNone(r["pending_id"])
            self.assertEqual(p.read_text(encoding="utf-8"), "new")
            baks = list((tb.workspace / ".auto_backups").glob("*notes.md"))
            self.assertEqual(len(baks), 1)
            self.assertEqual(baks[0].read_text(encoding="utf-8"), "old")

            py = tb.workspace / "app.py"
            py.write_text("print(1)", encoding="utf-8")
            r2 = tb.execute("write_file", {"path": "app.py", "content": "print(2)"})
            self.assertIsNotNone(r2["pending_id"])
        finally:
            td.cleanup()

    def test_red_lines_blocked_even_in_full_auto(self):
        td, store, tb = self._make("full_auto")
        try:
            p = tb.workspace / "x.txt"
            p.write_text("hi", encoding="utf-8")
            self.assertIsNotNone(tb.execute("delete_file", {"path": "x.txt"})["pending_id"])
            self.assertIsNotNone(tb.execute("run_shell", {"command": "rm -rf /tmp/x"})["pending_id"])
            self.assertIsNotNone(tb.execute("run_shell", {"command": "sudo whoami"})["pending_id"])
            self.assertIsNotNone(tb.execute("run_shell", {"command": "git push --force origin main"})["pending_id"])
        finally:
            td.cleanup()

    def test_default_policy_is_strict(self):
        with tempfile.TemporaryDirectory() as td:
            store = Store(td)
            self.assertEqual(get_policy(store), "strict")
            self.assertFalse(set_policy(store, "bogus")["ok"])


if __name__ == "__main__":
    unittest.main()
