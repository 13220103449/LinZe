import tempfile
import threading
import unittest
from pathlib import Path
from linze.runtime import Runtime
from linze.mobile import Devices
from linze.memory import Ledger


class Voice(unittest.TestCase):
    def setUp(self):
        root=tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.seen=[]
        self.rt=Runtime(Ledger(Path(root.name)/'test.db'),self.model)
        self.d=Devices(self.rt.db,live=True)
        self.key=self.pair()

    def model(self,system,data):
        self.seen.append(data)
        return {"answer":"已收到"}

    def pair(self):
        return self.d.call("/pair","",dict(code=self.d.invite("private"),label="phone"))["token"]

    def submit(self,event,text):
        return self.d.call("/send",self.key,dict(event=event,text=text))['job']

    def result(self,job):
        return self.d.call("/history",self.key,dict(voiceJob=job))["messages"][0]

    def test_voice_while_task_blocked(self):
        entered=threading.Event()
        release=threading.Event()
        def block(*args,**kwargs):
            entered.set()
            release.wait(8)
            return {"status":"completed","answer":"任务完成","tasks":[]}
        from unittest.mock import patch
        with patch("linze.runtime.run",side_effect=block):
            task=self.submit("job1","任务 草拟周报")
            self.assertEqual(task,self.submit("job1","任务 草拟周报"))
            worker=threading.Thread(target=self.rt.tick,kwargs=dict(voice_only=False))
            worker.start()
            try:
                self.assertTrue(entered.wait(4))
                chat=self.submit("u1","语音聊天 明天再写")
                self.assertTrue(self.rt.tick(voice_only=True))
                self.assertEqual(self.result(chat)["answer"],"已收到")
                self.assertEqual(self.result(task)["status"],"working")
                self.assertFalse(self.rt.tick(voice_only=True))
            finally:
                release.set()
                worker.join(5)
            self.assertEqual(self.result(task)["status"],"completed")

    def test_context_replay_and_access(self):
        job=self.submit("a","语音聊天 我在写书")
        self.assertFalse(self.rt.tick(voice_only=False))
        self.assertTrue(self.rt.tick(voice_only=True))
        for i in range(32):
            self.submit("other"+str(i),"普通问题")
        self.assertEqual(self.result(job)["answer"],"已收到")
        with self.assertRaises(PermissionError):
            self.d.call("/history",self.pair(),dict(voiceJob=job))
        self.submit("b","语音聊天 书名呢")
        self.rt.tick(voice_only=True)
        self.assertEqual(self.seen[-1]["recent_dialogue"][-1]["question"],"语音聊天 我在写书")

    def test_wire_replay_after_lost_receipt(self):
        from urllib.request import urlopen, Request
        import json
        from linze.mobile import mobile_server
        server=mobile_server(self.d,0)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def post(endpoint,**data):
            req=Request("http://127.0.0.1:%d/"%server.server_port+endpoint,
                        json.dumps(data).encode(),{"Authorization":"Bearer "+self.key,
                        "Content-Type":"application/json"})
            with urlopen(req,timeout=5) as response:
                return json.load(response)
        post("send",event="once",text="语音聊天 开会")
        self.rt.tick(voice_only=True)
        job=post("send",event="once",text="语音聊天 开会")["job"]
        self.assertFalse(self.rt.tick(voice_only=True))
        self.assertEqual(len(self.seen),1)
        self.assertEqual(post("history",voiceJob=job)["messages"][0]["answer"],"已收到")

    def test_voice_halt(self):
        job=self.submit("v","语音聊天 你好")
        self.rt.emergency("private",True,None)
        self.assertFalse(self.rt.tick(voice_only=True))
        self.assertEqual(self.result(job)["status"],"cancelled")
        self.assertEqual(self.seen,[])


class AndroidVoice(unittest.TestCase):
    def run_java(self, name, cases):
        import os
        import subprocess
        import shutil
        compiler=shutil.which('javac')
        if not compiler and not os.environ.get('LINZE_ECJ_JAR'):
            self.skipTest('Java compiler unavailable')
        cmd=[compiler] if compiler else ['java','-jar',os.environ['LINZE_ECJ_JAR'],'-source','1.8','-target','1.8']
        root=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(cmd+['-encoding','UTF-8','-proc:none','-d',tmp,f'android/{name}.java',
                                f'tests/{name}Test.java'],cwd=root,check=True,timeout=45)
            for args in cases:
                subprocess.run(['java','-cp',tmp,f'cn.linze.pilot.{name}Test',tmp,*args],
                               check=True,timeout=20)

    def test_feedback(self):
        self.run_java('Feedback', [[]])

    def test_intent_rules(self):
        self.run_java('Conversation', [[]])

    def test_encrypted_recovery_across_processes(self):
        from uuid import uuid4
        cases = []
        for files in ('', '[{"name":"a.txt","data":"YWJj"}]'):
            event = str(uuid4())
            cases.extend([[event, files, mode] for mode in ('stage', 'recover')])
        self.run_java('Outbox', cases)
