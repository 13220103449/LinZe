import json
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from linze.core import run
from linze.provider import from_env

PLAN = {"tasks": [{"role": "web", "brief": "给出网站测试方案"}]}
FAIL = {"ok": False, "reason": "缺少断网测试"}
PASS = {"ok": True, "reason": "已包含断网测试"}


class TestCore(unittest.TestCase):
    def test_multi(self):
        result = run("门店网站")
        self.assertEqual(["operations", "web"], [t["role"] for t in result["tasks"]])
        self.assertEqual("planned", result["status"])

    def test_default(self):
        self.assertEqual("general", run("hello")["tasks"][0]["role"])

    def test_blank(self):
        with self.assertRaises(ValueError):
            run(" ")

    def test_retry(self):
        model = Mock(
            side_effect=[
                PLAN,
                {"answer": "v1"},
                FAIL,
                {"answer": "v2"},
                PASS,
                {"answer": "summary"},
            ]
        )
        events = []
        r = run(
            "website", model, context={"reading": "unrelated"}, on_event=events.append
        )
        self.assertEqual("completed", r["status"])
        self.assertEqual("summary", r["answer"])
        self.assertEqual(events, r["events"])
        self.assertNotIn("unrelated", str(model.call_args_list))
        self.assertEqual(FAIL["reason"], model.call_args_list[3].args[1]["revision"])

    def test_stop(self):
        model = Mock(side_effect=[PLAN, {"answer": "a"}, FAIL, {"answer": "b"}, FAIL])
        self.assertEqual("needs_review", run("web", model)["status"])
        self.assertEqual(5, model.call_count)

    def test_bad_verdict(self):
        model = Mock(
            side_effect=[PLAN, {"answer": "a"}, {"ok": "false", "reason": "bad"}]
        )
        with self.assertRaises(ValueError):
            run("web", model)

    def test_unknown(self):
        with self.assertRaises(ValueError):
            run("web", Mock(return_value={"tasks": [{"role": "shell", "brief": "x"}]}))

    def test_bad_url(self):
        with patch.dict(
            "os.environ",
            {
                "LINZE_URL": "http://example.invalid",
                "LINZE_KEY": "fake",
                "LINZE_MODEL": "test",
            },
        ):
            with self.assertRaises(ValueError):
                from_env()

    def test_cli(self):
        raw = subprocess.check_output([sys.executable, "-m", "linze", "--json", "阅读"])
        self.assertEqual("reading", json.loads(raw)["tasks"][0]["role"])

    def test_multi_review(self):
        model = Mock(
            side_effect=[
                {"tasks": PLAN["tasks"] + [{"role": "reading", "brief": "引用"}]},
                {"answer": "a"},
                PASS,
                {"answer": "b"},
                PASS,
                {"answer": "c"},
            ]
        )
        r = run("website", model, context={"reading": "chapter"})
        self.assertEqual(2, len(r["tasks"]))
        self.assertEqual("chapter", model.call_args_list[3].args[1]["context"])
        self.assertIsNone(model.call_args_list[1].args[1]["context"])
