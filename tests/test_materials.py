import tempfile
import unittest
from linze.memory import Ledger


class Materials(unittest.TestCase):
    def test_archive(self):
        with tempfile.TemporaryDirectory() as path:
            db = Ledger(path + "/local.db")
            with db.db() as c:
                c.execute("INSERT INTO jobs VALUES('1','a','原话','done','回答','2026-12-18',NULL)")
            with self.assertRaises(ValueError):
                db.collect("b", "1", "创意")
            for _ in range(2):
                db.collect("a", "1", "书稿素材", "第一章", "后记")
            self.assertEqual(db.materials("b"), [])
            saved = Ledger(path + "/local.db").materials("a")
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0]["original"], "原话")
            self.assertNotIn("回答", str(saved))
