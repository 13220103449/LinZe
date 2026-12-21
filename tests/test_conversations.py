import base64
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from linze.memory import Ledger
from linze.runtime import Runtime
from linze.mobile import Devices, EventConflict


class Conversations(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Ledger(Path(tmp.name)/"fixture.db")
        self.calls = []
        def model(system,data):
            self.calls.append(data)
            return {"answer":"合成答复"}
        self.rt = Runtime(self.db,model)
        self.d = Devices(self.db,live=True)
        self.key = self.pair()
        self.chat = self.rt.conversation("private",title="通勤讲稿")["id"]

    def pair(self):
        return self.d.call("/pair","",dict(code=self.d.invite("private"),label="fixture"))["token"]

    def test_pin_across_clients(self):
        other = self.rt.conversation("private","第二个")["id"]
        self.rt.pin_chat("private",self.chat,True)
        self.rt.pin_chat("private",self.chat,True)
        self.rt.conversation("private","会话改名",other)
        listing = self.d.call("/history",self.key,{})["chats"]
        self.assertTrue(listing[0]["pinned"])
        self.assertEqual(listing[0]["id"],self.chat)
        self.assertEqual(Runtime(self.db).state("private")["chats"],listing)
        with self.assertRaises(ValueError):
            self.rt.pin_chat("web",self.chat,False)
        for invalid in ("", "missing"):
            with self.assertRaises(ValueError):
                self.rt.pin_chat("private",invalid,True)
        with self.assertRaises(ValueError):
            self.rt.pin_chat("private",self.chat,1)
        self.d.call("/control",self.key,dict(action="pinChat",chat=self.chat,pinned=False))
        self.assertEqual(self.rt.state("private")["chats"][0]["id"],other)

    def test_jump(self):
        first = self.rt.web_submit("private","旧记录",chat=self.chat)
        second = self.rt.web_submit("private","中间",chat=self.chat)
        for i in range(56):
            self.rt.web_submit("private",str(i),chat=self.chat)
        page = self.rt.locate("private",self.chat,second)
        self.assertEqual([j["id"] for j in page["jobs"]],[second,first])
        with self.assertRaises(ValueError):
            self.rt.locate("private","",second)
        with self.assertRaises(ValueError):
            self.rt.locate("web",self.chat,second)

    def test_switch_and_replay(self):
        self.rt.web_submit("private","默认话题")
        self.rt.tick()
        body = dict(text="第一段",event="once",chat=self.chat)
        first = self.d.call("/send",self.key,body)
        self.assertEqual(self.d.call("/send",self.key,body),first)
        with self.assertRaises(EventConflict):
            self.d.call("/send",self.key,dict(body,chat=""))
        self.rt.tick()
        self.rt.web_submit("private","接着刚才继续",chat=self.chat)
        self.rt.tick()
        self.assertEqual([x["question"] for x in self.calls[-1]["recent_dialogue"]],["第一段"])
        self.assertEqual(len(self.rt.state("private")["jobs"]),1)
        self.assertEqual(len(self.d.call("/history",self.key,{})["messages"]),1)
        self.rt.conversation("private",chat=self.chat,title="修改标题")
        history = self.d.call("/history",self.pair(),dict(chat=self.chat))
        self.assertEqual(history["chats"][0]["title"],"修改标题")
        self.assertEqual(len(history["messages"]),2)
        self.assertEqual(len(Runtime(self.db).state("private",chat=self.chat)["jobs"]),2)
        with self.assertRaises(ValueError):
            self.rt.web_submit("web","wrong",chat=self.chat)
        with self.assertRaises(ValueError):
            self.rt.older("private",first["job"])

    def test_file_handoff(self):
        raw = json.dumps([dict(name="fixture.txt",data="YWJj")]).encode()
        event = "retained"
        self.d.call("/send",self.key,dict(part=0,event=event,chunk=base64.b64encode(raw).decode()))
        job = self.d.call("/send",self.key,dict(text="留存 讲稿",event=event,parts=1,
                          digest=hashlib.sha256(raw).hexdigest(),chat=self.chat))["job"]
        self.rt.tick()
        def files(**kw):
            return self.rt.files("private",chat=self.chat,**kw)
        self.assertFalse(files())
        self.d.call("/send",self.key,dict(text="附件列表",event="list"))
        default=self.d.call("/history",self.key,{})
        self.assertNotIn("fixture.txt",default["messages"][0]["answer"])
        with self.assertRaises(ValueError):
            self.d.call("/control",self.pair(),dict(job=job,action="shareFile"))
        self.d.call("/control",self.key,dict(job=job,action="shareFile"))
        self.assertEqual(files()[0]["id"],job)
        self.assertFalse(self.rt.files("private"))
        ask=dict(op="ask",event="q1",source=job,question="内容是什么")
        self.assertEqual(files(**ask),files(**ask))
        self.rt.tick()
        self.assertEqual(self.calls[-1]["documents"][0]["text"],"abc")
        files(op="ask",source=job,question="第二次")
        self.d.call("/control",self.key,dict(job=job,action="unshareFile"))
        self.rt.tick()
        self.assertEqual(len(self.calls),2)
        self.assertFalse(files())

    def test_web_upload(self):
        body = dict(op="upload",event="a",files=[dict(name="a.txt",data="YWJj")],question="总结")
        job = self.rt.files("private",**body)
        self.assertEqual(job,self.rt.files("private",**body))
        with self.assertRaises(ValueError):
            self.rt.files("private",**dict(body,question="改写"))
        self.rt.tick()
        self.assertEqual(len(self.calls),1)
        self.rt.files("private",op="remove",source=job)
        self.assertFalse(self.rt.files("private"))
        with self.assertRaises(ValueError):
            self.rt.files("web",**body)
