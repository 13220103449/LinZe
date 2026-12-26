"""Tests for v3.13.0 MiniMax-AI/minimax-code ports (pure stdlib)."""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from muse.agent import Agent
from muse.config import DEFAULTS
from muse.display_sanitize import (
    sanitize_message_for_display,
    sanitize_value_for_display,
    sanitize_wire_tool_result,
    strip_terminal_controls,
)
from muse.hooks import export_conversation_markdown, run_hooks, save_hooks
from muse.llm import ScriptedLLM
from muse.llm_preempt import PreemptionRegistry, build_preempted_notice, call_llm_preemptible
from muse.loop_guard import LLMReplyLoopGuard, check_reply_loop, loop_trip_message
from muse.mcp_client import search_registered_mcp_tools
from muse.router import select_tool_names
from muse.shell_env import ensure_trash_shim, prepare_shell_env, sanitize_subprocess_env
from muse.store import Store
from muse.tool_context import measure_stored_tool_usage, measure_tool_context
from muse.tools import Tool, Toolbox


def _make_cfg(tmp: str, **extra) -> dict:
    cfg = json.loads(json.dumps(DEFAULTS))
    cfg["data_dir"] = os.path.join(tmp, "data")
    cfg["workspace_dir"] = os.path.join(tmp, "ws")
    cfg["allow_shell"] = True
    cfg.update(extra)
    return cfg


class TestShellEnvAndTrashShim(unittest.TestCase):
    def test_layer_a_and_scrub_strip_credentials(self):
        env_in = {
            "PATH": "/usr/bin:/bin",
            "HOME": "/tmp/home",
            "MUSE_API_KEY": "secret-muse",
            "MUSE_TOKEN": "tok-123",
            "LINZE_SESSION_ID": "sess-9",
            "OPENAI_API_KEY": "sk-openai",
            "INPUT_ANTHROPIC_API_KEY": "sk-ant",
            "AWS_SECRET_ACCESS_KEY": "aws-secret",
            "GITHUB_TOKEN": "gh-ok-in-scrub",
            "NORMAL_VAR": "hello",
        }
        out, removed = sanitize_subprocess_env(env_in, mode="scrub")
        for k in ("MUSE_API_KEY", "MUSE_TOKEN", "LINZE_SESSION_ID", "OPENAI_API_KEY",
                  "INPUT_ANTHROPIC_API_KEY", "AWS_SECRET_ACCESS_KEY"):
            self.assertNotIn(k, out)
            self.assertIn(k, removed)
        self.assertEqual(out["GITHUB_TOKEN"], "gh-ok-in-scrub")
        self.assertEqual(out["NORMAL_VAR"], "hello")

    def test_strict_mode_keeps_protected_and_allowlist(self):
        env_in = {
            "PATH": "/usr/bin",
            "HOME": "/tmp/h",
            "LC_ALL": "en_US.UTF-8",
            "MY_CUSTOM_TOKEN": "drop",
            "DB_PASSWORD": "drop",
            "ALLOWED_API_KEY": "keep",
            "MONKEY": "keep",
            "TOKENIZER": "keep",
            "MUSE_API_KEY": "always-drop",
        }
        out, _ = sanitize_subprocess_env(env_in, mode="strict", allowlist=["ALLOWED_API_KEY", "MUSE_API_KEY"])
        self.assertNotIn("MY_CUSTOM_TOKEN", out)
        self.assertNotIn("DB_PASSWORD", out)
        self.assertNotIn("MUSE_API_KEY", out)  # Layer A ignores allowlist
        self.assertEqual(out["ALLOWED_API_KEY"], "keep")
        self.assertEqual(out["MONKEY"], "keep")
        self.assertEqual(out["TOKENIZER"], "keep")
        self.assertEqual(out["LC_ALL"], "en_US.UTF-8")

    def test_trash_shim_moves_file_instead_of_unlinking(self):
        if os.name == "nt":
            self.skipTest("POSIX shim test")
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_cfg(tmp)
            ws = Path(cfg["workspace_dir"])
            ws.mkdir(parents=True, exist_ok=True)
            victim = ws / "note.txt"
            victim.write_text("keep me", encoding="utf-8")
            with Store(cfg["data_dir"]) as store:
                tb = Toolbox(cfg, store)
                res = tb.execute("run_shell", {"command": "rm note.txt"}, approved=True)
                self.assertTrue(res["ok"])
                self.assertIn("已移入回收站", res["result"])
                self.assertFalse(victim.exists())
                trashed = list((ws / ".linze_trash").rglob("note.txt"))
                self.assertEqual(len(trashed), 1)
                self.assertEqual(trashed[0].read_text(encoding="utf-8"), "keep me")

    def test_run_shell_does_not_leak_muse_api_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_cfg(tmp)
            old = os.environ.get("MUSE_API_KEY")
            os.environ["MUSE_API_KEY"] = "super-secret-leak-check"
            try:
                with Store(cfg["data_dir"]) as store:
                    tb = Toolbox(cfg, store)
                    res = tb.execute("run_shell", {"command": "echo VALUE=${MUSE_API_KEY:-NONE}"}, approved=True)
                    self.assertTrue(res["ok"])
                    self.assertIn("VALUE=NONE", res["result"])
                    self.assertNotIn("super-secret-leak-check", res["result"])
            finally:
                if old is None:
                    os.environ.pop("MUSE_API_KEY", None)
                else:
                    os.environ["MUSE_API_KEY"] = old


