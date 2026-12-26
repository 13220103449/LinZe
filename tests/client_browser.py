"""Keyboard navigation, pins, dictation and jump-to-result on the actual local UI."""
from pathlib import Path
import os
import tempfile
import threading
from playwright.sync_api import sync_playwright
from linze.runtime import Runtime
from linze.memory import Ledger
from linze.server import make_server
from linze.mobile import Devices

with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
    rt=Runtime(Ledger(Path(tmp)/"local.sqlite"))
    device=Devices(rt.db)
    key=device.call("/pair","",dict(code=device.invite("private"),label="fixture"))["token"]
    chat=rt.conversation("private","周末展览")["id"]
    rt.conversation("private","一周安排")
    rt.db.write("private","集合","北门见面")
    ident=rt.web_submit("private","回忆 集合",chat=chat)
    rt.tick()
    for i in range(51):
        rt.web_submit("private","展览日程 "+str(i),chat=chat)
    with rt.db.db() as c:
        c.execute("UPDATE jobs SET status='cancelled' WHERE status='queued'")
    srv,url=make_server(rt,None)
    threading.Thread(target=srv.serve_forever,daemon=True).start()
    browser=pw.chromium.launch(executable_path=os.getenv("LINZE_CHROMIUM") or None)
    try:
        for width in (320,390,1440):
            p=browser.new_page(has_touch=width<800,viewport=dict(width=width,height=844))
            p.set_default_timeout(4000)
            errors=[]
            p.on("pageerror",lambda e:errors.append(str(e)))
            p.on("dialog",lambda d:d.accept())
            p.goto(url)
            p.locator("#mode").filter(has_text="本地预演").wait_for()
            assert p.locator("header").evaluate("n=>n.scrollWidth<=n.clientWidth")
            if width>800:
                assert p.locator("#briefOpen").bounding_box()["height"]<50
            p.locator("#talk").evaluate("""node=>{
                const transfer=new DataTransfer()
                transfer.items.add(new File(['demo'],'行程.txt',{type:'text/plain'}))
                node.dispatchEvent(new DragEvent('drop',{bubbles:true,cancelable:true,dataTransfer:transfer}))
            }""")
            p.locator("#staged").filter(has_text="行程.txt").wait_for()
            p.get_by_role("button",name="移除 行程.txt").click()
            assert p.locator("#sourceFiles").evaluate("n=>!n.files.length")
            p.keyboard.press("Escape")
            p.keyboard.press("Control+k")
            p.fill("#jumpQuery","周末")
            p.locator("#jumpRows .pin").first.click()
            p.locator("#jumpRows [aria-pressed=true]").first.wait_for()
            assert device.call("/history",key,{})["chats"][0]["pinned"]
            p.press("#jumpQuery","Enter")
            p.locator("#chatSelect option:checked").filter(has_text="周末展览").wait_for(state="attached")
            p.keyboard.press("Control+k")
            if os.getenv("LINZE_SHOTS"):
                p.screenshot(path=f"build/web/jump-{width}.png")
            p.fill("#jumpQuery","北门见面")
            p.press("#jumpQuery","Enter")
            p.locator("#briefBody article button").first.click()
            p.locator("#msg"+ident+".highlight").wait_for()
            p.evaluate("navigator.clipboard.writeText=async value=>{window.copiedAnswer=value}")
            p.locator("#msg"+ident).get_by_role("button",name="复制",exact=True).click()
            assert "北门见面" in p.evaluate("window.copiedAnswer")
            p.get_by_text("回到最新",exact=True).click()
            p.locator("#msg"+ident).wait_for(state="detached")
            if width==390:p.evaluate("document.documentElement.classList.add('dark')")
            # Switch scope after headers but before the old locate body is delivered.
            p.evaluate("""()=>{
                const request=window.fetch
                window.fetch=async(...args)=>{
                    const response=await request(...args)
                    if(args[0]==='/v1/locate'){
                        const json=response.json.bind(response)
                        response.json=async()=>{
                            const data=await json()
                            await new Promise(resolve=>{window.releaseLocate=resolve;document.body.dataset.pending='yes'})
                            if(window.innerWidth===320)throw new SyntaxError("truncated")
                            return data
                        }
                    }
                    return response
                }
            }""")
            p.keyboard.press("Control+k")
            p.fill("#jumpQuery","北门见面")
            p.press("#jumpQuery","Enter")
            hit=p.locator("#briefBody article button").first
            hit.tap() if width<800 else hit.click()
            p.wait_for_selector("body[data-pending]")
            p.select_option("#scope","web")
            p.evaluate("async()=>{releaseLocate();await new Promise(r=>setTimeout(r,0));await refresh()}")
            assert p.locator("#msg"+ident).count()==0
            assert p.evaluate("archive.length===0")
            assert not p.inner_text("#tip"),p.inner_text("#tip")
            p.select_option("#scope","private")
            p.wait_for_selector('#chatSelect option[value="'+chat+'"]',state="attached")
            p.select_option("#chatSelect",value=chat)
            p.locator("#chatSelect option:checked").filter(has_text="周末展览").wait_for(state="attached")
            p.evaluate("""()=>{window.SpeechRecognition=class{start(){window.dictation=this} abort(){}}}""")
            p.fill("#goal","北门集合")
            p.locator("#goal").evaluate("n=>n.setSelectionRange(2,2)")
            p.click("#mic")
            p.evaluate("dictation.onresult({results:[[{transcript:'三点'}]]})")
            assert p.input_value("#goal")=="北门三点集合"
            p.click("#undoVoice")
            assert p.input_value("#goal")=="北门集合"
            p.select_option("#chatSelect",value="")
            p.locator("#chatSelect option:checked").filter(has_text="默认会话").wait_for(state="attached")
            assert p.input_value("#goal")==""
            p.select_option("#chatSelect",value=chat)
            p.locator("#chatSelect option:checked").filter(has_text="周末展览").wait_for(state="attached")
            assert p.input_value("#goal")=="北门集合"
            p.fill("#goal","")
            p.keyboard.press("Control+k")
            p.fill("#jumpQuery","插件")
            p.press("#jumpQuery","Enter")
            p.locator("section").nth(5).wait_for()
            p.click("#jumpOpen" if width>800 else "#mobileJump")
            p.fill("#jumpQuery","模型与更新")
            p.press("#jumpQuery","Enter")
            p.locator("#config").wait_for()
            p.select_option("#scope",value="web")
            p.keyboard.press("Control+k")
            assert "周末展览" not in p.inner_text("#jumpRows")
            p.keyboard.press("Escape")
            assert not errors,errors
            device.call("/control",key,dict(action="pinChat",chat=chat,pinned=False))
            p.close()
    finally:
        browser.close()
        srv.shutdown()
        srv.server_close()
print("Cross-device pins, keyboard, message jump and dictation OK")
