import json
import tempfile
import unittest
from pathlib import Path

from linze.memory import Ledger
from linze.life import Life
from linze.runtime import Runtime
from linze.overview import overview


class Overview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.rt = Runtime(Ledger(self.root/"local.sqlite"))
        self.life = Life(self.root/"local.sqlite.life.sqlite")

    def view(self, query="", scope="private"):
        return overview(self.rt, self.life, scope, query)

    def test_permissions(self):
        self.rt.db.write("private","花园","兰花")
        self.rt.db.write("web","花园","百合")
        self.rt.db.write("private","旧","花园",expires="2000-01-01T00:00:00+00:00")
        self.rt.db.write("private","已删","花园")
        self.rt.db.write("private","已删","",forget=True)
        self.rt.web_submit("web","花园隐藏")
        items = self.view("花园")["items"]
        self.assertEqual(len(items),1)
        self.assertIn("兰花",items[0]["text"])
        self.assertNotIn("兰花",str(self.view("花园","web")))
        self.assertNotIn("health",self.view(scope="web"))
        with self.assertRaises(ValueError):
            self.view("a"*129)

    def test_revoked(self):
        self.life.call("private","grant","读书")
        entry = dict(id="note",version=1,kind="文章",at="2026-01-01T00:00:00+00:00",data={"text":"花园"})
        self.life.call("private","import","读书",text=json.dumps(entry,ensure_ascii=False))
        self.assertEqual(len(self.view("花园")["items"]),1)
        self.assertFalse(self.view("花园","web")["items"])
        self.life.call("private","archive","读书",key="note")
        self.assertFalse(self.view("花园")["items"])
        self.life.call("private","restore","读书",key="note")
        self.life.call("private","revoke","读书")
        self.assertFalse(self.view("花园")["items"])

    def test_timeline(self):
        from linze.overview import timeline
        ident = self.rt.web_submit("private","回忆 车票")
        self.rt.tick()
        history = timeline(self.rt,"private",ident)
        self.assertEqual(history[0]["state"],"queued")
        self.assertEqual(history[-1]["state"],"recalled")
        with self.assertRaises(ValueError):
            timeline(self.rt,"web",ident)

    def test_daily_local(self):
        def fail(*args):
            raise AssertionError("must not call model")
        self.rt.model = fail
        self.rt.web_submit("private","今日简报")
        self.rt.tick()
        row = self.rt.state("private")["jobs"][0]
        self.assertIn("需关注",json.loads(row["result"])["answer"])
        self.assertRegex(json.loads(row["result"])["answer"],r"截至 [0-9]{2}月[0-9]{2}日 [0-9]{2}:[0-9]{2}")

    def test_handoff(self):
        chat = self.rt.conversation("private","设计")["id"]
        ident = self.rt.web_submit("private","花园设计",chat=chat)
        self.assertEqual(self.view()["counts"]["pending"],1)
        self.assertEqual(self.view("花园")["items"][0]["chat"],chat)
        self.rt.tick()
        self.assertEqual(self.view()["counts"]["pending"],0)
        with self.rt.db.db() as c:
            c.execute("UPDATE jobs SET status='failed',result=? WHERE id=?",
                      (json.dumps(dict(answer="回复", usage=dict(calls=[dict(model="local",total=11)]))),ident))
        self.assertEqual(self.view()["counts"]["review"],1)
        self.assertEqual(self.view("回复")["items"][0]["id"],ident)
        self.assertEqual(self.view()["models"][0]["tokens"],11)
        self.assertFalse(self.view("%")["items"])