class TestReplyLoopGuard(unittest.TestCase):
    def test_detects_chinese_sentence_loop(self):
        text = "现在开始写。\n" * 260
        trip = check_reply_loop(text)
        self.assertIsNotNone(trip)
        assert trip is not None
        self.assertFalse(trip.reasoning)
        self.assertFalse(trip.run_on)
        self.assertIn("死循环", loop_trip_message(trip))

    def test_detects_reasoning_run_on_loop(self):
        reasoning = ("mcp " * 1100) * 3
        trip = check_reply_loop("ok", reasoning=reasoning)
        self.assertIsNotNone(trip)
        assert trip is not None
        self.assertTrue(trip.reasoning)
        self.assertTrue(trip.run_on)

    def test_ignores_normal_diverse_code_and_symbols(self):
        lines = [f"item_{i} = process_value({i}, mode='alpha_{i}')" for i in range(300)]
        braces = "{\n}\n---\n" * 150
        self.assertIsNone(check_reply_loop("\n".join(lines) + "\n" + braces))

    def test_agent_aborts_looping_llm_reply(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_cfg(tmp)
            llm = ScriptedLLM([{"content": "好的我现在继续。\n" * 265, "tool_calls": []}])
            with Store(cfg["data_dir"]) as store:
                ag = Agent(cfg, store, llm)
                out = ag.chat("帮我写报告")
                self.assertIn("回复已熔断", out["reply"])


class TestDisplaySanitizeAndToolContext(unittest.TestCase):
    def test_strips_inline_binary_without_mutating_original(self):
        b64 = "A" * 2048
        original = {
            "content": [
                {"type": "text", "text": "hello"},
                {"type": "image", "data": b64, "mimeType": "image/png"},
            ],
            "details": {"size_bytes": 2048},
        }
        cleaned = sanitize_value_for_display(original)
        self.assertEqual(len(original["content"]), 2)  # original untouched!
        self.assertEqual(len(cleaned["content"]), 1)
        self.assertEqual(cleaned["details"]["size_bytes"], 2048)

        wire = sanitize_wire_tool_result(json.dumps(original))
        self.assertNotIn(b64[:128], wire)
        self.assertIn("hello", wire)

        msg = {"role": "assistant", "content": f"see data:image/png;base64,{b64}", "meta": {"raw": original}}
        smsg = sanitize_message_for_display(msg)
        self.assertNotIn(b64[:128], smsg["content"])
        self.assertIn("omitted:inline-base64", smsg["content"])
        self.assertEqual(strip_terminal_controls("\x1b[31mRED\x1b[0m\x07ok"), "REDok")

    def test_store_add_message_strips_binary_meta(self):
        with tempfile.TemporaryDirectory() as tmp:
            with Store(tmp) as store:
                b64 = "B" * 2048
                meta = {"tools": [{"tool": "read", "data": b64}], "nested": {"data": b64}}
                mid = store.add_message("assistant", "done", meta=meta)
                self.assertEqual(meta["tools"][0]["data"], b64)  # caller untouched
                row = store.messages_after(mid - 1)[0]
                self.assertEqual(row["meta"]["tools"], [])  # inline binary block dropped from list
                self.assertIn("omitted:binary", row["meta"]["nested"]["data"])  # dict field masked

    def test_tool_context_measurement_and_largest(self):
        msgs = [
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c1", "function": {"name": "read_file", "arguments": '{"path":"a.txt"}'}},
                {"id": "c2", "function": {"name": "web_search", "arguments": '{"query":"hi"}'}},
            ]},
            {"role": "tool", "tool_call_id": "c1", "content": "x" * 900},
            {"role": "tool", "tool_call_id": "c2", "content": "y" * 60},
        ]
        bd = measure_tool_context(msgs)
        self.assertEqual(bd["largest"]["tool"], "read_file")
        self.assertEqual(bd["largest"]["kind"], "result")
        self.assertEqual(bd["by_tool"][0]["tool"], "read_file")

        stored = [{"meta": {"tools": [
            {"tool": "mcp__gh__issues", "args_bytes": 20, "result_bytes": 600},
            {"tool": "remember", "args_bytes": 30, "result_bytes": 10},
        ]}}]
        sb = measure_stored_tool_usage(stored)
        self.assertEqual(sb["largest"]["tool"], "mcp__gh__issues")


