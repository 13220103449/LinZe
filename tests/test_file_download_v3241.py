"""Permanent regression tests for downloadable workspace files (v3.24.1)."""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from muse.agent import Agent
from muse.approval import set_policy
from muse.server import serve_in_thread
from muse.store import Store
from muse.tools import Toolbox


class FileDownloadTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.ws = self.root / "ws"
        self.data = self.root / "data"
        self.ws.mkdir()
        self.data.mkdir()
        self.token = "tok-test-dl-12345"
        self.cfg = {
            "workspace_dir": str(self.ws),
            "data_dir": str(self.data),
            "allow_shell": False,
            "server": {"host": "127.0.0.1", "port": 0, "access_token": self.token},
            "bot_name": "林泽",
            "user_call": "哥",
            "llm": {"provider": "openai", "base_url": "", "api_key": "", "model": "mock"},
        }
        self.store = Store(str(self.data))
        set_policy(self.store, "autonomous")
        self.tb = Toolbox(self.cfg, self.store)
        self.agent = Agent(self.cfg, self.store, llm=object(), toolbox=self.tb)
        self.httpd = serve_in_thread(self.agent, self.cfg, scheduler=False)
        self.port = self.httpd.server_address[1]

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.store.close()
        self._td.cleanup()

    def _get(self, path: str, auth: bool = True):
        sep = "&" if "?" in path else "?"
        url = f"http://127.0.0.1:{self.port}{path}" + (f"{sep}token={self.token}" if auth else "")
        req = urllib.request.Request(url)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, dict(resp.headers.items()), resp.read()
        except urllib.error.HTTPError as e:
            try:
                body = e.read()
            finally:
                e.close()
            return e.code, dict(e.headers.items()), body

    def test_write_file_returns_download_link_and_endpoint_serves_utf8(self) -> None:
        res = self.tb.execute("write_file", {"path": "outputs/林泽_模拟订单统计.txt", "content": "验收码 LZ-5J3D3M\n合计 174.20 元"})
        self.assertTrue(res["ok"])
        self.assertIn("[林泽_模拟订单统计.txt](/api/files/download?path=outputs/", res["result"])

        q = urllib.parse.quote("outputs/林泽_模拟订单统计.txt", safe="/")
        code, hdrs, body = self._get(f"/api/files/download?path={q}")
        self.assertEqual(code, 200)
        self.assertEqual(body.decode("utf-8"), "验收码 LZ-5J3D3M\n合计 174.20 元")
        self.assertIn("attachment", hdrs.get("Content-Disposition", ""))
        self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")

        # Auth is strictly required
        code_unauth, _, _ = self._get(f"/api/files/download?path={q}", auth=False)
        self.assertEqual(code_unauth, 401)

    def test_inline_img_vs_forced_attachment_and_active_types(self) -> None:
        (self.ws / "uploads").mkdir(exist_ok=True)
        (self.ws / "uploads" / "ok.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (self.ws / "uploads" / "evil.svg").write_text("<svg onload=alert(1)></svg>", encoding="utf-8")
        (self.ws / "outputs" / "page.html").parent.mkdir(exist_ok=True)
        (self.ws / "outputs" / "page.html").write_text("<script>alert(1)</script>", encoding="utf-8")

        c1, h1, _ = self._get("/api/files/raw?path=uploads/ok.png")
        self.assertEqual(c1, 200)
        self.assertNotIn("Content-Disposition", h1)

        c2, h2, _ = self._get("/api/files/raw?path=uploads/evil.svg")
        self.assertEqual(c2, 200)
        self.assertIn("attachment", h2.get("Content-Disposition", ""))
        self.assertEqual(h2.get("Content-Type"), "application/octet-stream")

        c3, h3, _ = self._get("/api/files/raw?path=outputs/page.html")
        self.assertEqual(c3, 200)
        self.assertIn("attachment", h3.get("Content-Disposition", ""))
        self.assertEqual(h3.get("Content-Type"), "application/octet-stream")

    def test_blocks_traversal_dotfiles_secrets_and_outside_symlink(self) -> None:
        outside = self.root / "outside_secret.txt"
        outside.write_text("TOP_SECRET", encoding="utf-8")
        for p in (".auto_backups", "outputs", "skills/demo"):
            (self.ws / p).mkdir(parents=True, exist_ok=True)
        (self.ws / ".auto_backups" / "old.txt").write_text("bak", encoding="utf-8")
        (self.ws / "outputs" / ".env").write_text("KEY=1", encoding="utf-8")
        (self.ws / "outputs" / "vault.key").write_text("SECRET", encoding="utf-8")
        (self.ws / "skills" / "demo" / "SKILL.md").write_text("skill", encoding="utf-8")
        sym = self.ws / "outputs" / "escape.txt"
        sym.symlink_to(outside)

        self.assertEqual(self._get("/api/files/download?path=outputs/../../etc/passwd")[0], 400)
        self.assertEqual(self._get("/api/files/download?path=.auto_backups/old.txt")[0], 403)
        self.assertEqual(self._get("/api/files/download?path=outputs/.env")[0], 403)
        self.assertEqual(self._get("/api/files/download?path=outputs/vault.key")[0], 403)
        self.assertEqual(self._get("/api/files/download?path=skills/demo/SKILL.md")[0], 403)
        self.assertEqual(self._get("/api/files/download?path=outputs/escape.txt")[0], 403)

    def test_ui_markdown_renders_download_and_legacy_workspace_links(self) -> None:
        html = (Path(__file__).resolve().parent.parent / "muse" / "ui.html").read_text(encoding="utf-8")
        m_esc = re.search(r"function esc\(s\)\{[^\n]+\}", html)
        m_safe = re.search(r"function _isSafeDeliverableRel\(rel\)\{.*?\n\}", html, flags=re.S)
        m_raw = re.search(r"function fileRawUrl\(rel, forceDownload = false\)\{.*?\n\}", html, flags=re.S)
        m_md = re.search(r"function md\(src\)\{.*?\n\}", html, flags=re.S)
        self.assertTrue(all([m_esc, m_safe, m_raw, m_md]), "missing JS helpers in ui.html")

        js = "\n".join([
            "const state = { workspace: '/Users/fs/MuseWorkspace' };",
            "const TOKEN = '';",
            m_esc.group(0),
            m_safe.group(0),
            m_raw.group(0),
            m_md.group(0),
            "console.log(JSON.stringify({",
            "  legacy: md('[林泽_模拟订单统计.txt](/Users/fs/MuseWorkspace/outputs/林泽_模拟订单统计.txt)'),",
            "  api_dl: md('[结果.txt](/api/files/download?path=outputs/%E6%B5%8B%E8%AF%95.txt)'),",
            "  ext: md('[官网](https://example.com)'),",
            "  secret: md('[bad](/Users/fs/MuseWorkspace/.auto_backups/secret.txt)'),",
            "  xss: md('[evil](javascript:alert(1))'),",
            "}));",
        ])
        proc = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True)
        out = json.loads(proc.stdout)
        self.assertIn('href="/api/files/download?path=outputs%2F', out["legacy"])
        self.assertIn("download>📎 林泽_模拟订单统计.txt</a>", out["legacy"])
        # Must NOT double-encode %E6%B5%8B%E8%AF%95 -> %25E6...
        self.assertNotIn("%25E6", out["api_dl"])
        self.assertIn("download>📎 结果.txt</a>", out["api_dl"])
        self.assertIn('<a href="https://example.com" target="_blank" rel="noopener">官网</a>', out["ext"])
        self.assertNotIn("<a ", out["secret"])
        self.assertNotIn("<a ", out["xss"])


if __name__ == "__main__":
    unittest.main()
