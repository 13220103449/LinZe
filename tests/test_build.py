"""Exercise Git LF and Windows CRLF checkouts without modifying the workspace."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile


class Archive(unittest.TestCase):
    def test_checkout_independent(self):
        root = Path(__file__).resolve().parents[1]
        files = {p.name:p.read_bytes().replace(b"\r\n",b"\n")
                 for p in (root/"linze").iterdir() if p.suffix in (".py",".html")}
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)/"linze"
            folder.mkdir()
            avatar = (root/"linze/avatar.webp").read_bytes()
            self.assertEqual(avatar,(root/"android/res/drawable-nodpi/portrait.webp").read_bytes())
            (folder/"avatar.webp").write_bytes(avatar)
            builds = []
            for ending in (b"\n",b"\r\n"):
                for name,body in files.items():
                    (folder/name).write_bytes(body.replace(b"\n",ending))
                subprocess.run([sys.executable,str(root/"build.py")],cwd=tmp,check=True)
                archive = Path(tmp)/"linze.pyz"
                with zipfile.ZipFile(archive) as bundle:
                    self.assertIsNone(bundle.testzip())
                    self.assertEqual(set(bundle.namelist()),{"__main__.py","linze/avatar.webp"}|{"linze/"+n for n in files})
                    self.assertEqual(bundle.read("linze/avatar.webp"),avatar)
                    for name,body in files.items():
                        self.assertEqual(bundle.read("linze/"+name),body,name)
                builds.append(archive.read_bytes())
            self.assertEqual(builds[0],builds[1])
