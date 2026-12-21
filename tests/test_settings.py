import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from linze import updates
from linze.budget import pack, Pause, Meter
from linze.memory import Ledger
from linze.mobile import Devices
from linze.runtime import Runtime
from linze.provider import endpoint


class SettingsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"test.db"
        self.rt = Runtime(Ledger(self.path))

    def test_catalog(self):
        d = self.rt.devices = Devices(self.rt.db)
        d.settings = self.rt.settings
        key = d.call("/pair","",dict(code=d.invite("private"),label="test"))["token"]
        device = d.manage("private")[0]["id"]
        with self.assertRaises(ValueError):
            d.call("/models",key,{})
        d.manage("private",grant=device,allow=True)
        create = dict(op="create",vendor="Test",kind="anthropic",url="https://example.invalid",
                      key="fixture-never-return",name="alpha")
        with self.assertRaises(PermissionError):
            self.rt.settings.call("web",**create)
        with self.assertRaises(ValueError):
            d.call("/models",key,dict(create,url="http://example.invalid"))
        result = d.call("/models",key,create)
        self.assertNotIn(create["key"],json.dumps(result))
        self.assertFalse(self.rt.model)
        self.rt.settings.call("private",op="add",vendor="Test",name="beta")
        d.call("/models",key,dict(op="use",vendor="Test",name="beta"))
        self.assertTrue(d.live)
        self.assertNotIn(create["key"].encode(),self.path.read_bytes())
        restored = Runtime(Ledger(self.path))
        self.assertEqual(restored.model.primary.model_name,"beta")
        self.assertEqual(restored.settings.call("private")["vendors"][0]["models"],["alpha","beta"])
        d.manage("private",revoke=device)
        with self.assertRaises(PermissionError):
            d.call("/models",key,{})
        restored.settings.call("private",op="reset")
        self.assertFalse(restored.model)
        self.assertFalse(restored.settings.call("private",op="remove",vendor="Test")["vendors"])

    def test_role_models(self):
        s = self.rt.settings.call
        s("private",op="create",vendor="A",name="main",url="https://example.invalid",key="fixture",kind="openai")
        s("private",op="create",vendor="B",name="small",url="https://example.invalid",key="fixture",kind="anthropic")
        with self.assertRaises(ValueError):
            s("private",op="route",vendor="B",name="small",role="fast")
        s("private",op="use",vendor="A",name="main")
        for role in ("fast","expert","vision"):
            s("private",op="route",vendor="B",name="small",role=role)
        restored = Runtime(Ledger(self.path))
        self.assertEqual(restored.model.select("",{"question":"你好"},"balanced")[0].model_name,"small")
        self.assertEqual(restored.model.select("",{"question":"代码"},"deep")[0].model_name,"small")
        self.assertEqual(restored.model.vision.model_name,"small")
        self.assertEqual(restored.model.primary.model_name,"main")
        with self.assertRaises(ValueError):
            s("private",op="remove",vendor="B")
        with self.assertRaises(ValueError):
            s("private",op="route",vendor="A",name="main",role="local")
        s("private",op="unroute",role="fast")
        self.assertIsNone(self.rt.model.fast)
        s("private",op="reset")
        s("private",op="remove",vendor="B")
        self.assertFalse(s("private")["routes"])

    def test_missing_key_keeps_offline_core(self):
        self.rt.settings.call("private",op="create",kind="openai",vendor="one",
                              name="demo",url="https://example.invalid",key="fixture")
        self.rt.settings.path.rename(self.path.with_suffix(".saved"))
        restored = Runtime(Ledger(self.path))
        self.assertFalse(restored.model)
        with self.assertRaises(RuntimeError):
            restored.settings.call("private",op="reset")
        restored.submit("private","任务 建网站")
        self.assertTrue(restored.tick())
        self.assertEqual(restored.state("private")["jobs"][0]["status"],"planned")

    def test_protocols(self):
        for kind in ("openai","anthropic"):
            with patch("linze.provider.build_opener") as client:
                content = json.dumps(dict(answer="测试成功"))
                reply = (dict(content=[dict(type="text",text=content)],stop_reason="end_turn",
                              usage=dict(input_tokens=4,output_tokens=6,cache_read_input_tokens=3))
                         if kind=="anthropic" else
                         dict(choices=[dict(message=dict(content=content))],usage=dict(total_tokens=13)))
                client.return_value.open.return_value = io.BytesIO(json.dumps(reply).encode())
                model = endpoint("https://example.invalid","test","demo",kind)
                row = {}
                self.assertEqual(model("sys",dict(question="ok"),512,row)["answer"],"测试成功")
                req = client.return_value.open.call_args.args[0]
                body = json.loads(req.data)
                self.assertEqual(body["max_tokens"],512)
                self.assertEqual(row["total"],13)
                if kind=="anthropic":
                    self.assertEqual(req.get_header("X-api-key"),"test")
                    self.assertEqual(body["system"],"sys")
                    self.assertEqual(len(body["messages"]),1)
                    self.assertFalse(req.has_header("Authorization"))
                else:
                    self.assertEqual(req.get_header("Authorization"),"Bearer test")

    def test_pages(self):
        d = Devices(self.rt.db)
        key = d.call("/pair","",dict(code=d.invite("private"),label="test"))["token"]
        with self.rt.db.db() as c:
            c.executemany("INSERT INTO jobs VALUES(?,'private','q','queued',NULL,'2020-01-01','2020-01-01')",
                          [(str(i),) for i in range(63)])
        first = self.rt.state("private")
        rest = self.rt.older("private",first["older"])
        self.assertEqual([j["id"] for j in first["jobs"]+rest["jobs"]],list(map(str,range(62,-1,-1))))
        self.assertIsNone(rest["older"])
        with self.assertRaises(ValueError):
            self.rt.older("web",first["older"])
        messages = []
        cursor = None
        for _ in range(3):
            page = d.call("/history",key,dict(before=cursor))
            messages = page["messages"]+messages
            cursor = page["older"]
            self.rt.submit("private","new")
        self.assertIsNone(cursor)
        self.assertEqual([m["id"] for m in messages],list(map(str,range(63))))

    def test_evidence(self):
        a = dict(id=1,name="岗位",value="测试")
        b = dict(a,id=2)
        for mode in ("eco","balanced","deep"):
            self.assertEqual(pack("岗位",[a,a,b],[],[],mode)["facts"],[a,b])

    def test_crash_during_paid_step(self):
        def model(system, data):
            if "roles" in data:
                return {"tasks":[dict(role="web",brief="网站")]}
            raise SystemExit()
        self.rt.model = model
        self.rt.submit("private","任务 网站")
        with self.assertRaises(SystemExit):
            self.rt.tick()
        with patch.dict("os.environ", LINZE_RESUME_TEAM="1"):
            restarted = Runtime(Ledger(self.path),model)
            self.assertFalse(restarted.tick())
            self.assertEqual(restarted.state("private")["jobs"][0]["status"],"interrupted")

    def test_bad_checkpoint(self):
        job = self.rt.submit("private","任务 测试")
        with self.rt.db.db() as c:
            c.execute("UPDATE jobs SET status='working'")
        self.rt.journal.step(job,Meter(lambda *args:dict(answer="ok"),"eco"),"sys",{})
        with self.rt.db.db() as c:
            c.execute("UPDATE checkpoints SET response='bad'")
        with self.assertRaises(Pause):
            self.rt.journal.step(job,Meter(None,"eco"),"sys",{})

    def test_update(self):
        target = self.path.with_suffix(".pyz")
        target.write_bytes(b"old")
        data = io.BytesIO()
        with zipfile.ZipFile(data,"w") as z:
            z.writestr("__main__.py","")
            z.writestr("linze/__init__.py",'__version__="0.24.0a1"')
        raw = data.getvalue()
        sums = (hashlib.sha256(raw).hexdigest()+"  linze.pyz\n").encode()
        info = dict(available=True,latest="v0.24.0a1",sha="a"*40)
        self.assertGreater(updates.version("0.23.0a1"),updates.version("0.23.0.dev2"))
        with patch("linze.updates.get",side_effect=[sums,raw+b"x",sums,raw]):
            with self.assertRaises(ValueError):
                updates.install(target,info)
            self.assertEqual(target.read_bytes(),b"old")
            updates.install(target,info)
        self.assertEqual(target.read_bytes(),raw)
        self.assertEqual(target.with_suffix(".pyz.bak").read_bytes(),b"old")
        target.write_bytes(b"middle")
        with patch("linze.updates.get",side_effect=[sums,raw]):
            updates.install(target,info)
        self.assertEqual(target.read_bytes(),raw)
        self.assertEqual(target.with_suffix(".pyz.bak").read_bytes(),b"old")
        self.assertEqual([p.read_bytes() for p in target.parent.glob("*.pyz.bak.*")],[b"middle"])
