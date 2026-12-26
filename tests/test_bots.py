import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from linze.memory import Ledger
from linze.mobile import Devices
from linze.runtime import Runtime


class Team(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.db = Ledger(Path(root.name) / "test.db")
        self.calls = []

        def model(system, data):
            self.calls.append((system, data))
            if "draft" in data:
                return {"ok": True, "reason": "验收通过"}
            return {"answer": "合成分析"}

        self.model = model
        self.rt = Runtime(self.db, self.model)

    def ask(self, message):
        job = self.rt.web_submit("private", message)
        self.rt.tick()
        return self.result(job)

    def result(self, job):
        with self.db.db() as c:
            return json.loads(c.execute("SELECT result FROM jobs WHERE id=?", (job,)).fetchone()[0])

    def bots(self):
        return self.rt.state("private")["bots"]

    def test_question_and_creation(self):
        self.assertIn("创建", self.ask("你可以创建bot吗")["answer"])
        self.assertEqual(self.calls, [])
        self.assertFalse(self.bots())
        self.assertIn("创建", self.ask("你能帮我创建一个 Bot 吗？")["answer"])
        self.ask("帮我创建一个专门负责门店经营分析的 Bot，以后让他帮我分析经营报告、损耗和订货情况。")
        self.rt = Runtime(self.db, self.model)
        row, = self.bots()
        self.assertEqual(row["name"], "门店经营分析")
        self.assertIn("订货", row["duty"])
        self.assertFalse(self.rt.state("web")["bots"])
        self.assertIn("已有", self.ask("创建 Bot 门店经营分析，负责其他事情")["answer"])
        self.assertEqual([row], self.bots())
        self.assertFalse(self.calls)
        self.db.write("private", "不相关", "不应共享的资料", pinned=True)
        result = self.ask("让门店经营分析帮我分析这份报告")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["tasks"][0]["role"], row["id"])
        self.assertEqual(len(self.calls), 2)
        self.assertIn("订货", str(self.calls[0][1]))
        self.assertNotIn("不应共享", str(self.calls))

    def test_untrusted_and_question(self):
        self.rt.submit("private", "创建 Bot 编审，负责检查文字")
        self.rt.tick()
        self.ask("创建一个写作Bot可以吗？")
        self.ask("帮我创建一个 Telegram Bot")
        self.assertFalse(self.bots())

    def test_paused_and_changed(self):
        self.ask("创建 Bot 校对，负责检查错别字")
        row, = self.bots()
        job = self.rt.web_submit("private", "@校对 检查标题")
        self.rt.manage_bot("private", **dict(row, enabled=False))
        self.rt.tick()
        self.assertNotEqual(self.result(job)["status"], "completed")
        self.assertIn("暂停", self.ask("@校对 检查标题")["answer"])
        with self.assertRaises(ValueError):
            self.rt.manage_bot("web", **row)
        with self.assertRaises(ValueError):
            self.rt.manage_bot("private", **row)
        self.assertFalse(self.calls)
        self.ask("启用 Bot 校对")
        self.assertTrue(self.bots()[0]["enabled"])

    def test_keyword_and_offline(self):
        self.rt.manage_bot("private", name="校对", duty="检查错字", keyword="检查标题", budget="eco")
        result = self.ask("请检查标题里的错字")
        self.assertEqual(result["usage"]["mode"], "eco")
        self.assertEqual(len(self.calls), 2)
        self.rt = Runtime(self.db)
        plan = self.ask("交给校对：检查标题")
        self.assertEqual(plan["status"], "planned")
        self.assertIn("预演", plan["answer"])

    def test_reserved_and_ambiguous(self):
        for name in ("周报编辑","校对"):
            self.rt.manage_bot("private",name=name,duty="周报",keyword="周报")
        self.assertIn("多个",self.ask("整理周报")["answer"])
        self.ask("本周简报")
        self.ask("记住 周报=周三")
        self.assertFalse(self.calls)
        with self.assertRaises(ValueError):
            self.rt.manage_bot("private",name="林泽",duty="周报")
        self.assertNotIn("已在当前",self.ask("怎么创建 Bot")["answer"])
        self.assertEqual(len(self.bots()),2)

    def test_revision_and_rework(self):
        self.ask("创建 Bot Team A，负责审阅标题")
        replies = iter([{"answer":"原稿"},{"ok":False,"reason":"缺标题"},
                        {"answer":"有标题"},{"ok":True,"reason":"通过"}])
        self.rt.model = lambda system, data: next(replies)
        result = self.ask("@Team A 写一份短文")
        self.assertEqual(result["answer"],"有标题")
        self.assertEqual(len(result["usage"]["calls"]),4)
        self.assertIn("Team A",self.ask("团队进度")["answer"])

    def test_pause_during_draft_stops_review_and_discards_result(self):
        self.rt.manage_bot("private", name="校对", duty="检查错字")
        row, = self.bots()

        def model(system, data):
            self.calls.append(data)
            self.rt.manage_bot("private", **dict(row, enabled=False))
            return {"answer": "过期草稿"}

        self.rt.model = model
        result = self.ask("@校对 检查标题")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(result["status"], "paused")
        self.assertTrue(result["assignment_stale"])
        self.assertIn("重新派单", result["answer"])
        self.assertNotIn("过期草稿", str(result))

    def test_changed_assignment_cannot_publish_after_review(self):
        from linze.runtime import run

        self.rt.manage_bot("private", name="校对", duty="检查错字")
        row, = self.bots()

        def run_then_change(*args, **kwargs):
            result = run(*args, **kwargs)
            self.rt.manage_bot("private", **dict(row, duty="只校对人名"))
            return result

        with patch("linze.runtime.run", side_effect=run_then_change):
            result = self.ask("@校对 检查标题")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(result["status"], "paused")
        self.assertTrue(result["assignment_stale"])
        self.assertNotIn("合成分析", str(result))
        result = self.ask("@校对 检查人名")
        self.assertEqual(result["status"], "completed")
        self.assertIn("只校对人名", str(self.calls[-2][1]))

    def test_cancel_creation(self):
        self.rt.web_submit("private", "创建 Bot 作家，负责写作")
        with self.db.db() as c:
            c.execute("UPDATE jobs SET status='cancelled'")
        self.rt.tick()
        self.assertFalse(self.bots())

    def test_phone_and_replay(self):
        d = Devices(self.db)
        token = d.call("/pair", "", dict(code=d.invite("private"),label="fixture"))["token"]
        data = dict(text="创建一个写作 Bot，负责起草文案",event="fixture-1")
        first = d.call("/send",token,data)
        self.assertEqual(first,d.call("/send",token,data))
        self.rt.tick()
        self.assertEqual(self.bots()[0]["name"], "写作")
        self.assertFalse(self.calls)
