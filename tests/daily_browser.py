"""Two browser contexts, real loopback storage, synthetic model and recognition callbacks."""
import os
from pathlib import Path
import tempfile
import threading
from playwright.sync_api import sync_playwright
from linze.memory import Ledger
from linze.runtime import Runtime
from linze.mobile import Devices
from linze.server import make_server
from linze.workbench import Workbench


with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
    calls = []
    def model(system, data):
        calls.append(data)
        return {"answer":"合成回答 "+str(len(calls))}
    rt = Runtime(Ledger(Path(tmp)/"daily.db"),model)
    rt.devices = Devices(rt.db,live=True)
    srv,url = make_server(rt,Workbench(fixture=True))
    threading.Thread(target=srv.serve_forever,daemon=True).start()
    browser = pw.chromium.launch(executable_path=os.getenv("LINZE_CHROMIUM") or None)
    errors = []
    try:
        def client(width):
            p = browser.new_page(viewport={"width":width,"height":800})
            p.set_default_timeout(6000)
            p.on("pageerror",lambda e:errors.append(str(e)))
            p.on("dialog",lambda d:d.accept("报表" if "新会话" in d.message else "周报"))
            p.goto(url)
            p.locator("#mode").filter(has_text="已开启外部模型").wait_for()
            return p
        cell = client(320)
        cell.click("#newChat")
        cell.locator("#chatSelect option:checked").filter(has_text="报表").wait_for(state="attached")
        cell.click("#renameChat")
        cell.locator("#chatSelect option:checked").filter(has_text="周报").wait_for(state="attached")
        assert cell.eval_on_selector("#chatBar","b=>b.scrollWidth<=b.clientWidth")
        cell.click("#openFiles")
        cell.locator("#fileList").filter(has_text="暂无").wait_for()
        cell.set_input_files("#sourceFiles",dict(name="sales.csv",mimeType="text/csv",buffer=b"sales\n120"))
        cell.fill("#fileQuestion","读表")
        cell.click("#uploadFiles")
        cell.locator("#fileDesk").wait_for(state="hidden")
        assert rt.tick()
        cell.locator("#feed").filter(has_text="合成回答 1").wait_for()
        desk = client(1280)
        assert "读表" not in desk.inner_text("#feed")
        desk.select_option("#chatSelect",label="周报")
        desk.locator("#feed").filter(has_text="读表").wait_for()
        desk.click("#openFiles")
        desk.fill("#fileQuestion","具体多少")
        desk.click("#fileList button:has-text('追问')")
        desk.locator("#fileDesk").wait_for(state="hidden")
        assert rt.tick()
        assert "120" in calls[-1]["documents"][0]["text"]
        desk.locator("#feed").filter(has_text="合成回答 2").wait_for()
        desk.click("#openFiles")
        desk.click("#fileList button:has-text('移除')")
        desk.locator("#fileList").filter(has_text="暂无").wait_for()
        desk.keyboard.press("Escape")
        desk.evaluate("""() => {
           window.mics=[]
           window.SpeechRecognition=class {start(){mics.push(this)} abort(){this.aborted=true}}
        }""")
        desk.click("#mic")
        desk.click("#mic")
        desk.evaluate("mics[0].onresult({results:[[{transcript:'过期'}]]})")
        assert not desk.input_value("#goal")
        desk.click("#callVoice")
        desk.click("#interruptVoice")
        assert desk.evaluate("mics.length===3 && mics[1].aborted")
        desk.select_option("#chatSelect",value="")
        assert desk.evaluate("mics[2].aborted")
        desk.locator("#renameChat").wait_for(state="hidden")
        def lose_reply(route):
            response=route.fetch()
            assert response.ok
            route.abort()
        desk.route("**/v1/submit",lose_reply,times=1)
        desk.fill("#goal","回执丢失")
        desk.click("#send")
        desk.locator("#tip").filter(has_text="原样重试").wait_for()
        desk.reload()
        desk.locator("#feed").filter(has_text="回执丢失").wait_for()
        desk.fill("#goal","回执丢失")
        with desk.expect_response("**/v1/submit"):
            desk.click("#send")
        assert len(rt.state("private")["jobs"])==1
        desk.click("#spaces summary")
        desk.locator("nav button").nth(1).click()
        with desk.expect_response("**/v1/life"):
            desk.click("#lifeDesk > summary")
        desk.fill("#lifeName","专栏")
        desk.click("#lifeGrant")
        desk.locator("#lifeStatus").filter(has_text="本页 0").wait_for()
        line = b'{"id":"j1","at":"2026-01-02T00:00:00Z","kind":"note","version":1,"data":{"note":"demo"}}'
        desk.set_input_files("#lifeFile",dict(name="test.jsonl",mimeType="text/plain",buffer=line))
        desk.click("#lifeImport")
        desk.locator("#lifeStatus").filter(has_text="新增 1").wait_for()
        desk.click("#lifeFind")
        desk.click("#lifeRows summary")
        assert "demo" in desk.inner_text("#lifeRows")
        with desk.expect_download() as download:
            desk.click("#lifeExport")
        assert download.value.path().read_bytes()==line+bytes([10])
        desk.click("#lifeRows button:has-text('归档')")
        desk.locator("#lifeStatus").filter(has_text="本页 0").wait_for()
        desk.click("#lifeArchived")
        desk.click("#lifeRows button:has-text('恢复')")
        desk.locator("#lifeStatus").filter(has_text="本页 0").wait_for()
        desk.click("#lifeEditor summary")
        desk.fill("#lifeBody","初稿")
        desk.click("#lifeSave")
        desk.click("#lifeRows button:has-text('修订')")
        desk.fill("#lifeBody","修订稿")
        desk.click("#lifeSave")
        desk.locator("#lifeRows p").filter(has_text="修订稿").wait_for()
        desk.locator("#lifeRows article").filter(has_text="修订稿").get_by_text("版本历史").click()
        desk.locator("#lifeStatus").filter(has_text="历史版本 · 本页 2").wait_for()
        desk.click("#bills summary")
        csv="流水号,交易时间,收/支,金额(元)\nA01,2026-01-02 10:20:30,支出,12.30"
        desk.set_input_files("#billFile",dict(name="test.csv",mimeType="text/csv",buffer=csv.encode()))
        desk.click("#billPreview")
        desk.locator("#billStatus").filter(has_text="¥12.30").wait_for()
        desk.click("#billCommit")
        desk.locator("#lifeRows").filter(has_text="人民币流水").wait_for()
        desk.click("#lifeRevoke")
        desk.locator("#lifeStatus").filter(has_text="已撤销").wait_for()
        assert desk.is_disabled("#lifeFind") and "demo" not in desk.inner_text("#lifeRows")
        assert not errors,errors
        print("Conversation, handoff, retained files and voice callbacks OK")
    finally:
        browser.close()
        srv.shutdown()
        srv.server_close()
