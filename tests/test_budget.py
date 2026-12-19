import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from linze.budget import Meter, Pause, pack
from linze.memory import Ledger
from linze.provider import from_env
from linze.runtime import Runtime


class BudgetTests(unittest.TestCase):
    def test_single_review_preserved(self):
        with tempfile.TemporaryDirectory() as t:
            m = Mock(
                side_effect=[
                    {"tasks": [{"role": "web", "brief": "测试"}]},
                    {"answer": "第一版"},
                    {"ok": False, "reason": "检查离线"},
                    {"answer": "修订版"},
                    {"ok": True, "reason": "通过"},
                ]
            )
            rt = Runtime(Ledger(Path(t) / "test.db"), m)
            rt.submit("web", "任务 网站测试")
            rt.tick()
            r = json.loads(rt.state("web")["jobs"][0]["result"])
            self.assertEqual(r["answer"], "修订版")
            self.assertEqual(
                [c["stage"] for c in r["usage"]["calls"]],
                ["拆单", "执行", "验收", "返工", "验收"],
            )

    def test_large_prompt_not_sent(self):
        m = Mock()
        with self.assertRaises(Pause):
            Meter(m, "eco")("", {"question": "文" * 11000})
        m.assert_not_called()

    def test_max_calls(self):
        m = Meter(Mock(return_value={"answer": "a"}), "eco")
        for i in range(6):
            m("a", {})
        with self.assertRaises(Pause):
            m("a", {})

    def test_followup(self):
        history = [
            {"question": "别的", "answer": "x" * 600},
            {"question": "写通知", "answer": "昨天的活动"},
        ]
        packet = pack("再改短点", [], [], history, "balanced")
        self.assertEqual(packet["recent_dialogue"][-1], history[-1])
        self.assertFalse(pack("编程", [], [], history, "balanced")["recent_dialogue"])

    def test_provider_usage(self):
        with (
            patch.dict(
                "os.environ",
                dict(
                    LINZE_KEY="fake",
                    LINZE_URL="https://example.invalid/v1",
                    LINZE_MODEL="x",
                ),
            ),
            patch("linze.provider.build_opener") as op,
        ):
            op.return_value.open.return_value.__enter__.return_value.read.return_value = json.dumps(
                {
                    "choices": [{"message": {"content": '{"answer":"ok"}'}}],
                    "usage": {
                        "prompt_tokens": 25,
                        "completion_tokens": 4,
                        "total_tokens": 29,
                        "prompt_tokens_details": {"cached_tokens": 10},
                    },
                }
            ).encode()
            m = Meter(from_env(), "balanced")
            m("a", {})
            self.assertEqual(m.summary()["total"], 29)
            self.assertEqual(m.summary()["calls"][0]["cached"], 10)
            self.assertFalse(m.summary()["estimated"])
            self.assertEqual(
                json.loads(op.return_value.open.call_args.args[0].data)["max_tokens"],
                3200,
            )
