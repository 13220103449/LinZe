"""Real browser, local task dispatch and controlled model replies."""
import os
import tempfile
import threading
from pathlib import Path
from playwright.sync_api import sync_playwright
from linze.runtime import Runtime
from linze.memory import Ledger
from linze.server import make_server

with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
    db = Ledger(Path(tmp)/"team.db")
    rt = Runtime(db)
    rt.web_submit("private","任务 阅读书籍")
    rt.tick()
    other = rt.conversation("private","第二个会话")["id"]
    rt.web_submit("private","任务 网页设计保密示例",chat=other)
    rt.tick()
    started, release = threading.Event(), threading.Event()

    def model(system, data):
        if "roles" in data:
            return {"tasks":[{"role":"web","brief":"核对首页布局"}]}
        if "draft" in data:
            return {"ok":True,"reason":"布局符合要求"}
        if "brief" in data:
            started.set()
            assert release.wait(30)
            return {"answer":"<b>合成稿</b>"}
        return {"answer":"首页建议已整理"}

    live = Runtime(db,model)
    live.web_submit("private","任务 检查网页")
    worker=threading.Thread(target=live.tick,daemon=True)
    worker.start()
    srv,url=make_server(live,None)
    threading.Thread(target=srv.serve_forever,daemon=True).start()
    browser=pw.chromium.launch(executable_path=os.getenv("LINZE_CHROMIUM") or None)
    try:
        assert started.wait(5)
        for width in (1440,1024,390,320):
            p=browser.new_page(viewport={"width":width,"height":850})
            p.set_default_timeout(4500)
            errors=[]
            p.on("pageerror",lambda e:errors.append(str(e)))
            p.goto(url)
            p.wait_for_selector("#mode:not(:empty)")
            assert p.evaluate("""async()=>{const photo=document.querySelector('#portrait')
                if(!photo)return false
                await photo.decode()
                return photo.naturalWidth===256}""")
            if width>800:
                p.click("#panelToggle")
                p.wait_for_selector("#workPanel")
                assert p.is_visible("#talk") and p.is_visible("#rail") and p.is_visible("#mode")
                assert p.evaluate("""()=>['header','#talk','#workPanel','.tools','#chatBar'].every(sel=>{
                    const n=document.querySelector(sel);return n.scrollWidth<=n.clientWidth+1
                })""")
                p.locator("#workPanel").filter(has_text="核对首页布局").wait_for()
                if width==1024:
                    p.locator("#workPanel summary").first.click()
                    assert "布局符合要求" in p.inner_text("#workPanel")
                p.click("#closePanel")
            else:
                p.click("#dockMe")
                p.wait_for_selector("#personalHub[open]")
                assert "私人空间" in p.inner_text("#hubMode")
                p.click("#hubMemory")
                p.locator("section").nth(1).wait_for()
                p.click("#dockChat")
                p.click("#dockToday")
                p.wait_for_selector("#overview[open]")
                p.click("#briefClose")
                p.click("#dockTools")
                p.wait_for_selector("#spaces[open] nav")
                p.locator("nav button").first.click()
            p.fill("#goal","保留我的输入")
            def drawer():
                if width<=800:
                    p.click("#menu")
            drawer()
            assert p.locator("#bots button").count()==5
            assert p.locator("#bots button").first.get_attribute("data-bot")=="linze"
            assert "仅预演" in p.inner_text('[data-bot="reading"]')
            if width==1440:
                assert "处理中" in p.inner_text('[data-bot="web"]')
            p.click('[data-bot="web"]')
            if width==1440:
                p.locator("#botView").get_by_text("核对首页布局",exact=True).wait_for()
                release.set()
                worker.join(6)
            p.locator("#botView").filter(has_text="布局符合要求").wait_for()
            assert "保密示例" not in p.inner_text("#botView")
            assert "<b>合成稿</b>" in p.inner_text("#botView")
            assert not p.locator("#botView b").count()
            assert p.evaluate("document.body.scrollWidth<=innerWidth")
            def shot(name):
                if os.getenv("LINZE_SHOTS"):
                    p.screenshot(path=str(Path(os.environ["LINZE_SHOTS"])/f"team-{width}-{name}.png"))
            shot("activity")
            p.locator("#botView article button").first.click()
            p.wait_for_selector("#feed .highlight")
            assert p.input_value("#goal")=="保留我的输入"
            if width>800:
                p.click("#theme")
            else:
                drawer()
            p.mouse.move(width-1,5)
            p.wait_for_timeout(240)
            assert p.evaluate("""() => ['body','#rail','#composer','.reply'].every(sel=>{
                const [r,g,b]=getComputedStyle(document.querySelector(sel)).backgroundColor.match(/\\d+/g)
                return r===g&&g===b
            })""")
            shot("chat")
            if width>800:
                p.click("#theme")
            p.click('[data-bot="general"]')
            p.wait_for_selector("#botView .blank")
            p.select_option("#scope","web")
            p.wait_for_selector("#talk")
            assert not p.inner_text("#bots").count("核对首页布局")
            assert not errors,errors
            p.close()
    finally:
        release.set()
        browser.close()
        srv.shutdown()
        srv.server_close()
print("Team activity OK")
