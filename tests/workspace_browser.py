"""Exercise every workspace with a clean synthetic account and no external model."""
from pathlib import Path
import os
import tempfile
import threading

from playwright.sync_api import sync_playwright
from linze.memory import Ledger
from linze.mobile import Devices
from linze.runtime import Runtime
from linze.server import make_server
from linze.workbench import Workbench

names = ["chat","memory","skills","workspace","discovery","plugins","library","devices","ideas","models"]
shots = os.getenv("LINZE_SHOTS")
with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
    rt = Runtime(Ledger(Path(tmp)/"test.db"))
    rt.devices = Devices(rt.db)
    rt.devices.settings = rt.settings
    desk = Workbench(fixture=True)
    srv, url = make_server(rt,desk)
    threading.Thread(target=srv.serve_forever,daemon=True).start()
    browser = pw.chromium.launch(executable_path=os.getenv("LINZE_CHROMIUM") or None)
    try:
        for width in (1440,1280,768,390,320):
            page = browser.new_page(viewport={"width":width,"height":850})
            page.set_default_timeout(6000)
            errors = []
            page.on("pageerror",lambda exc:errors.append(exc))
            page.goto(url)
            page.locator("#mode").filter(has_text="本地预演").wait_for()

            def nav(index):
                if width<=800:
                    page.click("#menu")
                page.click("#spaces summary")
                page.locator("nav button").nth(index).click()
                page.locator("section").nth(index).wait_for()

            def inspect(name):
                page.wait_for_timeout(95)
                bad = page.evaluate("""[...document.querySelectorAll('body,section:not([hidden]),dialog[open],.card,.row,.tools,.fields,.deck,header')]
                    .filter(el=>el.clientWidth>0 && el.scrollWidth>el.clientWidth+2).map(el=>[el.id||el.className,el.scrollWidth,el.clientWidth])""")
                assert not bad,(name,width,bad)
                if shots:
                    Path("build/web").mkdir(exist_ok=True,parents=True)
                    page.screenshot(path=f"build/web/{width}-{theme}-{name}.png")

            for theme in ("light","dark"):
                page.evaluate("dark=>document.documentElement.classList.toggle('dark',dark)",theme=="dark")
                for i,name in enumerate(names):
                    nav(i)
                    inspect(name)
                    if i==1:
                        page.click("#lifeDesk > summary")
                        inspect("life")
                        page.click("#lifeDesk > summary")
                        assert page.locator("#pin").bounding_box()["width"]==17
                        assert page.locator(".check:has(#pin)").bounding_box()["height"]<35
                    if i==4:
                        assert page.locator("#active").bounding_box()["width"]==40
                    if i==0:
                        for button,dialog in [("more","commands"),("settings","desk")]:
                            page.click("#"+button)
                            inspect(dialog)
                            page.keyboard.press("Escape")
            assert not errors,errors
            if width==390:
                nav(0)
                page.click("#more")
                page.fill("#quickSearch","记忆")
                assert page.locator("#quick button:visible").count()==1
                page.keyboard.press("Escape")
                page.set_viewport_size({"width":390,"height":380})
                page.fill("#goal","一行文字\n"*6)
                assert page.locator("#send").bounding_box()["y"]<340
                page.set_viewport_size({"width":390,"height":850})
                nav(1)
                page.fill("#name","饮品")
                page.fill("#value","热茶")
                page.click("#save")
                page.locator("#mem article").filter(has_text="热茶").wait_for()
                page.click("#mem button:first-of-type")
                page.wait_for_selector("#history article")
                inspect("versions")
                nav(8)
                page.fill("#topic8","测试项目")
                page.fill("#next8","写下开头")
                page.click("#save8")
                page.locator("#items8 article").filter(has_text="写下开头").wait_for()
                page.click("#items8 button")
                assert page.input_value("#topic8")=="测试项目"
                inspect("edit")
                if width>=981:
                    nav(0)
                    page.click("#panelToggle")
                    page.click("#panelWork")
                    page.click("#panelBody #view")
                    page.wait_for_selector("#panelBody #screen[src]")
                    assert page.is_visible("#talk")
                    inspect("split workbench")
                    page.click("#closePanel")
                    assert not page.is_visible("#screen")
                nav(3)
                page.click("#view")
                page.wait_for_selector("#screen[src]")
                page.fill("#text","fixture")
                page.select_option("#scope","web")
                assert not page.input_value("#text")
                assert not page.locator("#screen").get_attribute("src")
                nav(7)
                assert not page.is_visible("#invite")
                nav(9)
                assert not page.is_visible("#ownerTools")
            page.close()
        # Historical server errors must remain readable without changing stored results.
        import json
        ident = rt.web_submit("private","合成测试")
        with rt.db.db() as db:
            db.execute("UPDATE jobs SET status='failed',result=? WHERE id=?",
                       (json.dumps(dict(status="failed",answer="处理失败，未自动重试。HTTPError")),ident))
        for width in (390,1440):
            page = browser.new_page(viewport=dict(width=width,height=844))
            page.goto(url)
            page.locator("#msg"+ident+" .reply").filter(has_text="服务请求失败").wait_for(timeout=5000)
            assert "HTTPError" not in page.locator("#feed").inner_text()
            assert page.locator(".day").count() == 1
            for theme in ("light","dark"):
                page.evaluate("dark=>document.documentElement.classList.toggle('dark',dark)",theme=="dark")
                inspect("failure")
            page.close()
    finally:
        browser.close()
        srv.shutdown()
        srv.server_close()
        desk.act("stop")
        desk.worker.shutdown()
print("All 10 workspaces and both dialogs OK")
