import tempfile
import unittest
from datetime import datetime,timedelta
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from linze.runtime import Runtime
from linze.memory import Ledger
from linze.planner import CN,advance,occurrence


class TimerTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db=Ledger(Path(tmp.name)/"data")
        self.rt=Runtime(self.db)
        self.t=datetime(2030,1,1,9,0,tzinfo=CN)

    def ask(self,goal):
        return self.rt.web_submit("private",goal)

    def rows(self,sql):
        with self.db.db() as c:
            return c.execute(sql).fetchall()

    def test_cron(self):
        due=occurrence("*/15 9-11 * * 1-5",self.t.timestamp())
        self.assertEqual(due,self.t.timestamp()+900)
        for expr in ("* * * * 12","*/0 9 * * *","0 9 31 2 *"):
            with self.assertRaises(ValueError):
                occurrence(expr,self.t.timestamp())

    def test_restart(self):
        self.ask("每天 08:00 提醒 早餐")
        self.ask("定时 0 8 * * * 提醒 早餐")
        self.assertEqual(len(self.rows("select * from schedules")),1)
        with self.db.db() as c:
            c.execute("UPDATE schedules SET due=?",(self.t.timestamp()-864000,))
        Runtime(self.db)
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(lambda _:advance(self.db,self.t),range(3)))
        self.assertEqual(len(self.rows("select * from runs")),1)
        self.assertEqual(self.rows("select due from schedules")[0][0],self.t.timestamp()+23*3600)
        self.ask("取消计划 1")
        advance(self.db,self.t+timedelta(days=1))
        self.assertEqual(len(self.rows("select * from runs")),1)

    def test_reminders(self):
        self.db.write("web","证书到期","2030-01-02")
        self.db.write("private","证书到期","2030-01-02")
        advance(self.db,self.t)
        advance(self.db,self.t)
        self.assertEqual(len(self.rows("select * from notices")),1)
        self.db.write("private","证书到期","2030-05-03")
        advance(self.db,self.t+timedelta(days=1))
        self.assertEqual(len(self.rows("select * from notices")),1)

    def test_no_commands(self):
        self.ask("每天 09:00 设备 自动 打开计算器")
        self.ask("每天 09:00 协作 test")
        self.assertFalse(self.rows("select * from schedules"))
        self.ask("每天 09:00 任务 整理笔记")
        with self.db.db() as c:
            c.execute("UPDATE schedules SET due=0")
        self.rt.emergency("private",True,None)
        advance(self.db,self.t)
        self.assertFalse(self.rows("select * from runs"))
        self.rt.emergency("private",False,None)
        advance(self.db,self.t)
        self.assertTrue(self.rt.tick())
        self.ask("执行台账")
        self.assertIn("计划 #",self.rt.state("private")["jobs"][0]["result"])

    def test_auto(self):
        fleet=self.rt.fleet
        for name in ("Mac","PC"):
            code=fleet.manage("private",name=name)["code"]
            fleet.call("",dict(op="pair",code=code,caps=["状态"]))
        for _ in range(2):
            self.ask("设备 自动 状态")
        self.assertEqual(len(self.rows("select distinct node from dispatch")),2)
        self.ask("设备 自动 保存草稿 hello")
        self.assertEqual(len(self.rows("select * from dispatch")),2)

    def test_secret(self):
        from unittest.mock import patch,Mock
        from linze.vault import secret
        with patch.dict("os.environ",LINZE_KEY="@vault"),patch("linze.vault.backend") as b:
            b.return_value.get_password.return_value="fake"
            self.assertEqual(secret("LINZE_KEY"),"fake")
        self.rt.model=Mock()
        self.ask("记住 密码=example123")
        self.rt.tick()
        self.rt.model.assert_not_called()
        self.assertNotIn("example123",str(self.rt.state("private")))
        self.assertFalse(self.db.history("private","密码"))

    def test_extract(self):
        from unittest.mock import patch,Mock
        self.rt.model=Mock(return_value={"answer":"ok","memory":{"name":"职业","value":"编辑"}})
        with patch.dict("os.environ",LINZE_EXTRACT="1"):
            self.ask("你好")
            self.rt.tick()
            self.assertFalse(self.rt.personal.pending())
            self.ask("最近我在做编辑，帮我设计一张名片")
            self.rt.tick()
            self.assertEqual(self.rt.personal.pending()[0]["value"],"编辑")
            self.assertFalse(self.db.history("private","职业"))

    def test_channel(self):
        from linze.connect import Hub
        h=Hub(self.rt,{"qq":"owner"})
        j=h.receive("qq","owner","event","你好",True)
        with self.db.db() as c:
            c.execute("""UPDATE jobs SET status='working',result='{"answer":"partial","partial":true}' WHERE id=?""",(j,))
        self.assertNotIn("partial",h.answer(j,timeout=0))
        h.mark(j,"sent")
        self.assertTrue(h.overview()["health"]["qq"]["sent"])

    def test_busy(self):
        self.ask("定时 * * * * * 任务 测试")
        with self.db.db() as c:
            c.execute("UPDATE schedules SET due=1")
        advance(self.db,self.t)
        advance(self.db,self.t+timedelta(minutes=1))
        self.assertEqual(len(self.rows("select * from jobs where status='queued'")),1)
        self.assertEqual(len(self.rows("select * from runs")),2)

    def test_daily(self):
        self.assertIn("暂无",self.rt.accounts.daily_report())
        with self.db.db() as c:
            c.execute("INSERT INTO charges VALUES(NULL,'2026-12-19','web',123,0,'reserved')")
        self.assertIn("123 Token",self.rt.accounts.daily_report())
