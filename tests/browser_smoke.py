"""Local fixture only. Starts an ephemeral process and never requests external pages."""

import os
import subprocess
import sys
import tempfile
from datetime import date, timedelta

from playwright.sync_api import sync_playwright

from linze.workbench import Workbench

with tempfile.TemporaryDirectory() as tmp:
    app = subprocess.Popen(
        [sys.executable, "linze.pyz", "serve", "--no-open", "--data", tmp],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        url = app.stdout.readline().strip()
        with sync_playwright() as p:
            b = p.chromium.launch(executable_path=os.getenv("LINZE_CHROMIUM") or None)
            for width in (390, 1280):
                page = b.new_page(viewport={"width": width, "height": 844})
                page.set_default_timeout(6000)
                page.add_init_script("""window.spoken=[];
                Object.defineProperty(window,'speechSynthesis',{value:{cancel(){},getVoices(){return [{voiceURI:'test',name:'test',localService:true,lang:'zh-CN'}]},speak(u){window.spoken.push(u.text)}}});
                Object.defineProperty(window,'SpeechSynthesisUtterance',{value:class {constructor(s){this.text=s}}})""")
                page.goto(url)
                page.locator("#mode").filter(has_text="本地预演").wait_for()
                page.click("#settings")
                page.check("#autoRead")
                page.click("#desk [data-close]")
                page.click("#clock")
                page.click("#clearTime")
                page.click("#more")
                page.click("#quick [data-goal=成长档案]")
                assert page.input_value("#goal") == "成长档案"
                assert page.evaluate("window.spoken.length") == 0
                page.fill("#goal", "记住 称呼=小林")
                page.click("#send")
                page.locator("#feed article").filter(has_text="已更新").first.wait_for()
                page.wait_for_timeout(1500)
                page.evaluate("refresh()")
                assert page.evaluate("window.spoken.length") == 1
                if width < 801:
                    page.click("#menu")
                page.click("#spaces summary")
                page.click("nav button:nth-child(2)")
                page.click("#mem button:first-of-type")
                page.locator("#history").filter(has_text="记住 称呼=小林").wait_for()
                assert page.evaluate("document.body.scrollWidth") <= width
                page.select_option("#scope", "web")
                page.wait_for_timeout(350)
                assert "小林" not in page.locator("body").inner_text()
                if width < 801:
                    page.click("#menu")
                page.click("#spaces summary")
                page.click("nav button:nth-child(3)")
                page.fill("#triggers", "部署网站" + str(width))
                page.fill("#method", "先做预演")
                page.click("#install")
                page.locator("#hit").filter(has_text="已保存").wait_for()
                page.fill("#probe", "帮忙部署网站" + str(width))
                page.click("#preview")
                page.locator("#hit").filter(has_text="唤醒").wait_for()
                page.fill("#probe", "晚安")
                page.click("#preview")
                page.locator("#hit").filter(has_text="保持静默").wait_for()
                if width < 801:
                    page.click("#menu")
                page.click("#spaces summary")
                page.click("nav button:nth-child(5)")
                for sel, value in [
                    ("who", "咖啡店经理"),
                    ("why", "增加茶歇订单"),
                    ("areas", "示例园区"),
                    ("topics", "放映"),
                ]:
                    page.fill("#" + sel, value)
                page.check("#active")
                with page.expect_response("**/v1/focus"):
                    page.click("#focusSave")
                page.locator("section details summary").filter(
                    has_text="手动录入"
                ).click()
                page.fill("#eventName", "示例放映" + str(width))
                page.fill(
                    "#eventText",
                    "示例园区 " + str(date.today() + timedelta(days=4)) + " 放映9小时",
                )
                page.click("#checkEvent")
                page.locator("#leads article").filter(has_text="分批").first.wait_for()
                page.locator("#leads button").filter(has_text="忽略").first.click()
                page.locator("#leads article").filter(
                    has_text="已忽略"
                ).first.wait_for()
                if width < 801:
                    page.click("#menu")
                page.click("#spaces summary")
                page.click("nav button:nth-child(6)")
                page.set_input_files(
                    "#package", "examples/event-assistant/skills/coffee-break/SKILL.md"
                )
                page.click("#inspect")
                page.locator("#review input[type=checkbox]").check()
                page.locator("#review input[placeholder]").fill("茶歇活动")
                page.locator("#review button").click()
                page.locator("#installed article").filter(
                    has_text="静默待命"
                ).wait_for()
                page.locator("#installed button").filter(has_text="停用").click()
                page.locator("#installed article").filter(has_text="已停用").wait_for()
                page.on("dialog", lambda d: d.accept())
                page.locator("#installed button").filter(has_text="卸载").click()
                page.locator("#installed article").filter(
                    has_text="暂无插件"
                ).wait_for()
                if width < 801:
                    page.click("#menu")
                page.click("#spaces summary")
                page.click("nav button:first-child")
                # Only private had a message so far. Create a scoped fixture.
                original = f"网页素材测试-{width}"
                page.fill("#goal", original)
                page.click("#send")
                message = page.locator("#feed article").filter(has_text=original)
                message.get_by_role("button", name="收为素材", exact=True).click()
                page.fill("#project", "第一章")
                page.click("#keep")
                page.locator("#clips article").filter(has_text="第一章").filter(
                    has_text=original
                ).wait_for()
                page.close()
            b.close()
    finally:
        app.terminate()
        app.wait(timeout=8)
        if os.name=="nt":
            # Windows may release handles shortly after TerminateProcess returns.
            import time
            time.sleep(.6)

w = Workbench(fixture=True)
try:
    assert w.act("view")["image"] != w.act("text", text="Hello")["image"]
    assert (
        w.worker.submit(lambda: w.page.locator("input").input_value()).result()
        == "Hello"
    )
    box = w.worker.submit(lambda: w.page.locator("button").bounding_box()).result()
    w.act("click", x=(box["x"] + 3) / 1100, y=(box["y"] + 3) / 690)
    assert (
        w.worker.submit(lambda: w.page.locator("button").inner_text()).result() == "42"
    )
finally:
    w.act("stop")
    w.worker.shutdown()
print("Mobile, desktop, offline browser OK")
