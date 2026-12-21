"""Build a stable LF zipapp from the explicit source allowlist."""
from pathlib import Path
from zipfile import ZipFile, ZipInfo


def put(archive, name, content):
    info = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    archive.writestr(info, content if name.endswith(".webp") else content.replace(b"\r\n", b"\n"))


with ZipFile("linze.pyz", "w") as archive:
    put(archive, "__main__.py", b"from linze.__main__ import main\nmain()\n")
    for name in (
        "__init__",
        "__main__",
        "core",
        "bots",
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
        "mcp_server",
        "life",
        "overview",
        "snapshot",
        "bills",
        "index",
        "runtime",
        "server",
        "workbench",
    ):
        path = Path("linze") / (name + ".py")
        put(archive, path.as_posix(), path.read_bytes())
    put(archive, "linze/client.html", Path("linze/client.html").read_bytes())
    put(archive, "linze/overview.html", Path("linze/overview.html").read_bytes())
    put(archive, "linze/ui.html", Path("linze/ui.html").read_bytes())
    for name in ("design.html", "avatar.webp"):
        put(archive, "linze/" + name, (Path("linze") / name).read_bytes())
