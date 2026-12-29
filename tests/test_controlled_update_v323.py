"""Real temporary-Git-repo E2E tests for controlled one-click Worker updates (v3.23.0)."""
from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from muse import __version__
from muse.node_mesh import init_mesh_schema
from muse.routes_content import handle_content_post
from muse.store import Store
from muse.worker import execute_worker_action, perform_controlled_self_update


def _run_git(cwd: Path, *args: str) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return r.stdout.strip()


class TestControlledUpdateV323(unittest.TestCase):
    def _make_git_pair(self, base: Path) -> tuple[Path, Path]:
        origin = base / "origin.git"
        work = base / "work"
        clone = base / "worker_clone"
        origin.mkdir()
        work.mkdir()
        _run_git(origin, "init", "--bare", "-b", "main")
        _run_git(work, "init", "-b", "main")
        _run_git(work, "config", "user.email", "test@example.com")
        _run_git(work, "config", "user.name", "Test")
        (work / "muse").mkdir()
        (work / "muse" / "__init__.py").write_text('__version__ = "1.0.0"\n', encoding="utf-8")
        (work / "muse" / "worker.py").write_text("OK = True\n", encoding="utf-8")
        (work / "muse" / "node_mesh.py").write_text("OK = True\n", encoding="utf-8")
        _run_git(work, "add", ".")
        _run_git(work, "commit", "-m", "v1.0.0")
        _run_git(work, "tag", "v1.0.0")
        _run_git(work, "remote", "add", "origin", str(origin))
        _run_git(work, "push", "-u", "origin", "main", "--tags")
        _run_git(base, "clone", "-b", "main", str(origin), str(clone))
        return work, clone

    def test_gates_dirty_tree_invalid_ref_clean_update_and_rollback(self):
        self.assertGreaterEqual(tuple(int(x) for x in __version__.split(".")[:3]), (3, 23, 0))
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            work, clone = self._make_git_pair(base)

            # 1) Disabled by default
            r_off = execute_worker_action("self_update", {"target_ref": "main"}, repo_dir=clone, allow_self_update=False)
            self.assertFalse(r_off["ok"])
            self.assertEqual(r_off["error_code"], "SELF_UPDATE_DISABLED")

            # 2) Rejects invalid/injection target refs
            for bad in ("main; rm -rf /", "https://evil.example/a.git", "v2", "../foo"):
                rb = perform_controlled_self_update(clone, bad, allow_self_update=True)
                self.assertFalse(rb["ok"])
                self.assertEqual(rb["error_code"], "INVALID_TARGET_REF")

            # 3) Rejects dirty tracked working tree
            (clone / "muse" / "worker.py").write_text("DIRTY = True\n", encoding="utf-8")
            rd = perform_controlled_self_update(clone, "main", allow_self_update=True)
            self.assertFalse(rd["ok"])
            self.assertEqual(rd["error_code"], "DIRTY_WORKTREE")
            _run_git(clone, "checkout", "--", "muse/worker.py")

            # 4) Clean fast-forward update to v1.1.0 passes py_compile + import check
            (work / "muse" / "__init__.py").write_text('__version__ = "1.1.0"\n', encoding="utf-8")
            _run_git(work, "add", ".")
            _run_git(work, "commit", "-m", "v1.1.0")
            _run_git(work, "tag", "v1.1.0")
            _run_git(work, "push", "origin", "main", "--tags")
            ok_u = perform_controlled_self_update(clone, "main", allow_self_update=True, expected_version="1.1.0")
            self.assertTrue(ok_u["ok"], ok_u)
            self.assertEqual(ok_u["new_version"], "1.1.0")
            self.assertTrue(ok_u["changed"])
            self.assertTrue(ok_u["restart_required"])

            # 5) Broken syntax commit pushed to origin -> AUTOMATIC rollback to v1.1.0!
            good_sha = _run_git(clone, "rev-parse", "HEAD")
            (work / "muse" / "worker.py").write_text("def broken(:\n", encoding="utf-8")
            _run_git(work, "add", ".")
            _run_git(work, "commit", "-m", "broken")
            _run_git(work, "push", "origin", "main")
            fail_u = perform_controlled_self_update(clone, "main", allow_self_update=True)
            self.assertFalse(fail_u["ok"])
            self.assertEqual(fail_u["error_code"], "SELF_CHECK_FAILED")
            self.assertTrue(fail_u["rolled_back"])
            self.assertEqual(_run_git(clone, "rev-parse", "HEAD"), good_sha)
            self.assertEqual((clone / "muse" / "worker.py").read_text(encoding="utf-8"), "OK = True\n")

    def test_hub_endpoint_requires_confirm_and_rejects_local(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = {"server": {"port": 8765}}
            store = Store(td)
            init_mesh_schema(store)
            c1, r1 = handle_content_post("/api/nodes/self_update", {"id": 1}, cfg, store, None)
            self.assertEqual(c1, 400)
            self.assertIn("confirm", r1["error"])
            c2, r2 = handle_content_post("/api/nodes/self_update", {"id": 1, "confirm": True}, cfg, store, None)
            self.assertEqual(c2, 400)
            self.assertIn("主控", r2["error"])
            # Bad target ref rejected before dispatching
            c3, r3 = handle_content_post("/api/nodes/self_update", {"id": 2, "confirm": True, "target_ref": "bad;id"}, cfg, store, None)
            self.assertEqual(c3, 400)
            # Remote node dispatches with side_effect=True
            store._exec("INSERT INTO nodes(id, name, url, region, conn_mode, created_at) VALUES (2, 'US-1', 'reverse://u1', 'us', 'reverse_poll', '2026-12-28T00:00:00')")
            with patch("muse.node_mesh.dispatch_and_wait", return_value={"ok": True, "result": {"ok": True}}) as m:
                c4, _ = handle_content_post("/api/nodes/self_update", {"id": 2, "confirm": True, "target_ref": "v3.23.0"}, cfg, store, None)
                self.assertEqual(c4, 200)
                self.assertTrue(m.call_args.kwargs["side_effect"])
                self.assertEqual(m.call_args.args[1], "self_update")


if __name__ == "__main__":
    unittest.main()
