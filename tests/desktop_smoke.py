"""Run only inside an ephemeral Xvfb display in CI."""

import os
import subprocess

from linze.workbench import Workbench

if os.environ.get("LINZE_XVFB_TEST") != "1":
    raise RuntimeError("Requires isolated virtual screen")
w = Workbench(desktop=True)
msg = subprocess.Popen(["xmessage", "-geometry", "500x220+50+50", "LinZe test"])
try:
    assert w.act("view", target="desktop")["image"]
    w.act("click", target="desktop", x=0.15, y=0.16)
    w.act("stop")
    try:
        w.act("view", target="desktop")
    except ValueError:
        pass
    else:
        raise AssertionError("Emergency stop ignored")
finally:
    msg.terminate()
    msg.wait()
    w.worker.shutdown()
