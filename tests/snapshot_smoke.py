"""Run the actual archive with disposable data and an isolated environment."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from urllib.request import Request, build_opener, ProxyHandler

exe = [sys.executable,"-I","-u",str(Path("linze.pyz").resolve())]
env = {k:v for k,v in os.environ.items() if not k.upper().startswith("LINZE_")}


def run(*args):
    subprocess.run(exe+list(args),check=True,timeout=20,env=env)


def check(folder,restored):
    proc = subprocess.Popen(exe+["serve","--no-open","--data",folder],env=env,stdout=subprocess.PIPE)
    try:
        url = proc.stdout.readline().decode().strip()
        base,secret = url.split("#")
        op = build_opener(ProxyHandler({}))
        with op.open(base,timeout=5) as res:
            assert 'id="overview"' in res.read().decode()
        def call(path,**data):
            req = Request(base+"v1/"+path,json.dumps(data).encode(),{"Authorization":"Bearer "+secret})
            with op.open(req,timeout=5) as res:
                return json.load(res)
        if not restored:
            call("submit",goal="回忆 试验样本")
            assert call("life",op="grant",source="资料")["enabled"]
        view = call("overview",query="试验样本")
        assert len(view["items"])==1 and view["health"]["halted"]==restored
        assert call("life",op="sources")[0]["name"]=="资料"
    finally:
        proc.terminate()
        proc.wait(timeout=10)


with tempfile.TemporaryDirectory() as tmp:
    source,snap,dest = [str(Path(tmp)/n) for n in ("src","backup","dest")]
    check(source,False)
    run("snapshot","create",source,snap)
    run("snapshot","verify",snap)
    run("snapshot","restore",snap,dest)
    check(dest,True)
print("Archive startup, isolated backup and restored overview OK")
