import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from linze.memory import Ledger
from linze.runtime import Runtime


class Delivery(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Ledger(Path(folder.name)/"test.db")
        self.calls = []
        self.rt = Runtime(self.db, lambda system,data: self.calls.append(data) or {"answer":"ok"})

    def test_concurrent_lost_restart(self):
        def send(_):
            return self.rt.web_submit("private","测试消息",event="lost")
        with ThreadPoolExecutor(4) as workers:
            jobs = list(workers.map(send,range(4)))
        self.assertEqual(len(set(jobs)),1)
        self.assertTrue(self.rt.tick())
        self.assertFalse(self.rt.tick())
        self.assertEqual(len(self.calls),1)
        self.assertEqual(Runtime(self.db).web_submit("private","测试消息",event="lost"),jobs[0])
        for changes in [dict(goal="改写"),dict(mode="deep"),dict(due="2032-04-05T00:00:00+00:00"),
                        dict(chat=self.rt.conversation("private","第二个")["id"])]:
            with self.assertRaises(ValueError):
                self.rt.web_submit("private",**{"goal":"测试消息","event":"lost",**changes})
        self.assertNotEqual(self.rt.web_submit("private","测试消息",event="another"),jobs[0])
        self.assertNotEqual(self.rt.web_submit("web","测试消息",event="lost"),jobs[0])

    def test_rollback_legacy_scope(self):
        with patch("linze.runtime.route",side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.rt.web_submit("private","我的设备",event="retry")
        job = self.rt.web_submit("private","普通",event="retry")
        self.assertNotEqual(self.rt.web_submit("private","普通"),job)
        with self.assertRaises(ValueError):
            self.rt.cancel(job,scope="web")
        self.assertEqual(self.rt.state("private")["jobs"][-1]["status"],"queued")
        self.rt.cancel(job,scope="private")
        self.assertEqual(self.rt.state("private")["jobs"][-1]["status"],"cancelled")
