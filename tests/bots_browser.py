"""Exercise the real local UI, job queue and HTTP transport with synthetic replies."""
import json
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from linze.hub import Router
from linze.memory import Ledger
from linze.provider import endpoint
from linze.runtime import Runtime, run
from linze.server import make_server


class Fixture(BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        data = json.loads(body["messages"][1]["content"])
        self.calls.append(data)
        if "draft" in data:
            reply = {"ok": True, "reason": "已核对两条记录"}
        elif "brief" in data:
            reply = {"answer": "本周完成两项校对。"}
        else:
            self.send_error(400)
            return
        raw = json.dumps({"choices":[{"message":{"content":json.dumps(reply)}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
    api = ThreadingHTTPServer(("127.0.0.1",0), Fixture)
    model = endpoint(f"http://127.0.0.1:{api.server_port}/v1/chat/completions",
                     "", "fixture", "openai", "LINZE_LOCAL_")
    rt = Runtime(Ledger(Path(tmp)/"fixture.db"), Router(model))
    srv,url = make_server(rt,None)
    for target in (api.serve_forever, srv.serve_forever, rt.loop):
        threading.Thread(target=target, daemon=True).start()
    browser = pw.chromium.launch(executable_path=os.getenv("LINZE_CHROMIUM") or None)
    try:
        for width in (1440, 390, 320):
            p = browser.new_page(viewport={"width":width,"height":844})
            p.set_default_timeout(6500)
            errors = []
            p.on("pageerror", lambda e:errors.append(str(e)))
            p.goto(url)
            p.wait_for_selector("#mode:not(:empty)")
            def sidebar():
                if width < 801:
                    p.click("#menu")
            def shot(name):
                if os.getenv("LINZE_SHOTS"):
                    p.screenshot(path=str(Path(os.environ["LINZE_SHOTS"])/f"bot-{width}-{name}.png"))
            name = {1440:"周报编辑",390:"文案校对",320:"记录整理"}[width]
            sidebar()
            p.click("#addBot")
            p.fill("#botName",name)
            p.fill("#botDuty","核对本周记录，按完成事项和下周计划整理。")
            p.select_option("#botLimit","eco")
            assert p.evaluate("document.querySelector('#botEditor').scrollWidth<=innerWidth")
            shot("form")
            p.click("#botSave")
            p.locator("#botView h2").filter(has_text=name).wait_for()
            p.get_by_role("button",name="编辑设置").click()
            p.fill("#botKeyword","汇总"+name)
            p.click("#botSave")
            p.wait_for_selector("#botEditor",state="hidden")
            p.locator(".botConfig").filter(has_text="汇总"+name).wait_for()
            p.locator(".botConfig").get_by_text("暂停",exact=True).click()
            p.locator(".botConfig").get_by_text("启用",exact=True).click()
            p.locator(".botConfig").get_by_text("交给它处理").click()
            assert p.input_value("#goal")=="@"+name+" "
            p.locator("#goal").press("End")
            p.keyboard.insert_text("整理本周记录，周一校对首页，周二校对目录。")
            p.click("#send")
            p.locator("#feed article").filter(has_text="@"+name).filter(has_text="本周完成两项校对").wait_for()
            p.wait_for_function("() => document.querySelector('#feed article:last-child .reply')?.textContent.includes('本周完成两项校对')")
            p.reload()
            sidebar()
            p.locator("#bots button[data-bot^=bot_]").filter(has_text=name).click()
            p.locator("#botView").filter(has_text="已核对两条记录").wait_for()
            shot("history")
            assert not errors,errors
            p.close()
        assert len(Fixture.calls)==6,Fixture.calls
        rt.manage_bot("private", name="验收校对", duty="核对标题")
        bot = next(b for b in rt.state("private")["bots"] if b["name"] == "验收校对")

        def run_then_change(goal, *args, **kwargs):
            result = run(goal, *args, **kwargs)
            if goal == "撤销检查":
                rt.manage_bot("private", **dict(bot, duty="核对人名"))
            return result

        p = browser.new_page(viewport={"width":1440,"height":844})
        p.goto(url)
        with patch("linze.runtime.run", side_effect=run_then_change):
            p.fill("#goal", "@验收校对 撤销检查")
            p.click("#send")
            p.locator("#feed article").filter(has_text="请核对后重新派单").wait_for()
        p.locator("#bots button[data-bot^=bot_]").filter(has_text="验收校对").click()
        card = p.locator("#botView article").filter(has_text="撤销检查")
        card.get_by_text("已暂停", exact=False).wait_for()
        assert "已验收" not in card.inner_text()
        assert "本周完成两项校对" not in card.inner_text()
        p.close()
    finally:
        rt.stop.set()
        browser.close()
        for server in (srv,api):
            server.shutdown()
            server.server_close()
print("Custom bot browser and loopback transport OK")
