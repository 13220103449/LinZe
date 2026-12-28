import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from linze.mobile import Devices,mobile_server
from linze.runtime import Runtime
from linze.memory import Ledger


class Nodes(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)
        self.rt=Runtime(Ledger(self.path/"test.db"))
        self.d=Devices(self.rt.db)
        self.phone=self.d.call("/pair","",dict(code=self.d.invite("private"),label="Android"))["token"]

    def pair(self,name):
        code=self.rt.fleet.manage("private",name=name)["code"]
        request=dict(op="pair",code=code,caps=["状态"])
        token=self.d.call("/node","",request)["token"]
        with self.assertRaises(PermissionError):
            self.d.call("/node","",request)
        return token

    def test_isolation(self):
        a,b=self.pair("A"),self.pair("B")
        with self.assertRaises(PermissionError):
            self.d.call("/history",a,{})
        request=dict(text="设备 A 状态",event="1")
        job=self.d.call("/send",self.phone,request)
        self.assertEqual(job,self.d.call("/send",self.phone,request))
        self.assertFalse(self.rt.tick())
        self.assertFalse(self.rt.fleet.call(b,dict(op="poll")))
        self.assertEqual(self.rt.fleet.call(a,dict(op="poll"))["job"],job["job"])
        self.assertFalse(self.rt.fleet.call(a,dict(op="poll")))
        ack=dict(op="ack",**job,ok=True,message="ok")
        with self.assertRaises(PermissionError):
            self.rt.fleet.call(b,ack)
        self.rt.fleet.call(a,ack)
        self.rt.fleet.call(a,ack)
        self.assertEqual(self.d.call("/history",self.phone,{})["messages"][0]["answer"],"ok")

    def test_timeout_and_revoke(self):
        token=self.pair("A")
        self.rt.web_submit("private","设备 A 打开计算器")
        self.assertEqual(self.rt.state("private")["jobs"][0]["status"],"rejected")
        self.rt.web_submit("private","设备 A 状态")
        self.rt.fleet.call(token,dict(op="poll"))
        with patch("linze.nodes.time.time",return_value=time.time()+130):
            self.assertFalse(self.rt.fleet.call(token,dict(op="poll")))
            self.assertEqual(self.rt.state("private")["jobs"][0]["status"],"uncertain")
        self.rt.web_submit("private","设备 A 状态")
        self.rt.fleet.manage("private",revoke=self.rt.fleet.manage("private")[0]["id"])
        with self.assertRaises(PermissionError):
            self.rt.fleet.call(token,dict(op="poll"))
        self.assertEqual(self.rt.state("private")["jobs"][0]["status"],"cancelled")

    def test_emergency(self):
        token=self.pair("A")
        self.rt.web_submit("private","设备 A 状态")
        self.rt.emergency("private",True,None)
        self.assertFalse(self.rt.fleet.call(token,dict(op="poll")))

    def test_cli(self):
        server=mobile_server(self.d,0)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        addr="http://127.0.0.1:"+str(server.server_port)
        code=self.rt.fleet.manage("private",name="Cloud")["code"]
        cmd=[sys.executable,"-X","utf8","-c","import getpass,sys;getpass.getpass=lambda p:sys.stdin.readline().strip();from linze.nodes import main;main()",addr]
        worker=subprocess.Popen(cmd+["--drafts",str(self.path)],stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding="utf8")
        try:
            worker.stdin.write(code+"\n")
            worker.stdin.flush()
            for _ in range(60):
                if self.rt.fleet.manage("private"):
                    break
                time.sleep(.1)
            job=self.d.call("/send",self.phone,dict(text="设备 Cloud 保存草稿 hello",event="note"))["job"]
            for _ in range(100):
                if self.rt.state("private")["jobs"][0]["status"]=="completed":
                    break
                time.sleep(.1)
            self.assertEqual((self.path/(job+".txt")).read_text(),"hello")
        finally:
            worker.terminate()
            worker.communicate(timeout=8)

    def test_amend(self):
        job=self.rt.submit("private","任务 网站")
        for _ in range(2):
            self.rt.web_submit("private","追加 "+job[:8]+" 阅读")
        with self.rt.db.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM amendments").fetchone()[0],1)
        self.rt.tick()
        with self.rt.db.db() as c:
            result=json.loads(c.execute("SELECT result FROM jobs WHERE id=?",(job,)).fetchone()[0])
        self.assertIn("reading",[x["role"] for x in result["tasks"]])

    def test_live_revision(self):
        calls=[]
        def model(system,data):
            calls.append(data)
            if "roles" in data:
                for note in ["手机版","手机版","平板"]:
                    self.rt.web_submit("private","追加 "+job[:8]+" "+note)
                return dict(tasks=[dict(role="web",brief="网站")])
            if "draft" in data:
                return dict(ok=True,reason="均覆盖")
            return dict(answer="新版" if "requirements" in data else "初稿")
        self.rt.model=model
        job=self.rt.web_submit("private","任务 网站")
        self.rt.tick()
        self.rt.tick()
        with self.rt.db.db() as c:
            result=json.loads(c.execute("SELECT result FROM jobs WHERE id=?",(job,)).fetchone()[0])
        self.assertEqual(result["answer"],"新版")
        self.assertEqual(result["requirements"],["手机版","平板"])
        self.assertEqual(len(calls),5)

    def test_memo(self):
        self.rt.model=lambda *_: self.fail("memo should not use a model")
        for _ in range(2):
            self.d.call("/send",self.phone,dict(event="memo",text="语音聊天 书稿素材，第一章写通勤"))
        self.rt.tick()
        self.assertFalse(self.rt.tick())
        self.assertEqual([r["original"] for r in self.rt.db.materials("private")],["第一章写通勤"])

    def test_demand_wake(self):
        from linze.nodes import wake
        code=self.rt.fleet.manage("private",name="Cloud")["code"]
        self.rt.fleet.call("",dict(op="pair",code=code,caps=["状态","保存草稿"]))
        with self.rt.db.db() as c:
            c.execute("UPDATE nodes SET seen=0")
        with patch.dict("os.environ",LINZE_WAKE_NODE="Cloud",LINZE_WAKE_URL="https://example.invalid",LINZE_WAKE_KEY="x"*26),patch("linze.nodes.build_opener") as fake:
            send=fake.return_value.open
            send.return_value.__enter__.return_value.status=202
            self.rt.web_submit("private","设备 Cloud 状态")
            wake(self.rt.db)
            send.assert_not_called()
            self.rt.web_submit("private","设备 Cloud 保存草稿 私密内容")
            wake(self.rt.db)
            wake(self.rt.db)
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0].data,b"{}")

    def test_waiting_for_wake_does_not_block_normal_tasks(self):
        wake_started = threading.Event()
        release_wake = threading.Event()
        model_called = threading.Event()

        def wake(_):
            wake_started.set()
            release_wake.wait(5)

        def model(*_):
            model_called.set()
            return {"answer": "合成答复"}

        self.rt.model = model
        service = threading.Thread(target=self.rt.loop, daemon=True)
        with patch("linze.nodes.wake", side_effect=wake) as wake_mock:
            service.start()
            try:
                self.assertTrue(wake_started.wait(2))
                self.rt.web_submit("private", "合成普通任务")
                self.assertTrue(model_called.wait(2), "普通任务被唤醒请求阻塞")
            finally:
                self.rt.stop.set()
                release_wake.set()
                service.join(3)
                worker = getattr(self.rt, "wake_worker", None)
                if worker:
                    worker.join(3)
            self.assertFalse(service.is_alive())
            self.assertIsNotNone(worker)
            self.assertFalse(worker.is_alive())
            wake_mock.assert_called_once_with(self.rt.db)
