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
