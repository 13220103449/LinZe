"""Build a portable Python zipapp from tracked module names only."""

import zipapp
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

with TemporaryDirectory() as temp:
    folder = Path(temp) / "linze"
    folder.mkdir()
    for name in (
        "__init__",
        "__main__",
        "core",
        "conversations",
        "budget",
        "personal",
        "limits",
        "learning",
        "drive",
        "connect",
        "mobile",
        "mobile_auth",
        "uploads",
        "session",
        "segments",
        "nodes",
        "planner",
        "alerts",
        "vault",
        "hub",
        "echo",
        "bridge",
        "projects",
        "skills",
        "plugins",
        "signals",
        "radar",
        "provider",
        "settings",
        "updates",
        "memory",
        "life",
        "bills",
        "index",
        "runtime",
        "server",
        "workbench",
    ):
        file = name + ".py"
        copyfile(Path("linze") / file, folder / file)
    copyfile(Path("linze") / "ui.html", folder / "ui.html")
    zipapp.create_archive(temp, "linze.pyz", main="linze.__main__:main")
