import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from linze.connect import Hub, wx_event
from linze.memory import Ledger
from linze.runtime import Runtime


class Connected(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.rt = Runtime(Ledger(Path(tmp.name)/"db"))
        self.h = Hub(self.rt, {"qq":"q","weixin":"w","feishu":"f"})

    def test_memory_across_channels(self):
        h = self.h
        job = h.receive("qq","q","1","记住 称呼=小鹿",True)
        self.assertTrue(self.rt.tick())
        out = []
        h.deliver(job,out.append)
        h.deliver(h.receive("qq","q","1","记住 称呼=错",True),out.append)
        self.assertEqual(len(out),1)
        j = h.receive("feishu","f","1","回忆 称呼",True)
        self.rt.tick()
        self.assertIn("小鹿",h.answer(j))
        self.assertFalse(self.rt.tick())

    def test_reject(self):
        for sender, direct in [("q",False),("other",True),("",True)]:
            self.assertIsNone(self.h.receive("qq",sender,"k","私密",direct))
        self.assertFalse(self.rt.tick())

    def test_weixin(self):
        m = dict(message_id="2",message_type=1,from_user_id="w",context_token="test",
                 item_list=[dict(type=1,text_item=dict(text="回忆 名字"))])
        wx_event(self.h,dict(m,group_id="g"))
        self.assertFalse(self.rt.tick())
        with patch("linze.connect.ilink") as send:
            self.h.receive("weixin","w","2","回忆 名字",True)
            self.rt.tick()
            wx_event(self.h,m)
            wx_event(self.h,m)
            send.assert_called_once()
            self.assertEqual(send.call_args.kwargs["msg"]["to_user_id"],"w")

    def test_delivery_error(self):
        j = self.h.receive("qq","q","x","你好",True)
        self.rt.tick()
        self.h.deliver(j,lambda t: 1/0)
        self.assertEqual(self.h.overview()["messages"][0]["delivery"],"unconfirmed")
        self.assertIsNone(self.h.answer(j))

    def test_auto(self):
        for enabled, goal in [(False,"我觉得第一句"),(True,"我想做一台机器"),(True,"我觉得密码")]:
            self.rt.projects.view("private",enabled)
            self.rt.submit("private",goal)
            self.rt.tick()
        rows = self.rt.db.materials("private")
        self.assertEqual([x["category"] for x in rows],["创意"])
        self.assertFalse(self.rt.db.materials("operations"))

    def test_plan(self):
        p = self.rt.projects
        p.save("private","书","口述",5)
        p.save("private","书","买纸",2,"等待")
        r = p.view("private",minutes=5)["suggestion"]
        self.assertEqual(r["step"],"口述")
        self.assertIsNone(p.view("private",minutes=0)["suggestion"])
        self.assertFalse(p.view("operations")["plans"])
        with self.assertRaises(ValueError):
            p.save("operations","书","偷改",1,ident=r["id"],expected=r["updated"])

    def test_echo_http(self):
        import json
        import threading
        import urllib.request
        from linze.server import make_server
        with patch.dict("os.environ", LINZE_ECHO_TOKEN="x"*32):
            srv,url=make_server(self.rt,None)
        threading.Thread(target=srv.serve_forever,daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        def post(path, **data):
            req=urllib.request.Request(url.split("#")[0]+path,json.dumps(data).encode(),
                {"Authorization":"Bearer "+"x"*32})
            with urllib.request.urlopen(req, timeout=3) as resp:
                return json.load(resp)
        with self.assertRaises(urllib.error.HTTPError):
            post("v1/export")
        args=dict(device="reader",event="77",note="今天我读到",book="书",location="第四章")
        self.assertFalse(post("echo/v1/submit",**args)["duplicate"])
        self.assertTrue(post("echo/v1/submit",**args)["duplicate"])
        args["note"]="更改"
        self.assertIn("error",post("echo/v1/submit",**args))
        self.rt.tick()
        self.assertTrue(post("echo/v1/result",device="reader",event="77")["answer"])
        self.assertEqual(len(self.rt.db.materials("reading")),1)
        self.assertFalse(self.rt.db.materials("private"))

    def test_crash_after_send(self):
        job=self.h.receive("qq","q","001","消息",True)
        self.rt.tick()
        self.assertTrue(self.h.answer(job))
        after=Hub(self.rt,self.h.owners)
        self.assertIsNone(after.answer(job))
        self.assertEqual(after.overview()["health"]["qq"]["unknown"],1)
