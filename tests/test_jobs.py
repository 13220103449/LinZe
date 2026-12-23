"""Tests for the persistent SQLite-backed background JobQueue."""
import json
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

from muse.agent import Agent
from muse.jobs import (
    JobWorker,
    cancel_job,
    enqueue,
    get_job,
    list_jobs,
    queue_stats,
    recover_interrupted,
    retry_job,
)
from muse.server import make_handler
from muse.store import Store


class _SlowWorkerLLM:
    model = "slow-fake"

    def __init__(self, delay: float = 0.25):
        self.delay = delay
        self.started = threading.Event()

    def chat(self, messages, tools=None, temperature=0.5, max_tokens=1500):
        self.started.set()
        time.sleep(self.delay)
        return {"content": "异步后台分析已完成", "tool_calls": []}


class TestJobQueue(unittest.TestCase):
    def _make(self, delay=0.15):
        td = tempfile.TemporaryDirectory()
        cfg = {
            "bot_name": "林泽", "user_call": "哥",
            "workspace_dir": td.name + "/ws", "data_dir": td.name + "/data",
            "allow_shell": False, "server": {"host": "127.0.0.1", "port": 0, "access_token": ""},
            "llm": {"provider": "openai", "base_url": "http://127.0.0.1:1/v1", "api_key": "", "model": "fake"},
        }
        store = Store(td.name + "/data")
        llm = _SlowWorkerLLM(delay)
        agent = Agent(cfg, store, llm)
        return td, cfg, store, agent, llm

    def test_async_job_executes_without_blocking_chat_lock(self):
        td, cfg, store, agent, llm = self._make(delay=0.35)
        worker = JobWorker(agent, poll_interval=0.05)
        agent.job_worker = worker
        worker.start()
        try:
            bid = store.add_bot(name="调研", duty="后台调研")
            job = enqueue(store, "bot_task", "查资料", {"bot_name": "调研", "task": "查资料"}, bot_id=bid, bot_name="调研")
            worker.wake()
            self.assertTrue(llm.started.wait(timeout=2.0))
            # Crucial guarantee: while worker job is RUNNING, main agent.lock MUST remain free!
            acquired = agent.lock.acquire(blocking=False)
            self.assertTrue(acquired, "Background job MUST NOT hold agent.lock!")
            if acquired:
                agent.lock.release()
            deadline = time.time() + 3.0
            while time.time() < deadline:
                cur = get_job(store, job["id"])
                if cur["status"] == "done":
                    break
                time.sleep(0.05)
            cur = get_job(store, job["id"])
            self.assertEqual(cur["status"], "done")
            self.assertIn("异步后台分析已完成", cur["result"])
            # Completion message pushed back to chat
            msgs = store.recent_messages(10)
            self.assertTrue(any("后台任务 #" in m["content"] and "已完成" in m["content"] for m in msgs))
        finally:
            worker.stop()
            td.cleanup()

    def test_crash_recovery_fails_interrupted_without_duplicate_write(self):
        td, cfg, store, agent, _ = self._make()
        try:
            j1 = enqueue(store, "bot_task", "中断1", {"task": "a"}, max_attempts=2)
            j2 = enqueue(store, "bot_task", "中断2", {"task": "b"}, max_attempts=1)
            store._exec("UPDATE jobs SET status='running', attempts=1 WHERE id IN (?,?)", (j1["id"], j2["id"]))
            rec = recover_interrupted(store)
            self.assertEqual(rec, {"requeued": 0, "failed": 2})
            self.assertEqual(get_job(store, j1["id"])["status"], "failed")
            self.assertEqual(get_job(store, j2["id"])["status"], "failed")
            self.assertIn("防止重复写入", get_job(store, j1["id"])["error"])
        finally:
            td.cleanup()

    def test_cancel_and_retry_flow(self):
        td, cfg, store, agent, _ = self._make()
        try:
            j = enqueue(store, "bot_task", "待取消", {"task": "x"})
            self.assertTrue(cancel_job(store, j["id"])["ok"])
            self.assertEqual(get_job(store, j["id"])["status"], "cancelled")
            self.assertTrue(retry_job(store, j["id"])["ok"])
            self.assertEqual(get_job(store, j["id"])["status"], "queued")
            self.assertEqual(queue_stats(store)["queued"], 1)
        finally:
            td.cleanup()

    def test_rest_api_enqueue_list_cancel(self):
        td, cfg, store, agent, _ = self._make(delay=0.1)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(agent, cfg))
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            bid = store.add_bot(name="报告员", duty="写周报")
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/jobs/enqueue",
                data=json.dumps({"kind": "bot_task", "bot_id": bid, "task": "生成周报"}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                enq = json.loads(r.read().decode())
            self.assertTrue(enq["ok"])
            jid = enq["job"]["id"]
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/jobs", timeout=5) as r:
                lst = json.loads(r.read().decode())
            self.assertEqual(lst["stats"]["queued"], 1)
            creq = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/jobs/cancel",
                data=json.dumps({"id": jid}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(creq, timeout=5) as r:
                can = json.loads(r.read().decode())
            self.assertTrue(can["ok"])
            self.assertEqual(len(list_jobs(store, status="cancelled")), 1)
        finally:
            srv.shutdown()
            srv.server_close()
            td.cleanup()


if __name__ == "__main__":
    unittest.main()
