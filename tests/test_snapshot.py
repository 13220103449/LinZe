import json
import tempfile
import unittest
from pathlib import Path
from linze.life import Life
from linze.memory import Ledger
from linze.runtime import Runtime
from linze.mobile import Devices
from linze.snapshot import create, verify, restore


class Snapshot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src,self.snap,self.dest = [self.root/name for name in ("src","backup","restore")]
        self.src.mkdir()
        self.rt = Runtime(Ledger(self.src/"local.sqlite"))
        self.rt.db.write("private","地址","北门")

    def test_roundtrip(self):
        life = Life(self.src/"local.sqlite.life.sqlite")
        life.call("private","grant","测试")
        life.call("private","import","测试",text=json.dumps(dict(
            id="x",version=1,at="2026-02-01T00:00:00+00:00",kind="笔记",data={"text":"内容"})))
        self.rt.web_submit("private","未确认")
        device = Devices(self.rt.db)
        old = device.call("/pair","",dict(code=device.invite("private"),label="test"))["token"]
        create(self.src,self.snap)
        self.assertEqual(len(verify(self.snap)),2)
        self.rt.db.write("private","地址","南门")
        restore(self.snap,self.dest)
        copy = Runtime(Ledger(self.dest/"local.sqlite"))
        self.assertEqual(copy.db.recall("private")[0]["value"],"北门")
        self.assertEqual(copy.state("private")["jobs"][0]["status"],"interrupted")
        self.assertTrue(copy.state("private")["halted"])
        with self.assertRaises(PermissionError):
            Devices(copy.db).call("/history",old,{})
        self.assertEqual(len(Life(self.dest/"local.sqlite.life.sqlite").call("private","search","测试")),1)
        with self.assertRaises(FileExistsError):
            restore(self.snap,self.src)
        self.assertEqual(self.rt.db.recall("private")[0]["value"],"南门")

    def test_damage(self):
        create(self.src,self.snap)
        with self.assertRaises(FileExistsError):
            create(self.src,self.snap)
        with (self.snap/"local.sqlite").open("ab") as out:
            out.write(b"corrupt")
        with self.assertRaises(ValueError):
            restore(self.snap,self.dest)
        self.assertFalse(self.dest.exists())
