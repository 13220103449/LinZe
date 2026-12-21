import argparse
import base64
import json
import os
import secrets
import threading
import time
import webbrowser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path

from .updates import update
from .memory import Ledger
from .life import Life
from .overview import overview, timeline
from .plugins import inspect_package
from .provider import from_env
from .runtime import SCOPES, Runtime
from .workbench import Workbench


def make_server(rt, desk, port=0):
    token = secrets.token_urlsafe(32)
    life = Life(rt.db.path.with_name(rt.db.path.name+".life.sqlite"))

    echo_token = os.getenv("LINZE_ECHO_TOKEN", "")
    if len(echo_token) >= 32:
        from .echo import Reading
        reader = Reading(rt.db)

    def manage_update(scope, op="check", **data):
        @contextmanager
        def require_idle():
            with rt.db.db() as c:
                c.execute("BEGIN IMMEDIATE")
                if c.execute("SELECT 1 FROM jobs WHERE status IN ('queued','working','dispatched','waiting_node')").fetchone():
                    raise ValueError()
                yield
        return update(scope,op,guard=require_idle,**data)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, value, html=False):
            raw = (
                value.encode()
                if html
                else json.dumps(value, ensure_ascii=False).encode()
            )
            self.send_response(200)
            self.send_header(
                "Content-Type",
                ("text/html" if html else "application/json") + "; charset=utf-8",
            )
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
            )
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path != "/" or self.headers.get("Host") != address:
                return self.send_error(404)
            self.respond(
                files("linze").joinpath("ui.html").read_text(encoding="utf8").replace(
                    "</html>", "".join(files("linze").joinpath(name).read_text(encoding="utf8")
                                      for name in ("overview.html","client.html","design.html"))+"</html>").replace(
                    "__LINZE_PORTRAIT__", base64.b64encode(files("linze").joinpath("avatar.webp").read_bytes()).decode("ascii")), True
            )

        def forbidden(self):
            # On Windows, closing with unread POST bytes can reset the socket
            # before the client receives the rejection. Never parse these bytes.
            self.send_error(403)
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if 0 < size <= 65536 and not self.headers.get("Expect"):
                    deadline = time.monotonic() + 0.5
                    while size:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        self.connection.settimeout(remaining)
                        chunk = self.rfile.read1(size)
                        if not chunk:
                            break
                        size -= len(chunk)
            except (OSError, ValueError):
                pass

        def do_POST(self):
            echo = self.path in ("/echo/v1/submit","/echo/v1/result","/echo/v1/sync","/echo/v1/changes")
            if echo and (len(echo_token) < 32 or self.headers.get("Origin")):
                return self.forbidden()
            secret = echo_token if echo else token
            if (
                self.headers.get("Host") != address
                or self.headers.get("Origin", origin) != origin
                or not secrets.compare_digest(
                    self.headers.get("Authorization", "").encode(),
                    ("Bearer " + secret).encode(),
                )
            ):
                return self.forbidden()
            try:
                size = int(self.headers["Content-Length"])
                if (
                    not 0
                    < size
                    < (
                        17000000 if self.path=="/v1/files" else
                        5000000 if self.path=="/v1/life" else 2850000
                        if self.path in ("/v1/plugin-preview", "/v1/plugin-install","/v1/share-frame")
                        else 100000
                    )
                ):
                    raise ValueError()
                data = json.loads(self.rfile.read(size))
                if echo:
                    return self.respond(reader.call(self.path.split("/")[-1], **data))
                scope = data.pop("scope", "private")
                if scope not in SCOPES:
                    raise ValueError()
                if self.path == "/v1/work":
                    rt.db.log(
                        scope,
                        "progress",
                        {
                            "stage": "work",
                            "role": data.get("target"),
                            "action": data["action"],
                        },
                    )
                    answer = desk.act(**data)
                    if data["action"]=="stop" and hasattr(rt,"devices"):
                        rt.devices.session.authorize("private")
                else:
                    actions = {
                        "life": life.call,
                        "timeline": lambda scope,ident: timeline(rt,scope,ident),
                        "overview": lambda scope,query="": overview(rt,life,scope,query),
                        "state": rt.state,
                        "conversation": rt.conversation,
                        "pin-chat": rt.pin_chat,
                        "save-bot": rt.manage_bot,
                        "locate": rt.locate,
                        "files": rt.files,
                        "older": rt.older,
                        "models": rt.settings.call,
                        "model-access": lambda scope,enable: rt.devices.model_access(scope,enable),
                        "update": manage_update,
                        "session": lambda scope,**kw: rt.devices.session.authorize(scope,**kw),
                        "share-frame": lambda scope,image: rt.devices.share(scope,image),
                        "emergency": lambda scope,enabled: rt.emergency(scope,enabled,desk),
                        "plugin-preview": lambda scope, data: inspect_package(data),
                        "plugin-install": rt.plugins.install,
                        "plugin-change": rt.plugins.change,
                        "plugins": rt.plugins.list,
                        "focus": rt.radar.configure,
                        "opportunities": rt.radar.view,
                        "signal": rt.radar.analyze,
                        "feedback": rt.radar.mark,
                        "rescan": lambda scope: rt.radar.wake.set(),
                        "submit": rt.web_submit,
                        "nodes": rt.fleet.manage if hasattr(rt,"devices") else None,
                        "resume": rt.resume,
                        "remember": rt.db.write,
                        "search": rt.db.recall,
                        "history": rt.db.history,
                        "projects": rt.projects.view,
                        "project-save": rt.projects.save,
                        "invite": rt.devices.invite if hasattr(rt,"devices") else None,
                        "devices": rt.devices.manage if hasattr(rt,"devices") else None,
                        "channels": lambda scope: rt.hub.overview() if scope == "private" and getattr(rt,"hub",None) else {},
                        "collect": rt.db.collect,
                        "materials": rt.db.materials,
                        "restore": rt.db.restore,
                        "skill": rt.decide,
                        "register": rt.router.register,
                        "preview": lambda scope, goal: rt.router.route(scope, goal)[0],
                        "cancel": lambda scope, ident: rt.cancel(ident,scope=scope),
                        "export": rt.transcript,
                    }
                    answer = actions[self.path.removeprefix("/v1/")](scope, **data)
            except Exception as e:
                return self.respond({"error": type(e).__name__})
            self.respond(answer)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    address = "127.0.0.1:" + str(server.server_port)
    origin = "http://" + address
    return server, origin + "/#" + token


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--live", action="store_true")
    p.add_argument("--sources", type=Path)
    p.add_argument("--vector", action="store_true")
    p.add_argument("--data", type=Path, default=Path(".linze"))
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--host-allow", action="append", default=[])
    p.add_argument("--test-desktop", action="store_true")
    p.add_argument("--no-open", action="store_true")
    p.add_argument("--mobile-port",type=int)
    p.add_argument("--archive-sync",action="store_true")
    p.add_argument("--connect", choices=["weixin","qq","feishu"], action="append",default=[])
    args = p.parse_args()
    if os.name == "posix":
        os.umask(0o077)
    idx = None
    if args.vector:
        from .index import MemIndex

        idx = MemIndex(args.data / "mem0")
    ledger = Ledger(args.data / "local.sqlite", idx)
    if idx:
        idx.sync(ledger, SCOPES)
    sources = (
        json.loads(args.sources.read_text(encoding="utf8")) if args.sources else []
    )
    if (
        not isinstance(sources, list)
        or any(
            x["scope"] not in SCOPES or not x["name"] or x["name"] == "手动录入"
            for x in sources
        )
        or len({(x["scope"], x["name"]) for x in sources}) != len(sources)
    ):
        raise ValueError("Invalid source configuration")
    model = None
    if args.live:
        from .hub import Router
        from .core import ROLES
        specialists = {}
        for role in ROLES:
            prefix = "LINZE_" + role.upper() + "_"
            if os.getenv(prefix+"URL"):
                specialists[role] = from_env(prefix)
        model = Router(from_env(),
                       from_env("LINZE_FAST_") if os.getenv("LINZE_FAST_URL") else None,
                       from_env("LINZE_EXPERT_") if os.getenv("LINZE_EXPERT_URL") else None, specialists,
                       vision=from_env("LINZE_VISION_") if os.getenv("LINZE_VISION_URL") else None,
                       local=from_env("LINZE_LOCAL_") if os.getenv("LINZE_LOCAL_URL") else None)
    rt = Runtime(ledger, model, sources)
    threading.Thread(target=rt.radar.loop, args=(rt.stop,), daemon=True).start()
    desk = Workbench(args.host_allow, args.test_desktop)
    server, url = make_server(rt, desk, args.port)
    worker = threading.Thread(target=rt.loop, daemon=True)
    if args.connect:
        from .connect import start
        rt.hub = start(rt,args.connect)
    if args.mobile_port:
        from .mobile import Devices,mobile_server
        rt.devices = Devices(ledger,desk,rt.model is not None)
        rt.devices.settings = rt.settings
        mobile = mobile_server(rt.devices,args.mobile_port)
        threading.Thread(target=mobile.serve_forever,daemon=True).start()
    worker.start()
    from .alerts import loop as alert_loop
    threading.Thread(target=alert_loop,args=(rt,),daemon=True).start()
    if args.archive_sync:
        from .drive import periodic
        threading.Thread(target=periodic,args=(rt.stop,ledger),daemon=True).start()
    print(url, flush=True)
    if not args.no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        rt.stop.set()
        desk.act("stop")
        server.server_close()
        worker.join(timeout=1)
        voice_worker=getattr(rt,"voice_worker",None)
        if voice_worker:
            voice_worker.join(timeout=1)
        if idx and not worker.is_alive() and not (voice_worker and voice_worker.is_alive()):
            idx.close()


if __name__ == "__main__":
    main()
