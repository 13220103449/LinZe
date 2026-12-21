"""Only versioned pyz releases in the project's main tree are eligible."""
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
from urllib.request import Request, urlopen
import zipfile

from . import __version__

REPO = "13220103449/LinZe"
LOCK = threading.Lock()


def version(tag):
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:(\.dev|a|b|rc)(\d+))?",tag)
    if not match:
        return ()
    return (*map(int,match.group(1,2,3)), (".dev","a","b","rc",None).index(match[4]),
            int(match[5] or 0))


def get(url, limit=1000000):
    with urlopen(Request(url,headers={"User-Agent":"LinZe-update"}),timeout=15) as response:
        data = response.read(limit+1)
        if len(data)>limit:
            raise ValueError()
        return data


def check():
    api = "https://api.github.com/repos/"+REPO
    sha = json.loads(get(api+"/commits/main"))["sha"]
    if not re.fullmatch("[a-f0-9]{40}",sha):
        raise ValueError()
    rows = json.loads(get(api+"/contents/releases?ref="+sha))
    tag = max((r["name"] for r in rows if r["type"]=="dir" and version(r["name"])),key=version)
    return dict(current=__version__,latest=tag,available=version(tag)>version(__version__),sha=sha)


def install(target, info, guard=None):
    if not info["available"] or target.suffix != ".pyz" or not target.is_file() or target.is_symlink():
        raise ValueError()
    base = f"https://raw.githubusercontent.com/{REPO}/{info['sha']}/releases/{info['latest']}/"
    hashes = get(base+"SHA256SUMS").decode()
    expected, = re.findall(r"^([a-f0-9]{64})\s+\*?linze\.pyz\s*$",hashes,re.M)
    raw = get(base+"linze.pyz", 32*1024*1024)
    if hashlib.sha256(raw).hexdigest()!=expected:
        raise ValueError()
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        new = Path(tmp)/"linze.pyz"
        new.write_bytes(raw)
        with zipfile.ZipFile(new) as z:
            if "__main__.py" not in z.namelist() or z.testzip():
                raise ValueError()
            tag = re.search(rb'__version__\s*=\s*["\x27]([^"\x27]+)',z.read("linze/__init__.py"))
            if not tag or version(tag[1].decode())!=version(info["latest"]):
                raise ValueError()
        with guard() if guard else nullcontext():
            new.chmod(target.stat().st_mode)
            backup = target.with_suffix(".pyz.bak")
            if backup.exists() or backup.is_symlink():
                import uuid
                backup = backup.with_name(backup.name+"."+uuid.uuid4().hex[:12])
            with backup.open("xb") as out:
                out.write(target.read_bytes())
                out.flush()
                os.fsync(out.fileno())
            os.replace(new,target)
    return f"校验完成，已替换程序并保留 {backup.name}。请重启服务生效。"


def update(scope, op="check", sha="", latest="", guard=None):
    if scope!="private":
        raise PermissionError()
    with LOCK:
        info = check()
        if op=="check":
            return info
        if op!="install" or (sha,latest)!=(info["sha"],info["latest"]):
            raise ValueError()
        return dict(message=install(Path(sys.argv[0]),info,guard))
