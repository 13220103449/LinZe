"""Exercise the shipped overview with two isolated conversations."""
import os
import tempfile
import threading
from pathlib import Path
from playwright.sync_api import sync_playwright

from linze.memory import Ledger
from linze.runtime import Runtime
from linze.server import make_server


with tempfile.TemporaryDirectory() as root, sync_playwright() as pw:
    rt = Runtime(Ledger(Path(root)/"local.sqlite"))
    chat = rt.conversation("private","周末计划")["id"]
    rt.db.write("private","展览","周六下午三点，在北门集合")
    rt.web_submit("private","回忆 展览",chat=chat)
    rt.tick()
    rt.web_submit("private","任务 整理展览宣传资料")
    srv,url = make_server(rt,None)
    threading.Thread(target=srv.serve_forever,daemon=True).start()
    browser = pw.chromium.launch(executable_path=os.getenv("LINZE_CHROMIUM") or None)
    try:
        for width in (320,390,1440):
            page = browser.new_page(viewport=dict(width=width,height=844))
            page.set_default_timeout(6000)
            errors = []
            page.on("pageerror",lambda e:errors.append(str(e)))
            page.add_init_script("""window.micRequests=0
                if(navigator.mediaDevices) navigator.mediaDevices.getUserMedia=()=>{
                  window.micRequests++;throw Error("unexpected permission request")
                }
                if(navigator.permissions)navigator.permissions.query=async()=>({state:'denied'})""")
            page.goto(url)
            page.locator("#mode").filter(has_text="本地预演").wait_for()
            if width<800:
                page.click("#menu")
            page.click("#briefOpen")
            page.locator("#briefBody .stats").wait_for()
            page.locator("#briefBody summary").filter(has_text="查看自检").click()
            page.get_by_text("麦克风已被阻止",exact=False).wait_for()
            assert page.evaluate("window.micRequests")==0
            assert page.locator("#briefBody").get_by_text("模型与更新",exact=False).count()==1
            for dark in (False,True):
                page.evaluate("d=>document.documentElement.classList.toggle('dark',d)",dark)
                assert page.locator("#overview").evaluate("n=>n.scrollWidth<=n.clientWidth")
                if os.getenv("LINZE_SHOTS"):
                    page.screenshot(path=f"build/web/brief-{width}-{dark}.png")
            page.fill("#needle","北门")
            page.press("#needle","Enter")
            page.locator("#briefBody h3").filter(has_text="当前记忆").wait_for()
            page.locator("#briefBody article summary").first.click()
            page.locator("#briefBody details p").filter(has_text="已回复").wait_for()
            # A navigation refresh can finish after a chat switch.
            page.evaluate("""()=>{
                const request=window.fetch
                window.fetch=async(...args)=>{
                    const result=await request(...args)
                    if(args[0]==='/v1/state'&&!JSON.parse(args[1].body).chat)
                        await new Promise(resolve=>setTimeout(resolve,400))
                    return result
                }
                window.oldRefreshDone=refresh().then(()=>true,()=>false)
            }""")
            page.get_by_role("button",name="打开会话").first.click()
            assert page.evaluate("window.oldRefreshDone")
            page.locator(".reply").filter(has_text="北门").wait_for()
            assert page.input_value("#chatSelect")==chat
            assert not errors,errors
            page.close()
    finally:
        browser.close()
        srv.shutdown()
        srv.server_close()
print("Brief, keyword search, timeline and chat handoff passed")
