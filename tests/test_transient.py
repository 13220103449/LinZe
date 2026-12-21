import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from linze.hub import Router
from linze.memory import Ledger
from linze.provider import endpoint
from linze.runtime import Runtime


def http(code, **headers):
    return HTTPError("https://example.invalid", code, "private", headers, None)


def response(content, finish="stop"):
    return io.BytesIO(json.dumps(dict(choices=[dict(message=dict(content=content),
                                                  finish_reason=finish)])).encode())


class Transient(unittest.TestCase):
    def run_case(self, failures, name="test:free", goal="你好"):
        with tempfile.TemporaryDirectory() as root, patch("linze.provider.build_opener") as client:
            api = client.return_value.open
            api.side_effect = failures + [response('{"answer":"收到"}')]
            model = endpoint("https://openrouter.ai/api/v1/chat/completions","fixture",name,"openai")
            rt = Runtime(Ledger(Path(root)/"db"), Router(model))
            rt.web_submit("private",goal)
            rt.tick()
            with rt.db.db() as db:
                job, = db.execute("SELECT result FROM jobs")
                charges = db.execute("SELECT count(*) FROM charges").fetchone()[0]
            self.assertEqual(charges, api.call_count)
            return api.call_count, json.loads(job[0])

    def test_response_cleanup_failure(self):
        for code, name, expected in ((429, "test:free", 2), (502, "test:free", 2),
                                     (401, "test:free", 1), (503, "paid", 1)):
            with self.subTest(code=code, name=name):
                error = http(code)
                with patch.object(error, "close", side_effect=AttributeError("file")) as close:
                    count, result = self.run_case([error], name)
                    close.assert_called_once_with()
                self.assertEqual(count, expected)
                if expected == 2:
                    self.assertEqual(result["answer"], "收到")
                else:
                    self.assertEqual(result["status"], "failed")

    def test_recover(self):
        for error in (http(429),http(503),response("bad"),io.BytesIO(b"invalid")):
            count, result = self.run_case([error])
            self.assertEqual(count,2)
            self.assertEqual(result["answer"],"收到")
            self.assertEqual(len(result["usage"]["calls"]),2)
            self.assertEqual([c["returned"] for c in result["usage"]["calls"]],[False,True])
            self.assertTrue(all(c["duration_ms"]>=0 for c in result["usage"]["calls"]))

    def test_stop(self):
        for failures, name in (([http(401)],"test:free"),([http(503)],"paid"),
                               ([http(429, **{"Retry-After":"120"})],"test:free"),
                               ([http(502),http(502)],"test:free")):
            count, result = self.run_case(failures,name)
            self.assertEqual(count,len(failures))
            self.assertEqual(result["status"],"failed")
            self.assertNotIn("HTTPError",result["answer"])
            self.assertNotIn("private",result["answer"])

    def test_retry_does_not_shift_checkpoints(self):
        with tempfile.TemporaryDirectory() as root, patch("linze.provider.build_opener") as client:
            api = client.return_value.open
            api.side_effect = [
                response("bad"),
                response('{"tasks":[{"role":"web","brief":"写方案"}]}'),
                response('{"answer":"方案"}'),
                http(401),
                response('{"ok":true,"reason":"满足"}'),
            ]
            model = Router(endpoint("https://openrouter.ai/api/v1/chat/completions","fixture","test:free","openai"))
            ledger = Ledger(Path(root)/"db")
            rt = Runtime(ledger,model)
            rt.web_submit("private","任务 做网页")
            rt.tick()
            job, = rt.state("private")["jobs"]
            self.assertEqual(job["status"],"failed")
            self.assertEqual(api.call_count,4)
            rt = Runtime(ledger,model)
            rt.resume("private",job["id"],"balanced")
            rt.tick()
            job, = rt.state("private")["jobs"]
            self.assertEqual(job["status"],"completed")
            self.assertEqual(api.call_count,5)
            self.assertEqual(json.loads(job["result"])["usage"]["replayed_calls"],2)

    def test_cancel_during_backoff(self):
        with tempfile.TemporaryDirectory() as root, patch("linze.provider.build_opener") as client:
            api = client.return_value.open
            api.side_effect = http(503)
            model = endpoint("https://openrouter.ai/api/v1/chat/completions","fixture","test:free","openai")
            rt = Runtime(Ledger(Path(root)/"db"),Router(model))
            rt.web_submit("private","任务 整理周报")
            with patch("linze.budget.time.sleep", side_effect=lambda _: rt.stop.set()):
                rt.tick()
            self.assertEqual(api.call_count,1)

    def test_truncated(self):
        count, result = self.run_case([response("{","length")],goal="任务 撰写会议纪要")
        self.assertEqual(count,1)
        self.assertEqual(result["status"],"paused")
        self.assertIn("从检查点继续",result["answer"])
