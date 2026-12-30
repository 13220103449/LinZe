"""Exercise real worker, approval and queue paths without a provider or remote tools."""
import tempfile
import unittest
from unittest.mock import patch

from muse.agent import Agent
from muse.approval import set_policy
from muse.jobs import JobWorker, _claim_next, enqueue, get_job, retry_job
from muse.llm import ScriptedLLM, tool_call
from muse.store import Store


class WorkerReceipts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = dict(data_dir=tmp.name + "/data", workspace_dir=tmp.name + "/ws",
                        allow_shell=True, bot_name="林泽", user_call="哥",
                        server={"keep_awake": False}, llm={"model": "mock"})
        self.store = Store(self.cfg["data_dir"])
        self.addCleanup(self.store.close)
        self.llm = ScriptedLLM()
        self.agent = Agent(self.cfg, self.store, self.llm)
        set_policy(self.store, "strict")
        self.bid = self.store.add_bot("核对员", "核对文件", allowed_tools=[
            "read_file", "run_shell", "write_file", "get_current_time"])
        self.cid = self.store.add_conversation("第二会话")
        self.worker = JobWorker(self.agent)

    def run_job(self, *calls, cid=None):
        self.llm.script = [{"tool_calls": list(calls)}, "全部搞定了"]
        job = enqueue(self.store, "bot_task", "同名任务", {}, conversation_id=cid or self.cid,
                      bot_id=self.bid, bot_name="核对员")
        self.worker._execute(_claim_next(self.store))
        return get_job(self.store, job["id"]), self.store.list_bot_tasks(self.bid)[0]

    def test_missing_read_cannot_be_declared_success_by_model(self):
        job, task = self.run_job(tool_call("read_file", {"path": "missing.txt"}))
        self.assertFalse(task["tools_used"][0]["ok"])
        self.assertEqual((job["status"], task["status"]), ("needs_review", "needs_review"))
        self.assertNotIn("搞定", self.store.recent_messages(1, conversation_id=self.cid)[0]["content"])
        # A real file containing the same words is still a successful read.
        (self.agent.tools.workspace / "ok.txt").write_text("文件不存在", encoding="utf-8")
        good, _ = self.run_job(tool_call("read_file", {"path": "ok.txt"}))
        self.assertEqual(good["status"], "done")

    def test_nonzero_exit_even_if_another_tool_succeeds(self):
        set_policy(self.store, "autonomous")
        job, task = self.run_job(tool_call("run_shell", {"command": "cat missing.txt"}),
                                 tool_call("get_current_time", {}, "c2"))
        self.assertFalse(task["tools_used"][0]["ok"])
        self.assertTrue(task["tools_used"][1]["ok"])
        self.assertEqual(job["status"], "needs_review")

    def test_identical_jobs_keep_receipts_in_origin_after_restart(self):
        call = tool_call("run_shell", {"command": "echo ok"})
        first, t1 = self.run_job(call, cid=1)
        second, t2 = self.run_job(call)
        pending = self.store.list_pending(conversation_id=self.cid)
        self.assertEqual(len(pending), 1)
        p = pending[0]
        self.assertEqual((p["job_id"], p["bot_task_id"]), (second["id"], t2["id"]))
        self.assertFalse(self.agent.resolve_pending(p["id"], False)["exec_ok"])
        self.assertFalse(self.agent.resolve_pending(p["id"], True)["ok"])
        self.assertNotIn("拒绝", self.store.recent_messages(1, conversation_id=1)[0]["content"])
        with Store(self.cfg["data_dir"]) as reopened:
            self.assertEqual(get_job(reopened, first["id"])["status"], "awaiting_approval")
            self.assertEqual(get_job(reopened, second["id"])["status"], "cancelled")
            tasks = {t["id"]: t["status"] for t in reopened.list_bot_tasks(self.bid)}
            self.assertEqual((tasks[t1["id"]], tasks[t2["id"]]), ("awaiting_approval", "cancelled"))

    def test_approval_failure_has_authoritative_reply(self):
        job, _ = self.run_job(tool_call("run_shell", {"command": "exit 1"}))
        pid = self.store.list_pending()[0]["id"]
        self.llm.script = ["搞定了"]
        out = self.agent.resolve_pending(pid, True)
        self.assertFalse(out["exec_ok"])
        self.assertIn("失败", out["reply"])
        self.assertNotIn("搞定", out["reply"])
        self.assertEqual(self.store.recent_messages(1, conversation_id=self.cid)[0]["content"], out["reply"])
        with Store(self.cfg["data_dir"]) as reopened:
            self.assertEqual(get_job(reopened, job["id"])["status"], "failed")
            self.assertEqual(reopened.list_bot_tasks(self.bid)[0]["status"], "failed")

    def test_two_approvals_settle_together(self):
        calls = []
        for name in ("a.txt", "b.txt"):
            (self.agent.tools.workspace / name).write_text("old", encoding="utf-8")
            calls.append(tool_call("write_file", {"path": name, "content": "new"}, name))
        job, _ = self.run_job(*calls)
        a, b = self.store.list_pending()
        self.agent.resolve_pending(b["id"], True)
        self.assertEqual(get_job(self.store, job["id"])["status"], "awaiting_approval")
        self.agent.resolve_pending(a["id"], False)
        self.assertEqual(get_job(self.store, job["id"])["status"], "cancelled")
        self.assertEqual(self.store.list_bot_tasks(self.bid)[0]["status"], "cancelled")

    def test_mention_uses_source_conversation(self):
        self.llm.script = [{"tool_calls": [tool_call("run_shell", {"command": "echo ok"})]}, "已完成"]
        reply = self.agent.chat("@核对员 检查", conversation_id=self.cid)
        self.assertIn("等待", reply["reply"])
        self.assertEqual(self.store.get_pending(reply["pending"][0]["pending_id"])["conversation_id"], self.cid)

    def test_supervisor_cannot_turn_failed_delegation_into_success(self):
        self.llm.script = [
            {"tool_calls": [tool_call("delegate_to_bot", {"bot_name": "核对员", "task": "查文件"})]},
            {"tool_calls": [tool_call("read_file", {"path": "missing.txt"})]},
            "全部搞定了", "都完成了"]
        r = self.agent.chat("请派核对员查文件", conversation_id=self.cid)
        self.assertIn("工具执行失败", r["reply"])
        self.assertFalse(r["tools"][0]["ok"])
        self.assertNotIn("完成", r["reply"])

    def test_early_approval_reconciles_before_notification(self):
        finish = self.store.finish_bot_task

        def intercept(*args):
            pid = self.store.list_pending()[0]["id"]
            self.assertTrue(self.agent.resolve_pending(pid, True)["exec_ok"])
            finish(*args)

        with patch.object(self.store, "finish_bot_task", side_effect=intercept):
            job, task = self.run_job(tool_call("run_shell", {"command": "echo ok"}))
        self.assertEqual((job["status"], task["status"]), ("done", "done"))
        self.assertNotIn("等待", self.store.recent_messages(1, conversation_id=self.cid)[0]["content"])

    def test_expiry_and_old_receipt_do_not_cancel_retry(self):
        call = tool_call("run_shell", {"command": "echo ok"})
        job, old = self.run_job(call)
        self.store._exec("UPDATE pending_actions SET created_at='2000-01-01'")
        self.assertEqual(self.store.expire_stale_pending(), 1)
        self.assertEqual(get_job(self.store, job["id"])["status"], "cancelled")
        self.assertTrue(retry_job(self.store, job["id"])["ok"])
        self.llm.script = [{"tool_calls": [call]}]
        self.worker._execute(_claim_next(self.store))
        self.store.settle_worker_approvals(old["id"])
        self.assertEqual(get_job(self.store, job["id"])["status"], "awaiting_approval")
        self.agent.resolve_pending(self.store.list_pending()[0]["id"], True)
        self.assertEqual(get_job(self.store, job["id"])["status"], "done")

    def test_approved_operation_cannot_erase_failed_read(self):
        job, _ = self.run_job(tool_call("read_file", {"path": "missing.txt"}),
                              tool_call("run_shell", {"command": "echo ok"}, "c2"))
        reply = self.agent.resolve_pending(self.store.list_pending()[0]["id"], True)
        self.assertIn("待核验", reply["reply"])
        self.assertEqual(get_job(self.store, job["id"])["status"], "needs_review")

    def test_shell_throttling_cannot_borrow_other_jobs_approval(self):
        call = tool_call("run_shell", {"command": "echo ok"})
        first, _ = self.run_job(call)
        other, _ = self.run_job(call)
        self.assertEqual(other["status"], "needs_review")
        self.agent.resolve_pending(self.store.list_pending()[0]["id"], True)
        self.assertEqual(get_job(self.store, first["id"])["status"], "done")
        self.assertEqual(get_job(self.store, other["id"])["status"], "needs_review")
