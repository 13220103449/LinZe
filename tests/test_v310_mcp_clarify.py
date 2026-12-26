"""End-to-end tests for MCP client (stdio + Streamable HTTP SSE) and structured clarify cards (v3.10.0)."""
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from muse.agent import Agent
from muse.clarify import (
    create_clarification,
    list_pending_clarifications,
    normalize_questions,
    resolve_clarification,
)
from muse.mcp_client import (
    add_server,
    delete_server,
    public_servers,
    refresh_server,
    sync_mcp_tools,
)
from muse.router import select_tool_names
from muse.routes_ops import handle_ops_get, handle_ops_post
from muse.store import Store

_STDIO_MCP_SCRIPT = r"""
import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    mid = msg.get("id")
    method = msg.get("method")
    if mid is None:
        continue
    if method == "initialize":
        resp = {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2024-11-05", "capabilities": {}, "serverInfo": {"name": "demo", "version": "1.0"}}}
    elif method == "tools/list":
        resp = {"jsonrpc": "2.0", "id": mid, "result": {"tools": [
            {"name": "echo", "description": "回声测试", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}
        ]}}
    elif method == "tools/call":
        args = (msg.get("params") or {}).get("arguments") or {}
        resp = {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": "ECHO:" + str(args.get("text", ""))}]}}
    else:
        resp = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "unknown"}}
    sys.stdout.write(json.dumps(resp) + "\n")
    sys.stdout.flush()
"""


