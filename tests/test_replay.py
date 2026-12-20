"""Mobile 0.19 wire format, simulated model, real SQLite and HTTP."""
import base64
import hashlib
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import Mock, patch

from linze.memory import Ledger
from linze.mobile import Devices, mobile_server
from linze.runtime import Runtime


class Replay(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.db"
        self.model = Mock(return_value={"answer": "测试答复"})
        self.restart()
        self.key = self.pair()
        self.msg = dict(event="one", text="语音聊天 整理讲稿")

    def restart(self):
        self.rt = Runtime(Ledger(self.path), self.model)
        self.devices = Devices(self.rt.db, live=True)

    def pair(self):
        code = self.devices.invite("private")
        return self.devices.call("/pair", "", dict(code=code, label="test"))["token"]

    def send(self, **changes):
        return self.devices.call("/send", self.key, self.msg | changes)

    def test_lost_ack(self):
        self.send()  # Drop the reply after commit.
        barrier = threading.Barrier(2)

        def resend(_):
            barrier.wait(timeout=5)
            return self.send()

        with ThreadPoolExecutor(2) as pool:
            a, b = pool.map(resend, range(2))
        self.assertEqual(a, b)
        self.restart()
        self.assertEqual(self.send(), a)
        self.assertTrue(self.rt.tick())
        self.restart()
        self.assertEqual(self.send(), a)
        self.assertFalse(self.rt.tick())
        self.model.assert_called_once()
        with self.rt.db.db() as c:
            self.assertEqual([r[0] for r in c.execute("SELECT state FROM charges")], ["settled"])
        self.assertNotEqual(self.send(event="two"), a)
        other = self.pair()
        self.assertNotEqual(self.devices.call("/send", other, self.msg), a)
        for device in self.devices.manage("private"):
            self.devices.manage("private", device["id"])
        with self.assertRaises(PermissionError):
            self.send()

    def test_history_upgrade_and_restore(self):
        import sqlite3
        from contextlib import closing
        query = ("SELECT id,goal,status,result FROM jobs WHERE scope='private' "
                 "ORDER BY ts DESC, rowid DESC LIMIT 30")
        with self.rt.db.db() as c:
            c.execute("DROP INDEX IF EXISTS history_jobs")
            c.executemany("INSERT INTO jobs VALUES(?,?,'test','queued',NULL,'1','1')",
                          [(str(i), "private" if i % 2 else "work") for i in range(100)])
            expected = [r[0] for r in c.execute(query)][::-1]
        with closing(sqlite3.connect(":memory:")) as backup:
            with self.rt.db.db() as c:
                c.backup(backup)
            self.restart()
            rows = self.devices.call("/history", self.key, {})["messages"]
            self.assertEqual([r["id"] for r in rows], expected)
            with self.rt.db.db() as c:
                plan = [r[3] for r in c.execute("EXPLAIN QUERY PLAN " + query)]
                self.assertFalse(any("TEMP B-TREE" in step for step in plan), plan)
                backup.backup(c)
                self.assertEqual(c.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual([r[0] for r in c.execute(query)][::-1], expected)

    def test_rollback(self):
        with patch("linze.mobile.route", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.send()
        with self.rt.db.db() as c:
            for table in ("jobs", "phonejobs", "policy"):
                self.assertEqual(c.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)
        self.assertEqual(self.send(), self.send())

    def test_attachment_question_must_match_exactly(self):
        raw = b'[{"name":"a.txt","data":"YWJj"}]'
        self.devices.call("/send", self.key, dict(event="one", part=0,
                                                  chunk=base64.b64encode(raw).decode()))
        meta = dict(parts=1, digest=hashlib.sha256(raw).hexdigest())
        question = "整理\n📎 另一个条件"
        original = self.send(text=question, **meta)
        self.restart()
        self.assertEqual(self.send(text=question, **meta), original)
        with self.assertRaises(ValueError):
            self.send(text="整理", **meta)
        with self.assertRaises(ValueError):
            self.send(text=question, parts=1, digest="0"*64)

    def test_http_conflict(self):
        self.send()
        server = mobile_server(self.devices, 0)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        req = Request(f"http://127.0.0.1:{server.server_port}/send",
                      json.dumps(dict(event="one", text="changed")).encode(),
                      {"Authorization": "Bearer " + self.key})
        with self.assertRaises(HTTPError) as error:
            urlopen(req, timeout=5)
        self.assertEqual(error.exception.code, 409)
