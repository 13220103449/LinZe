import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from linze.memory import Ledger
from linze.runtime import Runtime


class SkillTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Ledger(Path(tmp.name) / "test.sqlite")
        self.model = Mock(return_value={"answer": "ok"})
        self.rt = Runtime(self.db, self.model)
        self.s = self.rt.router
        self.ident = self.s.register(
            "operations", "请核对成本", ["spc", "亏损分析", "为什么亏钱"]
        )

    def test_quiet_all_modes(self):
        for mode in ("eco", "balanced", "deep"):
            self.rt.submit("operations", "晚安", mode=mode)
            self.rt.tick()
            self.assertEqual(self.model.call_args.args[1]["approved_methods"], [])
        self.assertFalse(self.rt.state("operations")["skills"])

    def test_scope(self):
        self.assertFalse(self.s.route("private", "亏损分析", True)[1])
        self.assertFalse(self.s.route("operations", "不用技能 亏损分析", True)[1])
        self.assertEqual(
            self.s.route("operations", "门店为什么亏钱", True)[1], ["请核对成本"]
        )
        self.assertEqual(self.s.route("operations", "看SPC", True)[1], ["请核对成本"])
        self.assertFalse(self.s.route("operations", "ASPCX", True)[1])

    def test_disable_restart(self):
        self.rt.decide("operations", self.ident, False)
        s = Runtime(self.db).router
        self.assertFalse(s.route("operations", "SPC", True)[1])
        self.assertFalse(s.route("operations", f"/skill {self.ident} test", True)[1])
        self.rt.decide("operations", self.ident, True)
        self.assertTrue(s.route("operations", "SPC", True)[1])

    def test_tie(self):
        self.s.register("operations", "另一个方法", ["spc"])
        self.rt.submit("operations", "SPC")
        self.rt.tick()
        self.model.assert_not_called()
        self.assertEqual(
            self.rt.state("operations")["jobs"][0]["status"], "choose_skill"
        )
        self.assertEqual(
            self.s.route("operations", "/skill 1 SPC", True)[1], ["请核对成本"]
        )

    def test_early_skill(self):
        for n in range(50):
            self.s.register("operations", f"other {n}", [f"报表{n}"])
        self.rt.submit("operations", "做亏损分析")
        self.rt.tick()
        self.assertEqual(
            self.model.call_args.args[1]["approved_methods"], ["请核对成本"]
        )

    def test_delegate(self):
        self.model.side_effect = [
            {
                "tasks": [
                    {"role": "operations", "brief": "计算"},
                    {"role": "web", "brief": "开发"},
                ]
            },
            {"answer": "a"},
            {"ok": True, "reason": "yes"},
            {"answer": "b"},
            {"ok": True, "reason": "ok"},
            {"answer": "ok"},
        ]
        self.rt.submit("operations", "任务 亏损分析并开发网站")
        self.rt.tick()
        messages = [str(x.args[1]) for x in self.model.call_args_list]
        self.assertEqual([i for i, x in enumerate(messages) if "请核对成本" in x], [1])
