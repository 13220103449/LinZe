"""Run from repository root using a clean venv with PyInstaller installed."""
import subprocess
import sys
from pathlib import Path

subprocess.run([sys.executable,"-m","PyInstaller","--onefile","--noconfirm",
                "--name","LinZe","--specpath","build","--add-data",
                str(Path("linze/ui.html").resolve())+":linze",
                "--add-data",str(Path("linze/design.html").resolve())+":linze",
                "--add-data",str(Path("linze/avatar.webp").resolve())+":linze",
                "--add-data",str(Path("linze/client.html").resolve())+":linze",
                "--add-data",str(Path("linze/overview.html").resolve())+":linze",
                "--exclude-module","playwright","--exclude-module","PIL",
                "--exclude-module","numpy","portable.py"],check=True)
