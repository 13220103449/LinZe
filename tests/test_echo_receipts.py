"""Exercise authorized Echo route handlers in a synthetic, isolated library."""
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from threading import Barrier
from types import SimpleNamespace

from muse import echo_api as echo
from muse.routes_content import handle_content_post
from muse.server import serve_in_thread
from muse.store import Store


class EchoReceipts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = tmp.name
        self.store = Store(tmp.name)
        self.addCleanup(self.store.close)
        self.bid = echo.add_book(self.store, "示例", progress=60)

    def post(self, route, store=None, **body):
        reply = handle_content_post("/api/echo/" + route, body, {}, store or self.store, None)
        self.assertIsNotNone(reply)
        return reply

    def progress(self, value, **kwargs):
        return self.post("books/progress", id=self.bid, progress=value, **kwargs)

    def test_replay_after_restart_does_not_duplicate_or_move_quote(self):
        body = dict(book_id=self.bid, quote="文字", event_id="local-1")
        code, first = self.post("highlight", **body)
        self.assertEqual(code, 200)
        self.progress(80)
        with Store(self.directory) as other:
            self.assertEqual(self.post("highlight", other, **body), (200, first))
        self.assertEqual(self.post("highlight", note="改过", **body)[0], 409)
        highlights = echo.anti_spoiler_recap(self.store, self.bid)["highlights"]
        self.assertEqual([(h["id"], h["progress"]) for h in highlights], [(first["id"], 60)])
        self.assertNotEqual(self.post("highlight", device_id="phone", **body)[1]["id"], first["id"])

    def test_out_of_order_upload_and_explicit_rewind(self):
        self.post("highlight", book_id=self.bid, quote="后文")
        code, stale = self.progress(30, event_id="old", recorded_at="2026-01-01T00:00:00Z")
        self.assertEqual(code, 200)
        self.assertEqual(stale["books"][0]["progress"], 60)
        self.assertFalse(stale["applied"])
        self.assertEqual(self.progress(10, event_id="rewind", base_revision=0)[0], 200)
        self.assertEqual(echo.anti_spoiler_recap(self.store, self.bid)["highlights"], [])
        self.assertEqual(self.progress(90, event_id="conflict", base_revision=0)[0], 409)
        self.assertEqual(self.progress(90, event_id="rewind", base_revision=0)[0], 409)
        self.assertFalse(self.progress(30, event_id="old")[1]["applied"])
        self.assertEqual(self.progress(45, event_id="other", base_revision=1)[0], 200)
        replay = self.progress(10, event_id="rewind", base_revision=0)
        self.assertEqual(replay[0], 200)
        self.assertEqual((replay[1]["books"][0]["progress"], replay[1]["books"][0]["revision"]), (45, 2))

    def test_parallel_retries_with_separate_connections(self):
        gate = Barrier(2)
        with Store(self.directory) as other, ThreadPoolExecutor(2) as pool:
            def submit(store):
                gate.wait(timeout=5)
                return self.post("highlight", store, book_id=self.bid, quote="同一条", event_id="sync")
            a, b = pool.map(submit, [self.store, other])
        self.assertEqual(a, b)
        self.assertEqual(a[0], 200)
        self.assertEqual(echo.list_books(self.store)[0]["highlight_count"], 1)

    def test_legacy_clients_and_deleted_books(self):
        self.assertEqual(self.progress(20)[1]["books"][0]["progress"], 20)
        self.assertEqual(self.progress(70, base_revision=0)[0], 409)
        a = self.post("highlight", book_id=self.bid, quote="相同")
        b = self.post("highlight", book_id=self.bid, quote="相同")
        self.assertNotEqual(a[1]["id"], b[1]["id"])
        self.assertEqual(self.progress(70, event_id="e")[0], 200)
        self.assertTrue(echo.delete_book(self.store, self.bid))
        self.assertEqual(self.progress(70, event_id="e")[0], 404)
        self.assertEqual(self.post("highlight", book_id=self.bid, quote="不存在")[0], 404)
        self.assertEqual(self.store._one("SELECT COUNT(*) AS n FROM echo_receipts")["n"], 0)

    def test_invalid_sync_metadata_does_not_write(self):
        for payload in (dict(event_id=" "), dict(device_id=["x"]), dict(base_revision=False),
                        dict(base_revision=-1), dict(base_revision=2 ** 70)):
            self.assertEqual(self.progress(80, **payload)[0], 400)
        self.assertEqual(echo.list_books(self.store)[0]["progress"], 60)

    def test_http_retry_still_requires_authorization(self):
        cfg = {"server": {"host": "127.0.0.1", "port": 0, "access_token": "local-test"}}
        httpd = serve_in_thread(SimpleNamespace(store=self.store), cfg)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

        def post(token="", quote="例句"):
            conn = HTTPConnection(*httpd.server_address, timeout=5)
            try:
                data = json.dumps(dict(book_id=self.bid, event_id="e", quote=quote))
                conn.request("POST", "/api/echo/highlight", body=data,
                             headers={"X-Muse-Token": token, "Content-Type": "application/json"})
                response = conn.getresponse()
                return response.status, json.loads(response.read())
            finally:
                conn.close()

        self.assertEqual(post()[0], 401)
        created = post("local-test")
        self.assertEqual(created[0], 200)
        self.assertEqual(post("local-test"), created)
        self.assertEqual(post("other")[0], 401)
        self.assertEqual(post("local-test", "改过")[0], 409)
        self.assertEqual(echo.list_books(self.store)[0]["highlight_count"], 1)
