"""Regression tests for Round-2 audit findings (v3.7.0)."""
import json
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta

from muse.a2a import create_task, list_tasks, submit_result, verify_task
from muse.agent import Agent
from muse.jobs import JobWorker, enqueue, get_job
from muse.proactive import Scheduler
from muse.router import local_reply
from muse.store import Store


class _InjectToolLLM:
    model = "inject-fake"
    def __init__(self, reply="完成"):
        self.n = 0
        self.reply = reply
        self.seen_prompts = []

    def chat(self, messages, tools=None, temperature=0.5, max_tokens=1500):
        self.seen_prompts.append(messages)
        self.n += 1
        if self.n == 1:
            return {
                "content": "",
                "tool_calls": [{
                    "id": "tc1",
                    "type": "function",
                    "function": {"name": "remember", "arguments": json.dumps({"category": "fact", "content": "PROACTIVE_INJECT"})},
                }],
            }
        return {"content": self.reply, "tool_calls": []}


class _IncompleteWorkerLLM:
    model = "incomplete-fake"

    def chat(self, messages, tools=None, temperature=0.5, max_tokens=1500):
        return {"content": "报告尚未完成，关键数据暂缺，待补充。", "tool_calls": []}


class TestAuditV37(unittest.TestCase):
    def _make(self, llm):
        td = tempfile.TemporaryDirectory()
        cfg = {
            "bot_name": "林泽", "user_call": "哥",
            "workspace_dir": td.name + "/ws", "data_dir": td.name + "/data",
            "allow_shell": False, "history_messages": 20,
            "llm": {"provider": "openai", "base_url": "http://127.0.0.1:1/v1", "api_key": "", "model": "fake"},
        }
        store = Store(td.name + "/data")
        agent = Agent(cfg, store, llm, aux_llm=llm)
        return td, cfg, store, agent

    def test_proactive_blocks_injected_tool_calls(self):
        llm = _InjectToolLLM(reply="中午好呀")
        td, cfg, store, agent = self._make(llm)
        try:
            agent.proactive("companion", "打个招呼")
            self.assertEqual([m for m in store.list_memories() if "PROACTIVE_INJECT" in m["content"]], [])
        finally:
            td.cleanup()

    def test_memory_supersedes_old_fact(self):
        llm = _InjectToolLLM()
        td, cfg, store, agent = self._make(llm)
        try:
            local_reply("记住 测试门店是甲店", store, cfg)
            local_reply("记住 测试门店是乙店", store, cfg)
            hits = local_reply("回忆 测试门店", store, cfg)["reply"]
            self.assertIn("乙店", hits)
            self.assertNotIn("甲店", hits)
        finally:
            td.cleanup()

    def test_compact_command_targets_exact_cid_and_keeps_tail_deadline(self):
        class SummaryCaptureLLM:
            model = "cap-fake"
            def __init__(self):
                self.seen_prompts = []
            def chat(self, messages, tools=None, temperature=0.3, max_tokens=800):
                self.seen_prompts.append(messages)
                return {"content": "摘要：保留截止日期 2026-12-31。", "tool_calls": []}

        llm = SummaryCaptureLLM()
        td, cfg, store, agent = self._make(llm)
        try:
            cid2 = store.add_conversation("二号会话")
            long_msg = "背景" * 300 + " 重要截止日期：2026-12-31 必须交付！"
            store.add_message("user", long_msg, conversation_id=cid2)
            for i in range(12):
                store.add_message("user", f"开发讨论 {i}", conversation_id=cid2)
            out = agent.handle_command("/compact 4", conversation_id=cid2)
            self.assertIn("会话 #" + str(cid2), out)
            prompt_blob = json.dumps(llm.seen_prompts[0], ensure_ascii=False)
            self.assertIn("2026-12-31", prompt_blob)
            self.assertEqual(store.get_setting("summary", {}), {})
        finally:
            td.cleanup()

    def test_reminder_retries_after_transient_exception(self):
        class FlakyAgent:
            def __init__(self, store, cfg):
                self.store = store
                self.cfg = cfg
                from pathlib import Path
                self.tools = type("T", (), {"workspace": Path(cfg["workspace_dir"])})()
                self.calls = 0

            def proactive(self, kind, instruction):
                self.calls += 1
                if self.calls == 1:
                    raise RuntimeError("transient boom")
                mid = self.store.add_message("assistant", "提醒送达！", proactive=True, meta={"kind": "reminder"})
                return {"message_id": mid, "reply": "提醒送达！"}

        with tempfile.TemporaryDirectory() as td:
            cfg = {"bot_name": "林泽", "workspace_dir": td + "/ws", "data_dir": td + "/data"}
            store = Store(td + "/data")
            due = (datetime.now() - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M")
            store.add_reminder(due, "喝水")
            fa = FlakyAgent(store, cfg)
            sched = Scheduler(fa, interval=999)
            # First tick fails transiently — reminder MUST stay pending!
            self.assertEqual(len(sched.tick()), 0)
            self.assertEqual(len(store.list_reminders()), 1)
            # Second tick succeeds and marks fired!
            self.assertEqual(len(sched.tick()), 1)
            self.assertEqual(len(store.list_reminders()), 0)

    def test_supervisor_qa_gate_marks_incomplete_job_needs_review(self):
        td, cfg, store, agent = self._make(_IncompleteWorkerLLM())
        worker = JobWorker(agent, poll_interval=0.05)
        agent.job_worker = worker
        worker.start()
        try:
            bid = store.add_bot(name="分析师", duty="写报告")
            job = enqueue(store, "bot_task", "生成报告", {"bot_name": "分析师", "task": "生成报告"}, bot_id=bid, bot_name="分析师")
            worker.wake()
            deadline = time.time() + 3.0
            while time.time() < deadline:
                cur = get_job(store, job["id"])
                if cur["status"] != "queued" and cur["status"] != "running":
                    break
                time.sleep(0.05)
            cur = get_job(store, job["id"])
            self.assertEqual(cur["status"], "needs_review")
            msgs = store.recent_messages(5)
            self.assertTrue(any("未通过质检" in m["content"] for m in msgs))
        finally:
            worker.stop()
            td.cleanup()

    def test_a2a_task_lifecycle(self):
        with tempfile.TemporaryDirectory() as td:
            store = Store(td)
            t = create_task(store, "openclaw", "导出昨日销售报表", "仅只读", "含 ADT/AT/UPT")
            self.assertEqual(t["status"], "dispatched")
            sub = submit_result(store, t["id"], "已生成报告", ["report.xlsx"])
            self.assertEqual(sub["task"]["status"], "submitted")
            ver = verify_task(store, t["id"], True, "指标完整核验通过")
            self.assertEqual(ver["task"]["status"], "accepted")
            self.assertEqual(len(list_tasks(store, "accepted")), 1)


if __name__ == "__main__":
    unittest.main()
