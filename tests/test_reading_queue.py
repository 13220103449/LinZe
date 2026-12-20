from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from linze.bridge import Outbox
from linze.echo import Reading
from linze.memory import Ledger
from linze.runtime import Runtime


class ReadingQueue(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)/"book.sqlite"
        self.q = Outbox(self.path,"paper")
        self.rt = Runtime(Ledger(Path(temp.name)/"local.sqlite"))
        self.call = Reading(self.rt.db).call

    def test_overlap_rewind(self):
        self.q.add("progress",book="A",location="9",at="2026-12-01T12:01:00Z",seconds=60)
        self.q.sync(self.call)
        other = Outbox(self.path,"pad")
        other.add("progress",book="A",location="8",at="2026-12-01T20:01:20+08:00",seconds=60)
        other.add("progress",book="A",location="1",at="2026-12-01T12:02:00Z",seconds=0)
        other.sync(self.call)
        self.q.sync(self.call)
        for q in (self.q,other):
            self.assertEqual(q.progress("A"),dict(location="1",seconds=80))

    def test_pending_page_does_not_starve_new_work(self):
        for i in range(100):
            self.q.add("question",book="A",location=str(i),note="合成问题")
        item=self.q.add("progress",book="A",location="7",at="2026-12-01T00:00:00Z",seconds=15)
        with closing(sqlite3.connect(":memory:")) as backup, closing(sqlite3.connect(self.path)) as c:
            c.backup(backup)
            self.assertEqual(self.q.sync(self.call)["sent"],100)
            q=Outbox(self.path,"paper")
            self.assertEqual(q.sync(self.call)["sent"],1)
            self.assertEqual(q.result(item)[0],"done")
            backup.backup(c)
            self.assertEqual(c.execute("pragma integrity_check").fetchone()[0],"ok")
            self.assertEqual(q.result(item)[0],"pending")
