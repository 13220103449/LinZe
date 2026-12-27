"""Unit tests for Cloudflare Pages helper and Worker sentinel assets."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from muse import cloudflare
from muse.router import select_tool_names
from muse.store import Store
from muse.tools import Toolbox


class TestCloudflareKit(unittest.TestCase):
    def test_status_unauthenticated_hint(self):
        class _P:
            returncode = 1
            stdout = "You are not authenticated. Please run `wrangler login`."
            stderr = ""
        with patch.object(cloudflare, "find_wrangler", return_value="/fake/wrangler"), \
             patch("subprocess.run", return_value=_P()):
            st = cloudflare.cf_pages_status()
            self.assertTrue(st["installed"])
            self.assertFalse(st["authenticated"])
            self.assertIn("wrangler login", st["hint"])

    def test_deploy_extracts_pages_url_and_requires_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "ws"
            site = ws / "sites" / "demo"
            site.mkdir(parents=True)
            (site / "index.html").write_text("<h1>demo</h1>", encoding="utf-8")
            cfg = {"workspace_dir": str(ws), "data_dir": str(Path(tmp) / "data")}
            with Store(cfg["data_dir"]) as store:
                tb = Toolbox(cfg, store)
                pend = tb.execute("cf_pages_deploy", {"slug": "demo"})
                self.assertIsNotNone(pend["pending_id"])

                class _OK:
                    returncode = 0
                    stdout = "Deployment complete! Take a peek over at https://linze-demo.pages.dev"
                    stderr = ""
                with patch.object(cloudflare, "find_wrangler", return_value="/fake/wrangler"), \
                     patch("subprocess.run", return_value=_OK()):
                    out = tb.execute("cf_pages_deploy", {"slug": "demo"}, approved=True)
                    data = json.loads(out["result"])
                    self.assertTrue(data["ok"])
                    self.assertEqual(data["url"], "https://linze-demo.pages.dev")

    def test_router_wakes_cf_pages_tools(self):
        avail = {"remember", "cf_pages_status", "cf_pages_deploy", "create_site"}
        sel = select_tool_names("帮我把这个网页部署到 cloudflare pages", avail)
        self.assertIn("cf_pages_deploy", sel)
        self.assertIn("cf_pages_status", sel)


if __name__ == "__main__":
    unittest.main()
