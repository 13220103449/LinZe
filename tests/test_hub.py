import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from linze.hub import Router, consult
from linze.memory import Ledger
from linze.runtime import Runtime


class HubTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Ledger(Path(folder.name)/"db")
        self.rt = Runtime(self.db)

    def ask(self, text):
        ident = self.rt.submit("private", text)
        self.rt.tick()
        with self.db.db() as c:
            row = c.execute("SELECT result FROM jobs WHERE id=?", (ident,)).fetchone()
        return json.loads(row[0])

    def test_conflict(self):
        self.ask("记住 称呼=小树")
        self.ask("记住 称呼=小树")
        self.assertEqual(self.ask("记住 称呼=小李")["status"], "conflict")
        self.assertEqual(len(self.db.history("private","称呼")),1)
        self.ask("更正 称呼=小李")
        self.assertIn("小李", self.ask("我的画像")["answer"])

    def test_resume(self):
        calls = []
        def model(system,data):
            calls.append(system)
            if "roles" in data:
                return {"tasks":[{"role":"web","brief":"写方案"}]}
            if "draft" not in data:
                return {"answer":"方案"}
            if len(calls)==3:
                raise TimeoutError()
            return {"ok":True,"reason":"满足"}
        self.rt.model=model
        self.assertEqual(self.ask("任务 做网页")["status"],"failed")
        job=self.rt.state("private")["jobs"][0]["id"]
        self.rt=Runtime(self.db,model)
        with self.assertRaises(ValueError):
            self.rt.resume("reading",job,"balanced")
        self.rt.resume("private",job,"balanced")
        self.rt.tick()
        self.assertEqual(len(calls),4)
        self.assertEqual(self.rt.state("private")["jobs"][0]["status"],"completed")

    def test_route(self):
        r=Router(1,2,3,{"web":4})
        self.assertEqual(r.choose("",{"roles":[]}, "balanced")[0],2)
        self.assertEqual(r.choose("你是网站管理员。",{"brief":"x"}, "balanced")[0],4)
        self.assertEqual(r.choose("",{"draft":"x"}, "balanced")[0],3)
        self.assertEqual(r.choose("",{"question":"x"}, "balanced")[0],1)

    def test_shortcut(self):
        def run(cmd,**kw):
            self.assertEqual(cmd[2],"Demo")
            self.assertEqual(Path(cmd[4]).read_text(encoding="utf8"),"写代码")
            self.assertNotIn("LINZE_KEY",kw["env"])
            Path(cmd[6]).write_text("test")
        with patch("linze.hub.sys.platform","darwin"), patch.dict("os.environ",LINZE_SHORTCUT_CODE="Demo",LINZE_KEY="private"), patch("linze.hub.subprocess.run",run):
            self.assertIn("test",consult("写代码")["answer"])

    def test_interest(self):
        p=self.rt.projects
        p.save("private","书","验证",5,"等待","授权")
        self.ask("授权还没拿到")
        r=p.view("private")
        self.assertIsNone(r["suggestion"])
        self.assertTrue(r["plans"][0]["match"])

    def test_strict_roles(self):
        from linze.budget import Pause
        from types import SimpleNamespace
        main=SimpleNamespace(credential_id="main")
        web=SimpleNamespace(credential_id="web")
        with patch.dict("os.environ",LINZE_STRICT_ROLES="1"):
            with self.assertRaises(ValueError):
                Router(main,specialists={"web":main})
            r=Router(main,specialists={"web":web})
            with self.assertRaises(Pause):
                r.choose("你是门店运营。",{"brief":"x"},"balanced")
            self.assertIs(r.choose("你是网站管理员。",{"brief":"x"},"balanced")[0],web)

    def test_safe_auto_resume(self):
        calls=[]
        def model(system,data):
            calls.append(data)
            if "roles" in data:
                return {"tasks":[dict(role="web",brief="网站")]}
            if len(calls)==2:
                raise InterruptedError()
            if "draft" in data:
                return dict(ok=True,reason="ok")
            return dict(answer="草稿")
        self.rt.model=model
        self.rt.submit("private","任务 网站")
        self.rt.tick()
        with patch.dict("os.environ",LINZE_RESUME_TEAM="1"):
            restored=Runtime(self.db,model)
            self.assertTrue(restored.tick())
            self.assertFalse(restored.tick())
            self.assertEqual(restored.state("private")["jobs"][0]["status"],"completed")
        self.assertEqual(sum("roles" in x for x in calls),1)
