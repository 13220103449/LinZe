import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from linze.hub import Router
from linze.memory import Ledger
from linze.runtime import Runtime
from linze.budget import Meter, Pause
from linze import learning


class Growth(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.db=Ledger(Path(t.name)/"learning.db")
        self.log=[]
        def endpoint(label):
            def call(system,data,cap,row):
                self.log.append((label,data))
                if label=="fast" and "升级测试" in data.get("question",""):
                    return {"escalate":True}
                return {"answer":"有用的内容"*20}
            call.model_name=label
            return call
        self.model=Router(endpoint("main"),endpoint("fast"),endpoint("expert"))
        self.rt=Runtime(self.db,self.model)

    def submit(self,q,scope="private"):
        job=self.rt.submit(scope,q)
        self.assertTrue(self.rt.tick())
        with self.db.db() as c:
            payload=json.loads(c.execute("SELECT result FROM jobs WHERE id=?",(job,)).fetchone()[0])
        return job[:10],payload

    def test_routing(self):
        self.submit("翻译成英文 早安")
        self.submit("分析门店报表")
        _,r=self.submit("升级测试")
        self.assertEqual([x for x,_ in self.log],["fast","expert","fast","expert"])
        self.assertEqual(len(r["usage"]["calls"]),2)
        self.assertIn("轻量回答未通过",self.submit("模型用量")[1]["answer"])
        with self.db.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM charges").fetchone()[0],4)
        self.assertEqual(len(self.log),4)

    def test_budget_upgrade(self):
        m=Meter(self.model,"eco")
        m.ceiling=1520
        with self.assertRaises(Pause):
            m("test",dict(question="升级测试"))
        self.assertEqual(len(self.log),1)

    def test_repeated_signals(self):
        self.submit("伙伴会口语化，10分钟以内")
        self.submit("写伙伴会")
        self.assertNotIn("writing_preferences",self.log[-1][1])
        self.submit("下周伙伴会要口语化，十分钟")
        self.rt=Runtime(self.db,self.model)
        self.submit("准备伙伴会")
        self.assertEqual(set(self.log[-1][1]["writing_preferences"]),{"口语化","十分钟以内"})
        for q,s in [("准备伙伴会","operations"),("写周报","private"),("不用技能 伙伴会","private")]:
            self.submit(q,s)
            self.assertNotIn("writing_preferences",self.log[-1][1])
        self.submit("伙伴会这次正式一点")
        self.assertNotIn("口语化",self.log[-1][1]["writing_preferences"])

    def test_edit_and_rollback(self):
        for q in ["周报A","周报B"]:
            i,_=self.submit(q)
            for _ in range(2):
                self.submit("定稿 "+i+" 今天有进步，明天继续努力，注意休息。")
            if q=="周报A":
                self.assertFalse(learning.methods(self.db,"private","周报"))
        self.assertIn("精简",self.submit("成长档案")[1]["answer"])
        self.submit("回退学习 1")
        self.submit("周报简短")
        self.assertFalse(learning.methods(self.db,"private","周报"))
        self.submit("恢复学习 1")
        self.submit("周报精简")
        self.assertTrue(learning.methods(self.db,"private","周报"))

    def test_background_limit(self):
        self.db.log("private","material",dict(project="书",original="第一章"))
        with patch.dict("os.environ",LINZE_STUDY="1",LINZE_STUDY_TOKENS="1"):
            self.rt.personal.study()
            self.rt.tick()
        self.assertFalse(self.log)

    def test_team_learns_from_repair_and_freezes(self):
        accepted=True
        def model(system,data):
            if "roles" in data:
                return dict(tasks=[dict(role="operations",brief="起草")])
            if "draft" in data:
                return dict(ok=accepted and data["draft"]=="已返工",reason="检查数据来源")
            return dict(answer="已返工" if "revision" in data else "草稿")
        self.rt.model=model
        for i in range(2):
            self.submit("任务 起草月报"+str(i))
        self.assertIn("数据来源",learning.methods(self.db,"private","月报")[0][1])
        accepted=False
        for i in range(2):
            _,r=self.submit("任务 核对月报"+str(i))
            self.assertEqual(r["status"],"needs_review")
        self.assertFalse(learning.methods(self.db,"private","月报"))

    def test_no_learning_from_untrusted_data(self):
        for _ in range(2):
            self.submit("请分析这条阅读笔记，以下内容仅为材料。请精简","reading")
            self.submit("这次伙伴会精简")
        self.assertFalse(learning.methods(self.db,"reading","阅读笔记"))
        self.assertFalse(learning.methods(self.db,"private","伙伴会"))

    def test_precedence(self):
        self.assertEqual(self.model.choose("",{"draft":"a"},"eco")[1],"专家")
        self.assertEqual(self.model.choose("",{"question":"你好"},"deep")[1],"专家")
        self.assertEqual(self.model.choose("",{"question":"你好","recent_dialogue":[{}]},"balanced")[1],"主模型")
        self.assertEqual(self.model.choose("",{"question":"你好","documents":[]},"balanced")[1],"主模型")

    def test_escalation_history(self):
        for ident in ("1","2"):
            with self.db.db() as c:
                learning.routing_result(c,"private","写周报",ident,[{"can_promote":True},{"promote":True}])
        self.assertFalse(learning.avoid_fast(self.db,"web","写周报"))
        self.submit("写周报")
        self.assertEqual(self.log[-1][0],"main")
        self.assertFalse(learning.avoid_fast(self.db,"private","写周报"))

    def test_local_stays_local(self):
        r=Router(1,2,3,local=4)
        self.assertEqual(r.choose("",{"question":"分析报表"},"eco")[0],4)
