import json
from contextlib import closing
import sqlite3
from pathlib import Path
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

from linze.life import Life


class LifeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"fixture.sqlite"
        self.life = Life(self.path)
        self.body = dict(id="entry",version=1,kind="笔记",at="2026-01-02T02:00:00+08:00",data={"text":"初稿"})
        self.first = json.dumps(self.body,ensure_ascii=False)
        self.next = json.dumps(dict(self.body,version=2,data={"text":"二稿"}),ensure_ascii=False)
        self.run_op("grant")

    def run_op(self,op,**kw):
        return self.life.call("private",op,"写作",**kw)

    def test_replay_and_correction(self):
        def send(_):
            return self.run_op("import",text=self.first)
        with ThreadPoolExecutor(3) as pool:
            self.assertEqual(sum(x["added"] for x in pool.map(send,range(3))),1)
        self.assertEqual(self.run_op("import",text=self.next)["added"],1)
        self.assertEqual(send(1)["added"],0)
        self.assertEqual(self.run_op("search",query="初稿"),[])
        self.assertEqual(self.run_op("search",query="二稿",day="2026-01-01")[0]["version"],2)
        self.assertEqual(self.run_op("search",day="2026-01-02"),[])
        self.assertEqual(len(self.run_op("history",key="entry")),2)
        out=self.run_op("export")
        self.assertEqual(out,self.first+"\n"+self.next+"\n")
        new=Life(self.path.with_name("new.sqlite"))
        new.call("private","grant","写作")
        new.call("private","import","写作",text=out)
        self.assertEqual(new.call("private","export","写作"),out)

    def test_corrupt_then_restore(self):
        self.run_op("import",text=self.first)
        self.run_op("archive",key="entry")
        self.run_op("revoke")
        with closing(sqlite3.connect(":memory:")) as backup, closing(sqlite3.connect(self.path)) as c:
            c.backup(backup)
            self.run_op("grant")
            with c:
                c.execute("UPDATE life_entries SET raw='bad'")
            with self.assertRaises(ValueError):
                self.run_op("archived")
            backup.backup(c)
            self.assertEqual(c.execute("PRAGMA integrity_check").fetchone()[0],"ok")
            self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())
        with self.assertRaises(ValueError):
            self.run_op("export")
        self.run_op("grant")
        self.assertEqual(self.run_op("archived")[0]["raw"],self.first)

    def test_fail_closed(self):
        for bad in [self.first.replace("初稿","冲突"), self.next.replace("二稿","密码=12345"),
                    self.next.replace('"version": 2','"version": 4'),"bad",self.next.replace('"id":','"id":"a","id":')]:
            with self.assertRaises(ValueError):
                self.run_op("import",text=self.first+"\n"+bad)
            self.assertEqual(self.run_op("search"),[])
        with self.assertRaises(ValueError):
            self.life.call("web","grant","写作")
        with self.assertRaises(ValueError):
            self.life.call("private","import","另一个",text=self.first)
        self.run_op("import",text=self.first)
        self.run_op("archive",key="entry")
        self.assertFalse(self.run_op("search"))
        self.assertEqual(self.run_op("export"),"")
        self.run_op("restore",key="entry")
        self.assertEqual(len(self.run_op("search")),1)
        self.run_op("revoke")
        for op in ["search","history","import","export","restore"]:
            with self.assertRaises(ValueError):
                Life(self.path).call("private",op,"写作",key="entry",text=self.first)
        self.run_op("grant")
        self.assertEqual(len(self.run_op("search")),1)
