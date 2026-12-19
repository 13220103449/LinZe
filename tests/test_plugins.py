import base64
import io
import tempfile
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path

from linze.memory import Ledger
from linze.plugins import inspect_package
from linze.runtime import Runtime


def package(parts):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for k, v in parts.items():
            z.writestr(k, v)
    return base64.b64encode(b.getvalue()).decode()


class PluginTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.rt = Runtime(Ledger(Path(d.name) / "empty.sqlite"))
        self.p = self.rt.plugins
        root = Path("examples/event-assistant")
        self.data = package(
            {
                f.relative_to(root).as_posix(): f.read_bytes()
                for f in root.rglob("*")
                if f.is_file()
            }
        )
        self.digest = inspect_package(self.data)["digest"]
        self.chosen = {"skills/coffee-break/SKILL.md": ["放映", "画展开幕"]}

    def test_lifecycle(self):
        pid = self.p.install("operations", self.data, self.digest, self.chosen)
        self.assertTrue(self.rt.router.route("operations", "放映", True)[1])
        self.assertFalse(self.rt.router.route("web", "放映", True)[1])
        self.assertFalse(self.rt.router.route("operations", "晚安", True)[1])
        self.p.change("operations", pid, "disable")
        self.assertFalse(self.rt.router.route("operations", "放映", True)[1])
        with self.assertRaises(ValueError):
            self.rt.decide("operations", 1, True)
        self.p.change("operations", pid, "enable")
        self.assertTrue(self.rt.router.route("operations", "放映", True)[1])
        self.p.change("operations", pid, "remove")
        self.assertFalse(self.rt.router.route("operations", "放映", True)[1])
        self.assertFalse(self.p.list("operations"))

    def test_radar(self):
        self.p.install("operations", self.data, self.digest, self.chosen)
        radar = self.rt.radar
        radar.configure("operations", "咖啡店经理", "茶歇", "测试园区", "放映")
        radar.analyze(
            "operations",
            "测试放映",
            "测试园区 放映9小时 " + str(date.today() + timedelta(days=3)),
        )
        row = radar.view("operations")["items"][0]
        self.assertIn("提前取餐", row["hint"])

    def test_foreign(self):
        for label, manifest, path in [
            ("DSH", "cordis.yml", ".dsh/skills/report.md"),
            ("WorkBuddy", ".workbuddy-plugin/plugin.json", "skills/report/SKILL.md"),
            ("CodeBuddy", ".codebuddy-plugin/plugin.json", "commands/report.md"),
            ("豆包工作", "plugin.json", "skills/report/SKILL.md"),
        ]:
            data = package(
                {
                    "pkg/" + manifest: '{"name":"sample"}',
                    "pkg/" + path: "---\nname: report\n---\n正文",
                    "pkg/mcp.json": "{}",
                    "pkg/hooks/test.js": "throw Error()",
                    "pkg/com.doubao/app/config.json": "{}",
                }
            )
            pkg = inspect_package(data)
            self.assertEqual(pkg["format"], label)
            self.assertIn("mcp.json", pkg["skipped"])
            pid = self.p.install("private", data, pkg["digest"], {path: ["做报告"]})
            self.assertEqual(
                self.rt.router.route("private", "做报告", True)[1], ["正文"]
            )
            self.p.change("private", pid, "remove")

    def test_invalid(self):
        for path in ["../bad", "/bad", "bad/../bad", "C:/bad"]:
            with self.assertRaises(ValueError):
                inspect_package(package({path: "bad"}))
        with self.assertRaises(ValueError):
            self.p.install("operations", self.data, "bad", self.chosen)
        with self.assertRaises(KeyError):
            self.p.install(
                "operations", self.data, self.digest, {**self.chosen, "bad": ["坏包"]}
            )
        self.assertEqual(self.p.list("operations"), [])

    def test_restricted(self):
        data = package(
            {
                ".dsh/skills/a.md": "---\ndisable-model-invocation: true\n---\nNo",
                "src/index.ts": "export function apply(){}",
            }
        )
        pkg = inspect_package(data)
        self.assertFalse(pkg["skills"])
        self.assertEqual(len(pkg["skipped"]), 2)
