"""Local-only settings and responsive layout checks using an isolated browser."""
import os
import tempfile
import threading
from pathlib import Path
from playwright.sync_api import sync_playwright
from linze.memory import Ledger
from linze.runtime import Runtime
from linze.server import make_server

with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
    rt = Runtime(Ledger(Path(tmp)/"test.db"))
    srv, url = make_server(rt,None)
    threading.Thread(target=srv.serve_forever,daemon=True).start()
    browser = pw.chromium.launch(executable_path=os.getenv("LINZE_CHROMIUM") or None)
    try:
        for width in (1280,768,390):
            page = browser.new_page(viewport=dict(width=width,height=900))
            page.set_default_timeout(5000)
            page.goto(url)
            page.on("dialog",lambda d:d.accept())
            page.locator("#mode").filter(has_text="本地预演").wait_for()
            def nav(n):
                if width <= 800:
                    page.click("#menu")
                page.click("#spaces summary")
                page.locator("nav button").nth(n).click()
            for theme in ("light","dark"):
                page.evaluate("dark=>document.documentElement.classList.toggle('dark',dark)",theme=="dark")
                for n, name in [(4,"discover"),(5,"plugins"),(9,"models")]:
                    nav(n)
                    if n==5:
                        page.wait_for_selector("#installed article")
                    if n==9:
                        page.locator("#createVendor").evaluate("el=>el.open=true")
                    page.wait_for_timeout(170)
                    assert page.evaluate("""[...document.querySelectorAll('section:not([hidden]),body')]
                        .every(el=>el.scrollWidth<=el.clientWidth+1)"""),(width,theme,name)
                    if os.getenv("LINZE_SHOTS"):
                        page.screenshot(path=f"build/{name}-{width}-{theme}.png")
            if width==390:
                for key, value in dict(vendor="示例",url="https://example.invalid/v1",key="fixture",name="alpha").items():
                    page.fill("#vendorForm [name="+key+"]",value)
                page.select_option("#vendorForm select","anthropic")
                page.click("#vendorForm button")
                page.locator("#vendorList").filter(has_text="alpha").wait_for()
                page.fill("#vendorList input","beta")
                page.get_by_text("添加模型",exact=True).click()
                page.locator("#vendorList").filter(has_text="beta").wait_for()
                page.get_by_text("设为主模型",exact=True).last.click()
                page.get_by_text("当前主模型",exact=True).wait_for()
                assert rt.model.primary.model_name=="beta"
                page.click("#defaults")
                page.locator("#mode").filter(has_text="本地预演").wait_for()
                assert not rt.model
                page.select_option("#scope","web")
                page.wait_for_selector("#ownerOnly")
                assert not page.is_visible("#vendorForm")
            page.close()
    finally:
        browser.close()
        srv.shutdown()
        srv.server_close()
print("Layout and settings OK")
