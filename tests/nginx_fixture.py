"""Use an isolated nginx prefix with loopback TLS and the shipped location."""
from contextlib import contextmanager
import os
from pathlib import Path
import socket
import subprocess
import time


@contextmanager
def tls_proxy(executable, root, pem, port):
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        listen = s.getsockname()[1]
    base = Path(root)
    (base/"logs").mkdir()
    (base/"temp").mkdir()
    location = Path("deploy/linze-models.conf").read_text(encoding="utf8")
    (base/"location.conf").write_text(location.replace(":18797;",f":{port};"),encoding="utf8")
    (base/"fixture.conf").write_text(f"""
worker_processes 1;
events {{ worker_connections 64; }}
http {{
    access_log off;
    server {{
        listen 127.0.0.1:{listen} ssl;
        ssl_certificate {pem.name};
        ssl_certificate_key {pem.name};
        ssl_protocols TLSv1.2 TLSv1.3;
        include location.conf;
        # Test-only mobile route, separate from the shipped models-only listener.
        location = /fixture-send {{ proxy_pass http://127.0.0.1:{port}/send; }}
        location / {{ return 404; }}
    }}
}}
""",encoding="utf8")
    cmd = [str(Path(executable).resolve()),"-p",base.as_posix()+"/","-c","fixture.conf"]
    opts = dict(cwd=root,creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0)
    check = subprocess.run(cmd+["-t"],**opts)
    if check.returncode:
        raise RuntimeError((base/"logs/error.log").read_text()[-600:])
    proc = subprocess.Popen(cmd+["-g","daemon off;"],**opts)
    try:
        for _ in range(50):
            if proc.poll() is not None:
                raise RuntimeError("nginx exited")
            try:
                with socket.create_connection(("127.0.0.1",listen),timeout=.2):
                    break
            except OSError:
                time.sleep(.1)
        yield listen
    finally:
        if proc.poll() is None:
            subprocess.run(cmd+["-s","quit"],timeout=8,check=True,**opts)
            proc.wait(timeout=10)
