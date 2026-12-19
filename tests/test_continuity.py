import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from linze.mobile import Devices
from linze.runtime import Runtime
from linze.memory import Ledger
from linze import segments
from linze.workbench import Workbench


class Continuity(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.rt=Runtime(Ledger(Path(tmp.name)/"test.db"))
        self.d=Devices(self.rt.db,Workbench(fixture=True),True)
        self.rt.devices=self.d

    def phone(self):
        return self.d.call("/pair","",dict(code=self.d.invite("private"),label="phone"))["token"]

    def test_grant(self):
        a=self.phone()
        ident=self.d.manage("private")[0]["id"]
        b=self.phone()
        s=self.d.session
        s.desk.act=Mock(return_value=dict(image="test"))
        s.authorize("private",device=ident)
        view=dict(action="view")
        with self.assertRaises(ValueError):
            self.d.call("/workspace",b,view)
        nonce=self.d.call("/workspace",a,view)["nonce"]
        action=dict(action="text",text="hello",nonce=nonce)
        s.call(a,action)
        with self.assertRaises(ValueError):
            s.call(a,action)
        with patch("linze.session.time.monotonic",return_value=s.grant[2]+1):
            with self.assertRaises(PermissionError):
                s.call(a,view)
        self.assertEqual(s.desk.act.call_count,2)
        self.assertIn("seq",self.d.call("/events",a,{}))
        self.d.manage("private",ident)
        with self.assertRaises(PermissionError):
            s.call(a,view)
        with self.assertRaises(PermissionError):
            self.d.call("/events",a,{})

    def test_transfer(self):
        f=self.rt.fleet
        def pair(name):
            code=f.manage("private",name=name)["code"]
            return f.call("",dict(op="pair",code=code,caps=[segments.ACTION]))["token"]
        a=pair("A")
        self.rt.web_submit("private","设备 自动 整理笔记 需要"+"甲"*400+"。可能"+"乙"*400+"。"+"丙"*400)
        def poll(token,index):
            item=f.call(token,dict(op="poll"))
            self.assertEqual(item["part"],index)
            return dict(op="ack",job=item["job"],lease=item["lease"],ok=True,message=segments.organize(item["body"]))
        first=poll(a,0)
        f.call(a,first)
        f.call(a,first)
        old=poll(a,1)
        with self.rt.db.db() as c:
            c.execute("UPDATE dispatch SET until=0")
            c.execute("UPDATE nodes SET seen=0")
        b=pair("B")
        second=poll(b,1)
        self.assertNotEqual(second["lease"],old["lease"])
        self.assertTrue(f.call(a,old)["stale"])
        f.call(b,second)
        f.call(b,poll(b,2))
        with self.rt.db.db() as c:
            self.assertEqual(c.execute("SELECT status FROM jobs").fetchone()[0],"completed")
            self.assertEqual(c.execute("SELECT count(output) FROM segments").fetchone()[0],3)

    def test_study(self):
        import os
        p=self.rt.personal
        self.rt.db.log("private","material",dict(project="书",original="写第一章"))
        self.rt.db.log("private","material",dict(project="书",original="私有内容"))
        with patch.dict(os.environ,LINZE_STUDY="1",LINZE_LOCAL_ONLY="私有内容"):
            job=p.study()
            self.assertIsNotNone(job)
            self.assertIsNone(p.study())
            with self.rt.db.db() as c:
                goal=c.execute("SELECT goal FROM jobs WHERE id=?",(job,)).fetchone()[0]
                self.assertIn("第一章",goal)
                self.assertNotIn("私有内容",goal)

    def test_reader(self):
        from echo_reader import library,entries
        with tempfile.TemporaryDirectory() as path:
            q=library(Path(path))
            q.add("note",book="A",location="2.3",note="读到这里")
            q.add("progress",book="A",location="2.3",at="2026-12-01T00:00:00Z",seconds=32)
            again=library(Path(path))
            self.assertEqual(again.progress("A"),dict(location="2.3",seconds=32))
            self.assertEqual(entries(again,"A"),"读到这里")

    def test_emergency(self):
        key=self.phone()
        session=self.d.session
        session.authorize("private",device=self.d.manage("private")[0]["id"])
        self.rt.emergency("private",True,session.desk)
        self.assertIsNone(session.grant)
        with self.assertRaises(PermissionError):
            session.call(key,dict(action="view"))