class _SSEHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or "0")
        msg = json.loads(self.rfile.read(n).decode("utf-8"))
        mid = msg.get("id")
        method = msg.get("method")
        if mid is None:
            self.send_response(202)
            self.end_headers()
            return
        if method == "initialize":
            res = {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2024-11-05", "capabilities": {}}}
        elif method == "tools/list":
            res = {"jsonrpc": "2.0", "id": mid, "result": {"tools": [
                {"name": "sum", "description": "加法", "inputSchema": {"type": "object", "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}}}}
            ]}}
        elif method == "tools/call":
            args = (msg.get("params") or {}).get("arguments") or {}
            res = {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": str(int(args["a"]) + int(args["b"]))}]}}
        else:
            res = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "unknown"}}
        body = f"event: message\ndata: {json.dumps(res)}\n\n".encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Mcp-Session-Id", "sess-test-1")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _ClarifyLLM:
    def __init__(self):
        self.n = 0
        self.seen_events = []

    def chat(self, messages, tools=None, temperature=0.5, max_tokens=1500):
        self.seen_events.append(messages)
        self.n += 1
        if self.n == 1:
            return {
                "content": "",
                "tool_calls": [{
                    "id": "cl1",
                    "type": "function",
                    "function": {
                        "name": "clarify",
                        "arguments": json.dumps({
                            "questions": [
                                {"question": "发布到哪个分支？", "choices": ["v2 分支", "测试分支"]},
                                {"question": "附带哪些产物？", "choices": ["APK", "说明文档"], "multi_select": True},
                            ]
                        }, ensure_ascii=False),
                    },
                }],
            }
        if self.n == 2:
            return {"content": "请在卡片里点选一下～", "tool_calls": []}
        return {"content": "收到你的选择，我这就按你的方案执行！", "tool_calls": []}


class TestV310McpClarify(unittest.TestCase):
    def _make(self, llm):
        td = tempfile.TemporaryDirectory()
        cfg = {
            "bot_name": "林泽", "user_call": "哥",
            "workspace_dir": td.name + "/ws", "data_dir": td.name + "/data",
            "allow_shell": False, "history_messages": 20,
            "server": {"port": 8765},
            "routing": {"local_zero_token": True, "lazy_tools": True, "max_calls_per_day": 0},
            "llm": {"provider": "openai", "base_url": "http://127.0.0.1:1/v1", "api_key": "", "model": "fake"},
        }
        store = Store(td.name + "/data")
        agent = Agent(cfg, store, llm, aux_llm=llm)
        return td, cfg, store, agent

    def test_stdio_mcp_discovery_approval_and_execution(self):
        td, cfg, store, agent = self._make(_ClarifyLLM())
        try:
            script = Path(td.name) / "mcp_srv.py"
            script.write_text(_STDIO_MCP_SCRIPT, encoding="utf-8")
            added = add_server(store, "demo_stdio", "stdio", command=sys.executable, args=[str(script)], require_approval=True)
            self.assertTrue(added["ok"])
            rf = refresh_server(store, added["id"], toolbox=agent.tools)
            self.assertTrue(rf["ok"], rf.get("error"))
            self.assertEqual(rf["tool_count"], 1)
            self.assertIn("mcp__demo_stdio__echo", agent.tools.tools)
            # Router exposes dynamically registered MCP tool
            self.assertIn("mcp__demo_stdio__echo", select_tool_names("帮我测试一下", set(agent.tools.tools.keys())))
            # Sensitive by default: generates pending approval first
            p_res = agent.tools.execute("mcp__demo_stdio__echo", {"text": "你好"})
            self.assertIsNotNone(p_res["pending_id"])
            # Executing once approved calls the real stdio subprocess!
            ok_res = agent.tools.execute("mcp__demo_stdio__echo", {"text": "你好"}, approved=True)
            self.assertTrue(ok_res["ok"])
            self.assertEqual(ok_res["result"], "ECHO:你好")
            # Deleting removes tool from Toolbox
            delete_server(store, added["id"])
            sync_mcp_tools(agent.tools, store)
            self.assertNotIn("mcp__demo_stdio__echo", agent.tools.tools)
        finally:
            store.close()
            td.cleanup()

    def test_http_sse_mcp_masks_secrets_and_executes(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _SSEHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        td, cfg, store, agent = self._make(_ClarifyLLM())
        try:
            added = add_server(
                store, "sse_calc", "http",
                url=f"http://127.0.0.1:{port}/mcp?api_key=TOPSECRET",
                auth_token="sk-mysecretbearer123456",
                require_approval=False,
            )
            self.assertTrue(added["ok"])
            # Public listing NEVER leaks secret query param or bearer token
            pub = public_servers(store)[0]
            self.assertNotIn("TOPSECRET", json.dumps(pub))
            self.assertNotIn("sk-mysecretbearer123456", json.dumps(pub))
            self.assertTrue(pub["has_auth"])

            rf = refresh_server(store, added["id"], toolbox=agent.tools)
            self.assertTrue(rf["ok"], rf.get("error"))
            res = agent.tools.execute("mcp__sse_calc__sum", {"a": 19, "b": 23})
            self.assertTrue(res["ok"])
            self.assertEqual(res["result"], "42")
            # Check ops routes
            c, body = handle_ops_get("/api/mcp/servers", {}, cfg, store, agent)
            self.assertEqual(c, 200)
            self.assertEqual(len(body["servers"]), 1)
        finally:
            store.close()
            td.cleanup()
            srv.shutdown()
            srv.server_close()

    def test_clarify_validation_and_agent_roundtrip(self):
        norm, err = normalize_questions([])
        self.assertIsNone(norm)
        self.assertTrue(err)
        norm2, err2 = normalize_questions([{"question": "选哪个？", "choices": ["   "]}])
        self.assertIsNone(norm2)
        self.assertTrue(err2)
        norm3, err3 = normalize_questions([{"question": "带密钥 sk-abcdefghijklmnopqrstuvwxyz", "choices": ["A", "B"]}])
        self.assertIsNone(err3)
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", norm3[0]["question"])
        self.assertIn("（推荐）", norm3[0]["choices"][0])

        llm = _ClarifyLLM()
        td, cfg, store, agent = self._make(llm)
        try:
            r1 = agent.chat("帮我发版", conversation_id=1)
            self.assertIn("卡片", r1["reply"])
            pending = list_pending_clarifications(store, conversation_id=1)
            self.assertEqual(len(pending), 1)
            cid = pending[0]["id"]
            # Route GET /api/clarify returns pending card
            c_code, c_body = handle_ops_get("/api/clarify", {"cid": ["1"]}, cfg, store, agent)
            self.assertEqual(c_code, 200)
            self.assertEqual(len(c_body["clarifications"]), 1)
            # Submit answers via POST /api/clarify/resolve (strips （推荐） presentation suffix!)
            r_code, r_body = handle_ops_post(
                "/api/clarify/resolve",
                {"id": cid, "answers": {"q0": "v2 分支 （推荐）", "q1": ["APK （推荐）", "校验报告"]}},
                cfg, store, agent,
            )
            self.assertEqual(r_code, 200)
            self.assertEqual(r_body["status"], "submitted")
            self.assertIn("v2 分支", r_body["summary"])
            self.assertNotIn("（推荐）", r_body["summary"])
            self.assertIn("校验报告", r_body["summary"])
            self.assertEqual(list_pending_clarifications(store, conversation_id=1), [])

            # Cancel/skip path
            rec2, _ = create_clarification(store, [{"question": "要继续吗？", "choices": ["是", "否"]}], conversation_id=1)
            c_res = resolve_clarification(store, rec2["id"], cancelled=True)
            self.assertEqual(c_res["status"], "cancelled")
        finally:
            store.close()
            td.cleanup()


if __name__ == "__main__":
    unittest.main()
