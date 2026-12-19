import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from linze.memory import Ledger
from linze.runtime import Runtime
from linze.workbench import Workbench


class MemoryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "test.sqlite"
        self.db = Ledger(self.file)

    def test_restart_restore_source(self):
        first = self.db.write("private", "称呼", "小明", raw="叫我小明")
        then = self.db.history("private", "称呼")[0]["ts"]
        second = self.db.write("private", "称呼", "小张", expected=first)
        db = Ledger(self.file)
        self.assertEqual(db.recall("private", "称呼")[0]["value"], "小张")
        self.assertEqual(db.recall("private", "称呼", at=then)[0]["value"], "小明")
        self.assertEqual(db.history("private", "称呼")[1]["raw"], "叫我小明")
        db.restore("private", "称呼", first, second)
        self.assertEqual(db.recall("private", "称呼")[0]["value"], "小明")

    def test_conflict(self):
        self.db.write("web", "url", "old")
        with self.assertRaises(ValueError):
            self.db.write("web", "url", "new", expected=0)

    def test_expiration(self):
        self.db.write("web", "server", "old")
        self.db.write("web", "server", "new", expires="2001-01-01T00:00:00+00:00")
        self.assertFalse(self.db.recall("web"))

    def test_obsolete_vectors(self):
        a = self.db.write("private", "tea", "abc")
        b = self.db.write("web", "tea", "xyz")
        self.db.write("web", "tea", "", forget=True)
        self.db.index = Mock()
        self.db.index.find.return_value = {a: 1, b: 1}
        self.assertFalse(self.db.recall("web", "abc"))

    def test_degraded(self):
        self.db.index = Mock()
        self.db.index.find.side_effect = TimeoutError
        self.db.write("web", "页面", "中文测试")
        self.assertTrue(self.db.recall("web", "中文"))

    def test_interruption(self):
        rt = Runtime(self.db)
        rt.submit("web", "test")
        with self.db.db() as c:
            c.execute("UPDATE jobs SET status='working'")
        self.assertEqual(
            Runtime(self.db).state("web")["jobs"][0]["status"], "interrupted"
        )

    def test_cancel(self):
        rt = Runtime(self.db)
        rt.cancel(rt.submit("web", "test"))
        self.assertFalse(rt.tick())

    def test_learning(self):
        model = Mock(return_value={"answer": "ok", "lesson": "给出测试用例"})
        rt = Runtime(self.db, model)
        for i in range(4):
            rt.submit("web", "help")
            rt.tick()
            methods = model.call_args.args[1]["approved_methods"]
            self.assertEqual(methods, ["给出测试用例"] if i == 2 else [])
            if i == 1:
                rt.decide("web", 1, True)
            if i == 2:
                rt.decide("web", 1, False)

    def test_local_correction(self):
        rt = Runtime(self.db)
        for goal in ["记住 昵称=明明", "更正 昵称=小张", "回忆 昵称"]:
            rt.submit("private", goal)
            rt.tick()
        answer = rt.state("private")["jobs"][0]["result"]
        self.assertIn("小张", answer)
        self.assertNotIn("明明", answer)

    def test_private_isolation(self):
        self.db.write("private", "test", "SECRET", pinned=True)
        m = Mock(return_value={"answer": "ok"})
        rt = Runtime(self.db, m)
        rt.submit("operations", "test")
        rt.tick()
        self.assertNotIn("SECRET", str(m.call_args_list))

    def test_backup(self):
        self.db.write("web", "foo", "bar")
        target = self.file.with_suffix(".bak")
        self.db.backup(target)
        self.assertEqual(Ledger(target).recall("web")[0]["value"], "bar")

    def test_no_tools_by_default(self):
        desk = Workbench()
        with self.assertRaises(PermissionError):
            desk.act("view")
        with self.assertRaises(PermissionError):
            desk.act("click", target="desktop")
        desk.act("stop")
        with self.assertRaises(ValueError):
            desk.act("view")
        desk.worker.shutdown()

    def test_allowlist(self):
        desk = Workbench(["example.org"])
        self.assertTrue(desk.allowed("https://example.org"))
        for url in [
            "file:///etc",
            "http://example.org",
            "https://example.org.fake",
            "https://example.org@evil.test",
        ]:
            self.assertFalse(desk.allowed(url))

    def test_cross_session(self):
        model = Mock(return_value={"answer": "ok"})
        rt = Runtime(self.db, model)
        rt.submit("private", "hello")
        rt.tick()
        rt = Runtime(Ledger(self.file), model)
        self.assertEqual(rt.recent("private")[0]["question"], "hello")
        self.assertEqual(rt.recent("web"), [])
        rt.db.write("private", "name", "new")
        self.assertEqual(rt.recent("private"), [])
        self.assertEqual(len(rt.transcript("private")["jobs"]), 1)
