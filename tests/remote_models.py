"""Real HTTPS over loopback, temporary self-signed certificate and synthetic data."""
import datetime as dt
import os
import json
import ipaddress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.request import build_opener, HTTPSHandler, ProxyHandler
from linze.provider import NoRedirect
from pathlib import Path
import ssl
import tempfile
import threading
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from playwright.sync_api import sync_playwright
from linze.memory import Ledger
from linze.runtime import Runtime
from linze.mobile import Devices, mobile_server


with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,"localhost")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now-dt.timedelta(minutes=1)).not_valid_after(now+dt.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),False)
            .sign(key,hashes.SHA256()))
    pem = Path(tmp)/"fixture.pem"
    pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM)+key.private_bytes(
        serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(pem)
    rt = Runtime(Ledger(Path(tmp)/"fixture.db"))
    class Fixture(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            content = json.dumps({"answer":"fixture "+body["model"]})
            if self.path=="/v1/messages":
                assert self.headers["x-api-key"]=="fixture" and "system" in body
                reply = dict(content=[dict(type="text",text=content)],stop_reason="end_turn")
            else:
                assert self.path=="/v1/chat/completions" and self.headers["Authorization"]=="Bearer fixture"
                reply = dict(choices=[dict(message=dict(content=content))])
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(reply).encode())

    upstream = ThreadingHTTPServer(("127.0.0.1",0),Fixture)
    upstream.socket = ctx.wrap_socket(upstream.socket,server_side=True)
    threading.Thread(target=upstream.serve_forever,daemon=True).start()
    try:
        trust = ssl.create_default_context(cafile=str(pem))
        transport = build_opener(ProxyHandler({}),HTTPSHandler(context=trust),NoRedirect())
        with patch("linze.provider.build_opener",return_value=transport):
            for kind in ("openai","anthropic"):
                rt.settings.call("private",op="create",vendor=kind,name="local",key="fixture",
                                 kind=kind,url=f"https://127.0.0.1:{upstream.server_port}")
                rt.settings.call("private",op="add",vendor=kind,name="second")
                rt.settings.call("private",op="use",vendor=kind,name="second")
                rt.submit("private","测试问答 "+kind)
                rt.tick()
                job = rt.state("private")["jobs"][0]
                assert json.loads(job["result"])["answer"]=="fixture second"
                rt.settings.call("private",op="reset")
                rt.settings.call("private",op="remove",vendor=kind)
    finally:
        upstream.shutdown()
        upstream.server_close()
    d = rt.devices = Devices(rt.db)
    d.settings = rt.settings
    srv = mobile_server(d,0)
    from contextlib import ExitStack
    stack = ExitStack()
    port = srv.server_port
    if os.getenv("LINZE_TEST_NGINX"):
        from nginx_fixture import tls_proxy
        port = stack.enter_context(tls_proxy(os.environ["LINZE_TEST_NGINX"],tmp,pem,port))
    else:
        srv.socket = ctx.wrap_socket(srv.socket,server_side=True)
    threading.Thread(target=srv.serve_forever,daemon=True).start()
    browser = pw.chromium.launch(executable_path=os.getenv("LINZE_CHROMIUM") or None)
    try:
        page = browser.new_page(viewport=dict(width=390,height=844),ignore_https_errors=True)
        page.set_default_timeout(5000)
        origin = f"https://127.0.0.1:{port}"
        if os.getenv("LINZE_TEST_NGINX"):
            token = d.call("/pair","",dict(code=d.invite("private"),label="fixture"))["token"]
            for _ in range(20):
                upload = page.request.post(origin+"/fixture-send",data=b"x"*540032,
                                           headers={"Authorization":"Bearer "+token})
                assert upload.status == 413, upload.status
            for path in ("/","/v1/state","/send","/models/"):
                assert page.request.post(origin+path,data={}).status==404
            assert page.request.post(origin+"/models",data={},headers={"Origin":"https://example.invalid"}).status==403
        page.goto(origin+"/models")
        code = d.model_access("private",True)["code"]
        page.fill("#code",code)
        page.click("#auth button")
        page.click("#createVendor summary")
        for k,v in dict(vendor="测试",url="https://example.invalid",key="fixture",name="one").items():
            page.fill("#vendorForm [name="+k+"]",v)
        page.click("#vendorForm button")
        page.locator("#vendorList").filter(has_text="one").wait_for()
        assert rt.settings.call("private")["vendors"][0]["models"]==["one"]
        assert page.input_value("#vendorForm [name=key]")==""
        page.on("dialog",lambda dialog:dialog.accept())
        page.get_by_role("button",name="设为主模型").click()
        select = page.get_by_label("one 的模型分工")
        select.select_option("fast")
        page.locator("#vendorList b").filter(has_text="快速").wait_for()
        assert rt.model.fast.model_name=="one"
        select.select_option("-fast")
        page.locator("#vendorList b").filter(has_text="快速").wait_for(state="detached")
        assert rt.model.fast is None
        page.click("#exit")
        page.wait_for_selector("#auth")
        page.fill("#code",code)
        page.click("#auth button")
        page.locator("#notice").filter(has_text="有效期").wait_for()
        assert not page.is_visible("#panel")
    finally:
        browser.close()
        stack.close()
        srv.shutdown()
        srv.server_close()
print("HTTPS model access and single-use revocation OK")
