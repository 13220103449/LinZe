"""Single-threaded, explicitly enabled workbench. Model text cannot invoke it."""

import base64
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from urllib.parse import urlsplit


class Workbench:
    def __init__(self, hosts=(), desktop=False, fixture=False):
        self.hosts = set(hosts)
        self.desktop = desktop
        self.fixture = fixture
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.pw = None
        self.page = None
        self.halt = threading.Event()

    def allowed(self, url):
        t = urlsplit(url)
        return (
            t.scheme == "https"
            and t.hostname in self.hosts
            and not t.username
            and not t.password
            and t.port in (None, 443)
        )

    def start(self):
        from playwright.sync_api import sync_playwright

        self.pw = sync_playwright().start()
        try:
            self.browser = self.pw.chromium.launch(
                executable_path=os.getenv("LINZE_CHROMIUM") or None,
                chromium_sandbox=not self.fixture,
                headless=True,
            )
            self.context = self.browser.new_context(
                viewport={"width": 1100, "height": 690},
                accept_downloads=False,
                service_workers="block",
                offline=self.fixture,
            )
            self.context.route(
                "**/*",
                lambda r: (
                    r.continue_()
                    if not self.fixture
                    and self.allowed(r.request.url)
                    and not r.request.redirected_from
                    else r.abort()
                ),
            )
            self.context.route_web_socket("**/*", lambda ws: ws.close())
            self.page = self.context.new_page()
            self.page.set_default_timeout(4500)
            if self.fixture:
                self.page.set_content(
                    '<h1>LinZe / Browser test</h1><input autofocus><button onclick="this.textContent=42">Demo</button>'
                )
        except Exception:
            self.close()
            raise

    def close(self):
        if self.pw:
            self.pw.stop()
        self.page = None
        self.pw = None

    def act(self, action, **args):
        if action == "stop":
            self.halt.set()
            self.worker.submit(self.close)
            return {"stopped": True}
        if action == "resume":
            self.halt.clear()
            return {}
        return self.worker.submit(self._execute, action, args).result(timeout=20)

    def _execute(self, action, args):
        if self.halt.is_set():
            raise ValueError("stopped")
        target = args.get("target", "browser")
        if target not in ("desktop", "browser"):
            raise ValueError()
        desktop = target == "desktop"
        if desktop:
            if not self.desktop:
                raise PermissionError()
            import pyautogui as ctrl

            ctrl.FAILSAFE = True
            w, h = ctrl.size()
        else:
            if not (self.hosts or self.fixture):
                raise PermissionError()
            if not self.page:
                self.start()
            w, h = 1100, 690
        if self.halt.is_set():
            raise ValueError()
        if action == "click":
            x, y = float(args["x"]), float(args["y"])
            if not (0 <= x < 1 and 0 <= y < 1):
                raise ValueError()
            (ctrl.click if desktop else self.page.mouse.click)(int(x * w), int(y * h))
        elif action == "text":
            value = args["text"]
            if not value.isprintable() or len(value) > 500:
                raise ValueError()
            if desktop:
                if not value.isascii():
                    raise ValueError()
                ctrl.write(value)
            else:
                self.page.keyboard.insert_text(value)
        elif action == "key":
            key = args["key"]
            if key not in ("Enter", "Escape", "Tab", "Backspace", "PageDown", "PageUp"):
                raise ValueError()
            if desktop:
                ctrl.press(key.lower())
            else:
                self.page.keyboard.press(key)
        elif action == "open" and not desktop:
            if self.fixture or not self.allowed(args["url"]):
                raise ValueError()
            self.page.goto(args["url"], wait_until="domcontentloaded")
        elif action != "view":
            raise ValueError()
        if desktop:
            buf = BytesIO()
            if os.name == "posix" and os.getenv("DISPLAY"):
                from PIL import ImageGrab

                picture = ImageGrab.grab(xdisplay=os.environ["DISPLAY"])
            else:
                picture = ctrl.screenshot()
            picture.thumbnail((1300, 900))
            picture.convert("RGB").save(buf, "JPEG")
            data = buf.getvalue()
        else:
            data = self.page.screenshot(type="jpeg", quality=75)
        return {"image": base64.b64encode(data).decode()}
