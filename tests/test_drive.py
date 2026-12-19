import base64
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from linze import drive


class DriveTest(unittest.TestCase):
    def test_archive(self):
        with tempfile.TemporaryDirectory() as d, patch.object(drive,"BLOCK",3), patch.object(drive,"request") as api:
            p=Path(d)/"source"
            p.write_bytes(b"abcdefgh")
            a=drive.Archive(Path(d)/"cache")
            key=a.add(p)
            pin=a.add(p,True)
            self.assertEqual(a.sync(),0)
            a.db.execute("UPDATE items SET touched=0")
            data={}
            def fake(action,output=None,**kw):
                if action=="uploadChunk":
                    data[kw["index"]]=base64.b64decode(kw["content"])
                if action=="stat":
                    return {"size":8}
                if action=="download":
                    return drive.stream(io.BytesIO(b"".join(data.values())),output)
            api.side_effect=OSError
            with self.assertRaises(OSError):
                a.sync()
            self.assertTrue((a.root/key).exists())
            api.side_effect=fake
            self.assertEqual(a.sync(),1)
            self.assertTrue((a.root/pin).exists())
            self.assertFalse((a.root/key).exists())
            a.get(key,Path(d)/"copy")
            self.assertEqual((Path(d)/"copy").read_bytes(),p.read_bytes())
            data[0]=b"bad"
            with self.assertRaises(ValueError):
                a.get(key,Path(d)/"bad")
            self.assertFalse((Path(d)/"bad").exists())
            a.db.close()
