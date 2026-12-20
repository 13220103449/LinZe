import json
import http.client
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from linze.mobile import Devices, mobile_server
from linze.runtime import Runtime
from linze.memory import Ledger
from linze.server import make_server


class TestMobile(unittest.TestCase):
    def test_flow(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        rt=Runtime(Ledger(Path(folder.name)/"data"))
        rt.devices=Devices(rt.db)
        web,url=make_server(rt,None)
        mobile=mobile_server(rt.devices,0)
        for srv in (web,mobile):
            threading.Thread(target=srv.serve_forever,daemon=True).start()
            self.addCleanup(srv.server_close)
            self.addCleanup(srv.shutdown)
        def post(path,key="",**body):
            port=(web if path.startswith("/v1") else mobile).server_port
            req=urllib.request.Request(f"http://127.0.0.1:{port}"+path,json.dumps(body).encode(),
                                       {"Authorization":"Bearer "+key})
            with urllib.request.urlopen(req,timeout=3) as res:
                return json.load(res)
        admin=url.split("#")[1]
        code=post("/v1/invite",admin)
        token=post("/pair",code=code,label="demo")["token"]
        conn=http.client.HTTPConnection("127.0.0.1",mobile.server_port,timeout=5)
        conn.request("POST","/send",b"x"*540032,{"Authorization":"Bearer "+token})
        with conn.getresponse() as response:
            self.assertEqual(response.status,413)
        conn.close()
        with self.assertRaises(urllib.error.HTTPError):
            post("/pair",code=code,label="demo")
        for path in ("/v1/export","/v1/life","/v1/cancel","/v1/submit"):
            with self.assertRaises(urllib.error.HTTPError) as denied:
                post(path,token)
            self.assertEqual(denied.exception.code,403)
            denied.exception.close()
        # Send headers and a small body separately, as urllib does on Windows.
        conn=http.client.HTTPConnection("127.0.0.1",web.server_port,timeout=3)
        try:
            conn.putrequest("POST","/v1/export")
            conn.putheader("Authorization","Bearer "+token)
            conn.putheader("Content-Length","2")
            conn.endheaders()
            conn.send(b"{")
            conn.send(b"}")
            with conn.getresponse() as response:
                self.assertEqual(response.status,403)
                response.read()
        finally:
            conn.close()
        msg=dict(text="记住 名字=测试",event="event")
        self.assertEqual(post("/send",token,**msg),post("/send",token,**msg))
        rt.tick()
        rows=post("/history",token)["messages"]
        self.assertEqual(len(rows),1)
        self.assertIn("已更新",rows[0]["answer"])
        ident=post("/v1/devices",admin)[0]["id"]
        post("/v1/devices",admin,revoke=ident)
        with self.assertRaises(urllib.error.HTTPError):
            post("/history",token)
        with patch("linze.mobile.time.time",return_value=0):
            expired=rt.devices.invite("private")
        with self.assertRaises(urllib.error.HTTPError):
            post("/pair",code=expired,label="demo")