class TestLLMPreemption(unittest.TestCase):
    def test_preempt_cancels_in_flight_before_delivery(self):
        reg = PreemptionRegistry()
        handle = reg.begin(1, wake_reasons=["self_reminder"])

        class SlowLLM:
            def chat(self, messages, tools=None):
                time.sleep(2.0)
                return {"content": "late", "tool_calls": []}

        def _fire():
            time.sleep(0.1)
            res = reg.preempt(1)
            assert res["result"] == "preempted"

        threading.Thread(target=_fire, daemon=True).start()
        t0 = time.monotonic()
        with self.assertRaises(Exception) as ctx:
            call_llm_preemptible(SlowLLM(), [{"role": "user", "content": "hi"}], handle=handle)
        self.assertEqual(getattr(ctx.exception, "code", ""), "LLM_PREEMPTED")
        self.assertLess(time.monotonic() - t0, 1.0)
        reg.end(handle)

        notice = build_preempted_notice(wake_reasons=["self_reminder"], discarded_summary="draft </discarded_response>")
        self.assertIn("提醒", notice)
        self.assertIn("<\\/discarded_response>", notice)

    def test_delivered_call_cannot_be_preempted(self):
        reg = PreemptionRegistry()
        handle = reg.begin(2)
        handle.mark_delivered()
        self.assertEqual(reg.preempt(2)["result"], "not-streaming")
        reg.end(handle)


class TestHooksLightweightAndMCPSearch(unittest.TestCase):
    def test_hook_system_message_isolated_from_llm_and_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_cfg(tmp)
            script = Path(tmp) / "stop_hook.py"
            script.write_text(
                'import json; print(json.dumps({"systemMessage": "\\x1b[33mSECRET_HOOK_MARKER\\x1b[0m done"}))\n',
                encoding="utf-8",
            )
            with Store(cfg["data_dir"]) as store:
                save_hooks(store, {
                    "Stop": [{"name": "notify", "command": f"{sys.executable} {script}", "timeout": 5}],
                })
                llm = ScriptedLLM([{"content": "好的", "tool_calls": []}, {"content": "收到", "tool_calls": []}])
                ag = Agent(cfg, store, llm)
                ag.chat("第一句")
                rows = store.messages_after(0, conversation_id=1)
                hook_rows = [r for r in rows if r["role"] == "hook_notice"]
                self.assertEqual(len(hook_rows), 1)
                self.assertEqual(hook_rows[0]["content"], "SECRET_HOOK_MARKER done")  # ANSI stripped
                self.assertEqual(hook_rows[0]["meta"]["title"], "Hook · Stop (notify)")

                # Second turn: model MUST NOT see hook_notice!
                ag.chat("第二句")
                sent_text = json.dumps(llm.calls[-1], ensure_ascii=False)
                self.assertNotIn("SECRET_HOOK_MARKER", sent_text)

                # Markdown export MUST NOT contain hook_notice!
                md = export_conversation_markdown(store, 1)
                self.assertNotIn("SECRET_HOOK_MARKER", md)
                self.assertIn("第一句", md)

    def test_lightweight_mode_omits_memories_and_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_cfg(tmp)
            with Store(cfg["data_dir"]) as store:
                store.add_memory("fact", "绝密记忆XYZ123", 5)
                cid = store.add_conversation("快速问答", mode="lightweight")
                llm = ScriptedLLM([{"content": "DNS 就是域名系统。", "tool_calls": []}])
                seen_tools = []
                orig_chat = llm.chat

                def wrap(messages, tools=None, **kw):
                    seen_tools.append(tools)
                    return orig_chat(messages, tools=tools, **kw)

                llm.chat = wrap
                ag = Agent(cfg, store, llm)
                out = ag.chat("什么是 DNS", conversation_id=cid)
                self.assertEqual(out["mode"], "lightweight")
                self.assertNotIn("绝密记忆XYZ123", json.dumps(llm.calls[0], ensure_ascii=False))
                self.assertIsNone(seen_tools[0])

    def test_mcp_progressive_disclosure_and_search(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _make_cfg(tmp)
            with Store(cfg["data_dir"]) as store:
                tb = Toolbox(cfg, store)
                for i in range(15):
                    tb.add(Tool(
                        f"mcp__srv{i}__action_{i}",
                        f"外部服务 {i} 操作 {'天气查询' if i == 7 else '常规'}",
                        {"type": "object", "properties": {}},
                        lambda: "ok",
                    ))
                avail = set(tb.tools.keys())
                sel = select_tool_names("帮我处理一件事", avail, mcp_direct_limit=12)
                self.assertIn("search_mcp_tools", sel)
                self.assertEqual([x for x in sel if x.startswith("mcp__")], [])

                matches = search_registered_mcp_tools(tb, "天气", limit=5)
                self.assertEqual(len(matches), 1)
                self.assertEqual(matches[0]["name"], "mcp__srv7__action_7")

                # Small MCP sets remain directly injected for backward compat
                small_avail = {"remember", "search_mcp_tools", "mcp__tiny__ping"}
                sel_small = select_tool_names("hello", small_avail, mcp_direct_limit=12)
                self.assertIn("mcp__tiny__ping", sel_small)


if __name__ == "__main__":
    unittest.main()
