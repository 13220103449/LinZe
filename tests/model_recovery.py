"""Real token rotation on one loopback address and lost-response regression."""
import os
from pathlib import Path
import tempfile
import threading
from unittest.mock import patch
from playwright.sync_api import sync_playwright
from linze.memory import Ledger
from linze.runtime import Runtime
from linze.server import make_server


with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
    path = Path(tmp)/"example.sqlite"
    def start(port=0):
        rt = Runtime(Ledger(path))
        srv,url = make_server(rt,None,port)
        threading.Thread(target=srv.serve_forever,daemon=True).start()
        return rt,srv,url
    rt,srv,url = start()
    browser = pw.chromium.launch(executable_path=os.getenv("LINZE_CHROMIUM") or None)
    page = browser.new_page()
    page.set_default_timeout(4500)
    def opened(url):
        if page.url=="about:blank":
            page.goto(url)
        else:
            page.goto(url)
            page.locator("#talk").wait_for(state="visible")
        page.click("#spaces summary")
        page.locator("nav button").nth(9).click()
        page.locator("#vendorList").filter(has_text="还没有").wait_for()
        page.click("#createVendor summary")
        for k,v in dict(vendor="测试",url="https://example.invalid",name="m").items():
            page.fill("#vendorForm [name="+k+"]",v)
    def save(message):
        page.fill("#vendorForm [name=key]","dummy")
        page.click("#vendorForm button")
        page.locator("#modelStatus").filter(has_text=message).wait_for()
        assert not page.input_value("#vendorForm [name=key]")
    try:
        opened(url)
        port=srv.server_port
        srv.shutdown()
        srv.server_close()
        rt,srv,url=start(port)
        save("403")
        assert "重启" in page.inner_text("#tip")
        assert not rt.settings.call("private")["vendors"]
        opened(url)
        with patch.object(rt.settings,"cipher",side_effect=ImportError):
            save("cryptography")
        page.route("**/v1/models",lambda r:r.abort(),times=1)
        save("未收到")
        page.route("**/v1/models",lambda r:r.fulfill(status=401),times=1)
        save("401")
        page.route("**/v1/models",lambda r:r.fulfill(status=200,content_type="text/html",body="<html>login</html>"),times=1)
        save("登录页")
        page.fill("#vendorForm [name=url]","http://example.invalid")
        save("HTTPS")
        assert not rt.settings.call("private")["vendors"]
        page.fill("#vendorForm [name=url]","https://example.invalid")
        save("尚未启用")
        assert len(rt.settings.call("private")["vendors"])==1 and not rt.model
        assert not page.inner_text("#tip")
        print("Restart, 403, 401, network, login, validation, encryption and recovery OK")
    finally:
        browser.close()
        srv.shutdown()
        srv.server_close()
