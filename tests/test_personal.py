import io
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

from linze.budget import Meter, Pause
from linze.hub import Router
from linze.limits import Accounts
from linze.memory import Ledger
from linze.mobile import Devices
from linze.provider import read_stream, from_env
from linze.runtime import Runtime


class PersonalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Ledger(Path(tmp.name)/"db")
        self.model = Mock(return_value={"answer":"ok"})
        self.rt = Runtime(self.db, self.model)

    def ask(self,text,scope="private"):
        job=self.rt.submit(scope,text)
        self.rt.tick()
        with self.db.db() as c:
            return json.loads(c.execute("SELECT result FROM jobs WHERE id=?",(job,)).fetchone()[0])

    def test_consent(self):
        for _ in range(2):
            self.ask("我喜欢简短的回答")
        self.assertFalse(self.db.history("private","偏好"))
        self.assertEqual(self.rt.personal.pending()[0]["seen"],2)
        self.ask("确认记忆 1")
        self.ask("确认记忆 1")
        self.assertEqual(len(self.db.history("private","偏好")),1)
        self.ask("我喜欢详细的回答")
        self.assertIn("保留",self.ask("确认记忆 2")["answer"])
        self.ask("忽略记忆 2")
        self.assertFalse(self.rt.personal.pending())
        self.assertEqual(self.db.history("private","偏好")[0]["value"],"简短的回答")

    def test_scope_and_expiry(self):
        self.ask("记住 岗位=店长")
        self.ask("更正 岗位=作者")
        self.ask("记住 术语 UPT=每千单件数")
        self.db.write("private","称呼","过期",expires="2000-01-01T00:00:00+00:00")
        self.ask("晚上好")
        self.assertEqual([x["value"] for x in self.model.call_args.args[1]["owner_background"]],["作者"])
        self.ask("解释 UPT")
        self.assertIn("每千单件数",str(self.model.call_args))
        self.ask("你好","web")
        self.assertNotIn("作者",str(self.model.call_args))
        self.assertIn("店长",self.ask("记忆历史 岗位")["answer"])

    def test_budget(self):
        for name in ("LINZE_DAY_TOKENS","LINZE_MONTH_TOKENS","LINZE_ROLE_TOKENS","LINZE_MONTH_FEN"):
            with patch.dict("os.environ",{name:"1","LINZE_YUAN_PER_MILLION":"100"}):
                guard=Accounts(self.db)
                with self.assertRaises(Pause):
                    Meter(guard.wrap(self.model),"eco")("a",{})
        self.model.assert_not_called()
        with patch.dict("os.environ",LINZE_LOCAL_ONLY="保密"):
            self.assertEqual(self.ask("保密项目")["status"],"paused")
            self.assertEqual(self.ask("短信验证码 123456")["status"],"paused")
        self.model.assert_not_called()

    def test_repeat_and_restart(self):
        m=Meter(self.rt.accounts.wrap(self.model),"eco")
        m("a",{})
        m("a",{})
        with self.assertRaises(Pause):
            m("a",{})
        self.assertIn("林泽",Accounts(self.db).report())
        self.assertEqual(self.model.call_count,2)

    def test_reservation(self):
        with patch.dict("os.environ",LINZE_DAY_TOKENS="2000"):
            ledger=Accounts(self.db)
            self.model.side_effect=TimeoutError
            with self.assertRaises(TimeoutError):
                Meter(ledger.wrap(self.model),"eco")("a",{})
            self.assertIn("未结算 1",ledger.report())
            with self.assertRaises(Pause):
                Meter(ledger.wrap(self.model,"机会分析"),"eco")("b",{})

    def test_agenda_weekly(self):
        file=self.db.path.parent/"test.json"
        file.write_text(json.dumps({str(date.today()):["会议"]}))
        with patch.dict("os.environ",LINZE_AGENDA=str(file),LINZE_WEEKLY="1"):
            self.assertEqual(self.ask("今日日程")["answer"],"会议")
            self.rt.personal.weekly()
            self.rt.personal.weekly()
            self.assertIn("待确认",self.ask("本周简报")["answer"])
            with self.db.db() as c:
                self.assertEqual(c.execute("SELECT count(*) FROM digests").fetchone()[0],1)
        self.model.assert_not_called()

    def test_controls(self):
        d=Devices(self.db)
        token=d.call("/pair","",dict(code=d.invite("private"),label="demo"))["token"]
        other=self.rt.submit("web","test")
        job=self.rt.submit("private","test")
        with self.assertRaises(ValueError):
            d.call("/control",token,dict(job=other,action="cancel"))
        for op in ("hold","release","stop"):
            d.call("/control",token,dict(job=job,action=op))
        self.assertEqual(self.rt.state("private")["jobs"][0]["status"],"cancelled")
        self.assertEqual(self.rt.state("web")["jobs"][0]["status"],"queued")

    def test_stream(self):
        frames=[{"choices":[{"delta":{"content":v}}]} for v in ['{"answer":"你好','世界"}']]
        payload="".join("data: "+json.dumps(v)+"\n\n" for v in frames)
        shown=[]
        result=read_stream(io.BytesIO((payload+"data: [DONE]\n").encode()),shown.append)
        self.assertEqual(shown,["你好"])
        self.assertIn("世界",result["choices"][0]["message"]["content"])
        with self.assertRaises(ValueError):
            read_stream(io.BytesIO(payload.encode()),shown.append)

    def test_local(self):
        router=Router(1,fast=2,local=3)
        self.assertEqual(router.choose("",{"question":"hello"},"eco")[0],3)
        with patch.dict("os.environ",LINZE_LOCAL_URL="http://example.org",LINZE_LOCAL_MODEL="x"):
            with self.assertRaises(ValueError):
                from_env("LINZE_LOCAL_")

    def test_emergency(self):
        self.rt.submit("web","hello")
        self.rt.emergency("private",True,None)
        self.assertEqual(self.rt.state("web")["jobs"][0]["status"],"cancelled")
        self.rt.submit("private","hello")
        self.assertFalse(Runtime(self.db).tick())
        with self.assertRaises(Pause):
            Meter(self.rt.accounts.wrap(self.model),"eco")("a",{})
        self.rt.emergency("private",False,None)
        self.assertTrue(self.rt.tick())

    def test_frame(self):
        d=Devices(self.db)
        token=d.call("/pair","",dict(code=d.invite("private"),label="demo"))["token"]
        d.share("private","/9j/example")
        with self.assertRaises(PermissionError):
            d.call("/frame","bad",{})
        self.assertTrue(d.call("/frame",token,{})["image"])
        self.assertFalse(d.call("/frame",token,{})["image"])
        with patch("linze.mobile.time.monotonic",return_value=0):
            d.share("private","/9j/expired")
        with patch("linze.mobile.time.monotonic",return_value=61):
            self.assertFalse(d.call("/frame",token,{})["image"])

    def test_ics(self):
        try:
            import recurring_ical_events
        except ImportError:
            self.skipTest("optional calendar")
        from datetime import datetime
        from linze.signals import CN
        f=self.db.path.parent/"demo.ics"
        f.write_text("BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:xyz\nDTSTART:20261219T020000Z\nDTEND:20261219T030000Z\nSUMMARY:meeting\nEND:VEVENT\nEND:VCALENDAR\n",encoding="utf8")
        with patch.dict("os.environ",LINZE_AGENDA=str(f)), patch("linze.signals.clock",return_value=datetime(2026,12,19,9,tzinfo=CN)):
            self.assertEqual(self.ask("今日日程")["answer"],"10:00 meeting")
