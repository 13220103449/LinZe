import tempfile
import unittest
import threading
from pathlib import Path
from unittest.mock import patch,Mock

from linze import alerts
from linze.budget import compact
from linze.bridge import Outbox,transport
from linze.echo import Reading
from linze.memory import Ledger
from linze.runtime import Runtime
from linze.server import make_server


class Everywhere(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.db=Ledger(self.root/"data")
        self.rt=Runtime(self.db)

    def test_real_http(self):
        with patch.dict("os.environ",LINZE_ECHO_TOKEN="A"*40):
            srv,url=make_server(self.rt,None)
        threading.Thread(target=srv.serve_forever,daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        call=transport(url.split("#")[0],"A"*40)
        q=Outbox(self.root/"book","boox")
        ev=q.add("note",book="海",location="一",note="第一章")
        def lost(action,**data):
            call(action,**data)
            raise TimeoutError()
        self.assertTrue(q.sync(lost)["offline"])
        q=Outbox(self.root/"book","boox")
        q.add("progress",book="海",location="二",seconds=30,at="2026-12-18T23:00:00+08:00")
        q.add("progress",book="海",location="一",seconds=11,at="2026-12-17T12:00:00+08:00")
        q.add("question",book="海",location="二",note="有哪些人物")
        self.assertEqual(q.sync(call)["sent"],4)
        while self.rt.tick():
            pass
        self.assertEqual(q.sync(call)["sent"],0)
        self.assertTrue(q.result(ev)[1]["answer"])
        self.assertEqual(len(self.db.materials("reading")),1)
        self.assertFalse(self.db.materials("private"))
        q2=Outbox(self.root/"tablet","pad")
        q2.sync(call)
        q2.sync(call)
        changes=q2.changes()
        self.assertEqual(len(changes),4)
        self.assertEqual(sum(v["body"].get("seconds",0) for v in changes),41)
        self.assertEqual(q2.progress("海"),dict(location="二",seconds=41))
        self.assertEqual(q.progress("海"),q2.progress("海"))
        self.assertFalse(self.rt.tick())

    def test_conflict(self):
        reader=Reading(self.db)
        args=dict(device="phone",event="1",kind="progress",fields=dict(book="A",location="2",seconds=10,at="2026-10-11T12:00:00Z"))
        self.assertFalse(reader.call("sync",**args)["duplicate"])
        self.assertTrue(reader.call("sync",**args)["duplicate"])
        args["fields"]["seconds"]=99
        with self.assertRaises(ValueError):
            reader.call("sync",**args)
        with self.assertRaises(ValueError):
            transport("http://example.com","x"*40)

    def test_alerts(self):
        hub=Mock()
        data=dict(channels={"qq":"连接异常"},health={"qq":{"stale":0}})
        hub.overview.return_value=data
        for t in (0,300,301):
            alerts.check(self.db,hub,t)
        data["channels"]["qq"]="轮询中"
        alerts.check(self.db,hub,400)
        with self.db.db() as c:
            self.assertEqual([r[0] for r in c.execute("SELECT state FROM alerts ORDER BY seq")],["down","recovered"])
        with patch("linze.alerts.build_opener") as opener:
            opener.return_value.open.side_effect=TimeoutError()
            for _ in range(3):
                alerts.deliver(self.db,"https://example.invalid/test","x"*32)
            self.assertEqual(opener.return_value.open.call_count,2)
        with self.assertRaises(ValueError):
            alerts.deliver(self.db,"http://example.invalid/test","x"*32)

    def test_failover(self):
        fleet=self.rt.fleet
        def pair(name):
            code=fleet.manage("private",name=name)["code"]
            return fleet.call("",dict(op="pair",code=code,caps=["状态"]))["token"]
        a=pair("A")
        job=self.rt.web_submit("private","设备 自动 状态")
        self.rt.web_submit("private","设备 A 状态")
        with self.db.db() as c:
            c.execute("UPDATE nodes SET seen=seen-45")
        b=pair("B")
        self.assertEqual(fleet.call(b,dict(op="poll"))["job"],job)
        self.assertFalse(fleet.call(b,dict(op="poll")))
        self.assertNotEqual(fleet.call(a,dict(op="poll"))["job"],job)

    def test_compact(self):
        a={"question":"abc"*120,"answer":"123"*120}
        packet=dict(recent_dialogue=[a,a],facts=["important"])
        self.assertGreater(compact(packet),0)
        self.assertEqual(packet["recent_dialogue"],[a])
        self.assertEqual(packet["facts"],["important"])
        packet.update(question="z"*40000,recent_dialogue=[a,a])
        self.assertEqual(compact(packet),0)

    def test_eco(self):
        from linze.hub import Router
        with self.db.db() as c:
            c.execute("INSERT INTO charges VALUES(NULL,date('now','localtime'),'main',8900,0,'settled')")
        self.rt.accounts.daily=11000
        fast=Mock(return_value={"answer":"ok"})
        main=Mock()
        self.rt.model=Router(main,fast=fast)
        with patch.dict("os.environ",LINZE_AUTO_ECO="1"):
            self.rt.submit("private","简单问题")
            self.rt.tick()
        fast.assert_called_once()
        main.assert_not_called()
