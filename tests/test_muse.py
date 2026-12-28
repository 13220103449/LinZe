import json
import tempfile
import unittest
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from muse.agent import Agent, EVENT_PREFIX
from muse.config import load_config
from muse.llm import ScriptedLLM, clean_content, tool_call
from muse.proactive import Scheduler, get_companion, in_quiet_hours, save_companion
from muse.store import Store
from muse.tools import _parse_due


def make(script=None, **over):
    tmp = tempfile.mkdtemp()
    cfg = load_config(Path(tmp) / "none.json")
    cfg["data_dir"] = tmp + "/data"
    cfg["workspace_dir"] = tmp + "/ws"
    cfg.update(over)
    store = Store(cfg["data_dir"])
    llm = ScriptedLLM(script)
    return Agent(cfg, store, llm), llm


class PromptTests(unittest.TestCase):
    def test_persona_and_runtime(self):
        agent, _ = make()
        s = agent.build_system()
        self.assertIn("年下体育生男友", s)
        self.assertIn("「哥」", s)
        self.assertNotIn("{bot_name}", s)
        self.assertIn("主动陪伴：未开启", s)
        self.assertIn("第一次聊天", s)

    def test_memories_injected(self):
        agent, _ = make()
        agent.store.add_memory("persona", "哥让我别总叫他哥，偶尔叫名字阿哲", 5)
        s = agent.build_system()
        self.assertIn("阿哲", s)
        self.assertIn("最高优先级", s)

    def test_persona_override_file(self):
        agent, _ = make()
        Path(agent.cfg["data_dir"], "persona.md").write_text("自定义人设 {bot_name}", encoding="utf-8")
        self.assertIn("自定义人设 林泽", agent.build_system())

    def test_think_stripped(self):
        self.assertEqual(clean_content("<think>blah</think>哈哈哈哈"), "哈哈哈哈")


class ChatTests(unittest.TestCase):
    def test_plain_chat_persisted(self):
        agent, llm = make(["哈哈哈哈 哥你又来了"])
        r = agent.chat("我今天又没去健身")
        self.assertEqual(r["reply"], "哈哈哈哈 哥你又来了")
        msgs = agent.store.recent_messages()
        self.assertEqual([m["role"] for m in msgs], ["user", "assistant"])
        # history passed to model ends with the user's message
        self.assertEqual(llm.calls[0][-1], {"role": "user", "content": "我今天又没去健身"})

    def test_remember_tool(self):
        agent, llm = make([
            {"tool_calls": [tool_call("remember", {"category": "goal", "content": "哥计划明年写完一本小说", "importance": 5})]},
            "行，那我盯着你。",
        ])
        r = agent.chat("我打算明年写完一本小说")
        self.assertEqual(r["reply"], "行，那我盯着你。")
        mems = agent.store.list_memories()
        self.assertEqual(len(mems), 1)
        self.assertEqual(mems[0]["category"], "goal")
        # tool result fed back to model
        self.assertEqual(llm.calls[1][-1]["role"], "tool")
        self.assertIn("已记住", llm.calls[1][-1]["content"])

    def test_duplicate_memory_not_saved(self):
        agent, _ = make([
            {"tool_calls": [tool_call("remember", {"category": "fact", "content": "哥喜欢喝冰美式"})]}, "ok",
            {"tool_calls": [tool_call("remember", {"category": "fact", "content": "哥喜欢喝冰美式"})]}, "ok",
        ])
        agent.chat("a"); agent.chat("b")
        self.assertEqual(len(agent.store.list_memories()), 1)

    def test_bad_json_args_handled(self):
        agent, llm = make([
            {"tool_calls": [{"id": "x", "type": "function", "function": {"name": "remember", "arguments": "{bad"}}]},
            "嗯",
        ])
        r = agent.chat("hi")
        self.assertEqual(r["reply"], "嗯")
        self.assertIn("不是合法 JSON", llm.calls[1][-1]["content"])

    def test_unknown_tool(self):
        agent, llm = make([{"tool_calls": [tool_call("pay_money", {"amount": 9})]}, "我做不到这个"])
        r = agent.chat("帮我付钱")
        self.assertIn("没有这个工具", llm.calls[1][-1]["content"])
        self.assertEqual(r["reply"], "我做不到这个")

    def test_tool_loop_limit(self):
        agent, llm = make(lambda m, t: {"content": "", "tool_calls": [tool_call("get_current_time", {})]} if t
                          else {"content": "好了", "tool_calls": []}, max_tool_steps=3)
        r = agent.chat("帮我连续查三次")
        self.assertEqual(r["reply"], "好了")
        self.assertEqual(len(llm.calls), 4)

    def test_llm_error_reported(self):
        from muse.llm import LLMError

        def boom(m, t):
            raise LLMError("HTTP 401")
        agent, _ = make(boom)
        r = agent.chat("hi")
        self.assertIn("401", r["error"])


class ApprovalTests(unittest.TestCase):
    def test_delete_requires_approval(self):
        agent, llm = make()
        f = agent.tools.workspace / "draft.txt"
        f.write_text("x")
        llm.script = [
            {"tool_calls": [tool_call("delete_file", {"path": "draft.txt"})]},
            "要删的话你点一下允许哈。",
        ]
        r = agent.chat("把 draft.txt 删了")
        self.assertTrue(f.exists(), "must not delete before approval")
        self.assertEqual(len(r["pending"]), 1)
        self.assertIn("需要授权", llm.calls[1][-1]["content"])
        pid = r["pending"][0]["pending_id"]
        llm.script = ["删掉了。"]
        res = agent.resolve_pending(pid, True)
        self.assertFalse(f.exists())
        self.assertEqual(res["reply"], "删掉了。")
        self.assertEqual(agent.store.get_pending(pid)["status"], "approved")
        # event visible to model as system event, not as user's words
        self.assertTrue(llm.calls[-1][-1]["content"].startswith(EVENT_PREFIX))

    def test_reject(self):
        agent, llm = make()
        (agent.tools.workspace / "a.txt").write_text("x")
        llm.script = [{"tool_calls": [tool_call("delete_file", {"path": "a.txt"})]}, "点一下", "行不删"]
        pid = agent.chat("删 a.txt")["pending"][0]["pending_id"]
        agent.resolve_pending(pid, False)
        self.assertTrue((agent.tools.workspace / "a.txt").exists())
        self.assertEqual(agent.store.get_pending(pid)["status"], "rejected")
        self.assertFalse(agent.resolve_pending(pid, True)["ok"])  # can't re-resolve

    def test_write_new_vs_overwrite(self):
        agent, _ = make()
        from muse.approval import set_policy
        set_policy(agent.store, "strict")
        out = agent.tools.execute("write_file", {"path": "notes/plan.md", "content": "hi"})
        self.assertIsNone(out["pending_id"])
        self.assertTrue((agent.tools.workspace / "notes/plan.md").exists())
        out = agent.tools.execute("write_file", {"path": "notes/plan.md", "content": "new"})
        self.assertIsNotNone(out["pending_id"])
        self.assertEqual((agent.tools.workspace / "notes/plan.md").read_text(), "hi")
        out = agent.tools.execute("write_file", {"path": "notes/plan.md", "content": "+", "append": True})
        self.assertIsNone(out["pending_id"])

    def test_sandbox_escape_blocked(self):
        agent, _ = make()
        out = agent.tools.execute("read_file", {"path": "../../etc/passwd"})
        self.assertIn("只能访问工作区", out["result"])
        out = agent.tools.execute("delete_file", {"path": "/etc/hosts"}, approved=True)
        self.assertIn("只能访问工作区", out["result"])

    def test_shell_disabled_by_default(self):
        agent, _ = make()
        names = [s["function"]["name"] for s in agent.tools.schemas()]
        self.assertNotIn("run_shell", names)
        self.assertIn("没有这个工具", agent.tools.execute("run_shell", {"command": "ls"})["result"])

    def test_shell_enabled_needs_approval(self):
        agent, _ = make(allow_shell=True)
        from muse.approval import set_policy
        set_policy(agent.store, "strict")
        out = agent.tools.execute("run_shell", {"command": "echo hi"})
        self.assertIsNotNone(out["pending_id"])
        out = agent.tools.execute("run_shell", {"command": "echo hi"}, approved=True)
        self.assertIn("hi", out["result"])

    def test_slash_commands(self):
        agent, llm = make()
        agent.store.add_memory("joke", "‘三分球之王’梗")
        self.assertIn("三分球之王", agent.handle_command("/memories"))
        self.assertIsNone(agent.handle_command("你好"))
        self.assertIn("没有待授权", agent.handle_command("/pending"))


class MemoryTests(unittest.TestCase):
    def test_search_and_soft_delete(self):
        s = Store(tempfile.mkdtemp())
        a = s.add_memory("project", "哥在做个人网站，用 Next.js，目前完成了首页")
        s.add_memory("fact", "哥对花生过敏")
        self.assertEqual(s.search_memories("网站")[0]["id"], a)
        s.delete_memory(a)
        self.assertEqual(len(s.list_memories()), 1)
        s.restore_memory(a)
        self.assertEqual(len(s.list_memories()), 2)

    def test_prompt_budget(self):
        s = Store(tempfile.mkdtemp())
        for i in range(80):
            s.add_memory("fact", f"琐事 {i}", 2)
        s.add_memory("persona", "叫我哥就行", 3)
        picked = s.memories_for_prompt("", budget=30)
        self.assertLessEqual(len(picked), 31)
        self.assertTrue(any(m["category"] == "persona" for m in picked))

    def test_summary_compaction(self):
        agent, llm = make(history_messages=4)
        for i in range(30):
            agent.store.add_message("user" if i % 2 == 0 else "assistant", f"消息{i}")
        llm.script = ["我们聊了很多消息。"]
        agent._maybe_summarize(sync=True)
        summ = agent.store.get_setting("summary")
        self.assertEqual(summ["text"], "我们聊了很多消息。")
        hist = agent.history_messages()
        self.assertEqual(len(hist), 4)
        self.assertIn("我们聊了很多消息", agent.build_system())


class ProactiveTests(unittest.TestCase):
    def test_quiet_hours(self):
        self.assertTrue(in_quiet_hours(datetime(2026, 1, 1, 23, 45), "23:30", "08:30"))
        self.assertTrue(in_quiet_hours(datetime(2026, 1, 1, 7, 0), "23:30", "08:30"))
        self.assertFalse(in_quiet_hours(datetime(2026, 1, 1, 12, 0), "23:30", "08:30"))

    def test_companion_off_by_default(self):
        agent, llm = make()
        self.assertFalse(get_companion(agent.store)["enabled"])
        self.assertEqual(Scheduler(agent).tick(datetime.now().replace(hour=12, minute=40)), [])
        self.assertEqual(llm.calls, [])

    def test_companion_fires_once_and_no_double_text(self):
        agent, llm = make()
        save_companion(agent.store, {**get_companion(agent.store), "enabled": True, "times": ["12:30"],
                                     "jitter_minutes": 0, "notify_mac": False})
        agent.store.add_message("user", "早")
        agent.store._exec("UPDATE messages SET created_at='2000-01-01T08:00:00'")
        now = datetime.now().replace(hour=12, minute=35, second=0, microsecond=0)
        llm.script = ["哥，午饭吃了没，别又是外卖凑合。"]
        out = Scheduler(agent).tick(now)
        self.assertEqual(len(out), 1)
        m = agent.store.last_message()
        self.assertTrue(m["proactive"])
        # same slot again -> nothing
        self.assertEqual(Scheduler(agent).tick(now + timedelta(minutes=5)), [])
        # new slot, but last proactive unanswered -> don't double text
        save_companion(agent.store, {**get_companion(agent.store), "times": ["12:30", "13:00"], "max_per_day": 5})
        self.assertEqual(Scheduler(agent).tick(now.replace(hour=13, minute=5)), [])

    def test_companion_skip(self):
        agent, llm = make(["SKIP"])
        save_companion(agent.store, {**get_companion(agent.store), "enabled": True, "times": ["12:30"],
                                     "jitter_minutes": 0, "notify_mac": False})
        self.assertEqual(Scheduler(agent).tick(datetime.now().replace(hour=12, minute=31)), [])

    def test_companion_respects_active_chat(self):
        agent, llm = make()
        save_companion(agent.store, {**get_companion(agent.store), "enabled": True, "times": ["12:30"],
                                     "jitter_minutes": 0, "notify_mac": False})
        agent.store.add_message("user", "在吗")  # just now
        now = datetime.now()
        save_companion(agent.store, {**get_companion(agent.store), "times": [now.strftime("%H:%M")],
                                     "quiet_start": "03:00", "quiet_end": "03:01"})
        self.assertEqual(Scheduler(agent).tick(now), [])
        self.assertEqual(llm.calls, [])

    def test_reminder_fires(self):
        agent, llm = make(["哥，三点的会别忘了。"])
        out = agent.tools.execute("set_reminder", {"due_at": "+1m", "text": "三点开会"})
        self.assertIn("已设置提醒", out["result"])
        later = datetime.now() + timedelta(minutes=2)
        fired = Scheduler(agent).tick(later)
        self.assertEqual(fired[0]["reply"], "哥，三点的会别忘了。")
        self.assertEqual(agent.store.list_reminders(), [])

    def test_configure_companion_tool(self):
        agent, _ = make()
        out = agent.tools.execute("configure_companion", {"enabled": True, "times": ["21:30"], "max_per_day": 1})
        self.assertIn("已开启", out["result"])
        c = get_companion(agent.store)
        self.assertEqual(c["times"], ["21:30"])
        agent.tools.execute("configure_companion", {"enabled": False})
        self.assertTrue(get_companion(agent.store)["declined"])
        self.assertIn("别再主动提", agent.build_system())

    def test_parse_due(self):
        self.assertEqual(_parse_due("2030-05-01 09:15"), datetime(2030, 5, 1, 9, 15))
        self.assertGreater(_parse_due("+2h"), datetime.now())
        self.assertGreater(_parse_due("08:00"), datetime.now())


class ServerTests(unittest.TestCase):
    def test_http_flow(self):
        from muse.server import serve_in_thread
        agent, llm = make(["哥，来了。"])
        agent._force_ready = True
        agent.cfg["server"]["port"] = 0
        agent.cfg["server"]["access_token"] = "tok"
        httpd = serve_in_thread(agent, agent.cfg)
        port = httpd.server_address[1]
        base = f"http://127.0.0.1:{port}"

        def req(path, body=None, token="tok"):
            r = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                       headers={"X-Muse-Token": token, "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(r) as resp:
                    return resp.status, resp.read().decode()
            except urllib.error.HTTPError as e:
                return e.code, e.read().decode()
        try:
            code, html = req("/")
            self.assertEqual(code, 200)
            self.assertIn("林泽", html)
            self.assertEqual(req("/api/state", token="bad")[0], 401)
            code, body = req("/api/chat", {"text": "在吗"})
            self.assertEqual(json.loads(body)["reply"], "哥，来了。")
            st = json.loads(req("/api/state")[1])
            self.assertEqual(len(st["messages"]), 2)
            code, body = req("/api/memories/add", {"category": "goal", "content": "每周健身三次"})
            self.assertTrue(json.loads(body)["ok"])
            self.assertEqual(len(json.loads(req("/api/memories")[1])["memories"]), 1)
            c = json.loads(req("/api/companion", {"enabled": True, "times": ["20:00"]})[1])
            self.assertTrue(c["enabled"])
            self.assertIn("没有待授权", json.loads(req("/api/chat", {"text": "/pending"})[1])["reply"])
            # New Muse-style view APIs
            ov = json.loads(req("/api/overview")[1])
            self.assertIn("activity", ov)
            self.assertIn("approvals", ov)
            per = json.loads(req("/api/persona")[1])
            self.assertIn("年下体育生男友", per["persona"])
            self.assertTrue(json.loads(req("/api/persona", {"bot_name": "小陆"})[1])["ok"])
            self.assertEqual(json.loads(req("/api/state")[1])["bot_name"], "小陆")
            sr = json.loads(req("/api/search?q=" + urllib.parse.quote("健身"))[1])
            self.assertEqual(len(sr["memories"]), 1)
            goals = json.loads(req("/api/goals")[1])
            self.assertEqual(len(goals["goals"]), 1)
            files = json.loads(req("/api/files")[1])
            self.assertIn("files", files)
            lm = json.loads(req("/api/llm")[1])
            self.assertIn("presets", lm)
            self.assertNotIn("api_key", lm)  # never leaks raw key
        finally:
            httpd.shutdown()


class MmxAdapterTests(unittest.TestCase):
    def test_convert_openai_to_anthropic_messages(self):
        from muse.llm import MmxCLILLM, make_llm
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "现在几点"},
            {"role": "assistant", "content": "", "tool_calls": [tool_call("get_current_time", {}, "c1")]},
            {"role": "tool", "tool_call_id": "c1", "content": "2026-12-22 15:40"},
            {"role": "assistant", "content": "下午三点四十啦"},
        ]
        sys_prompt, conv = MmxCLILLM.convert(msgs)
        self.assertEqual(sys_prompt, "sys")
        self.assertEqual(len(conv), 4)
        self.assertEqual(conv[0]["role"], "user")
        self.assertEqual(conv[1]["content"][0]["type"], "tool_use")
        self.assertEqual(conv[2]["role"], "user")
        self.assertEqual(conv[2]["content"][0]["type"], "tool_result")
        self.assertEqual(conv[2]["content"][0]["tool_use_id"], "c1")
        llm = make_llm({"provider": "mmx", "model": "MiniMax-M2.7"})
        self.assertIsInstance(llm, MmxCLILLM)


class BotTeamTests(unittest.TestCase):
    def test_default_starbucks_seeded_and_prompt_has_roster(self):
        agent, _ = make()
        bots = agent.store.list_bots()
        self.assertEqual(len(bots), 1)
        self.assertEqual(bots[0]["name"], "星巴克")
        self.assertIn("星巴克", agent.build_system())
        self.assertIn("delegate_to_bot", agent.build_system())

    def test_linze_creates_bot_and_delegates(self):
        agent, llm = make([
            {"tool_calls": [tool_call("create_bot", {
                "name": "健身教练", "duty": "排训练计划与算热量", "keywords": "健身,训练,热量"})]},
            "已经建好健身教练了，哥。",
        ])
        r = agent.chat("帮我新建一个健身教练bot")
        self.assertIn("健身教练", r["reply"])
        b = agent.store.get_bot_by_name("健身教练")
        self.assertIsNotNone(b)
        self.assertTrue(b["unread"])

        # Now delegate to 星巴克; verify worker cannot see supervisor tools
        seen_tools = {}

        def scripted(msgs, tools):
            if msgs[0]["content"].startswith("你是「星巴克」"):
                seen_tools["worker"] = {t["function"]["name"] for t in (tools or [])}
                return {"content": "工作区暂无上周销售表，请先导出。", "tool_calls": []}
            if any(m.get("role") == "tool" for m in msgs):
                return {"content": "刚让星巴克看过了，工作区里还没有上周销售表。", "tool_calls": []}
            return {"content": "", "tool_calls": [tool_call("delegate_to_bot", {
                "bot_name": "星巴克", "task": "查看上周销售"})]}

        llm.script = scripted
        r2 = agent.chat("帮我看看上周的销售")
        self.assertIn("还没有上周销售表", r2["reply"])
        self.assertNotIn("delegate_to_bot", seen_tools["worker"])
        self.assertNotIn("create_bot", seen_tools["worker"])
        tasks = agent.store.list_bot_tasks(agent.store.get_bot_by_name("星巴克")["id"])
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["status"], "done")
        self.assertEqual(tasks[0]["source"], "linze")

    def test_direct_mention_shortcut(self):
        agent, llm = make(["收到，已汇总门店数据。"])
        r = agent.chat("@星巴克 查一下上周报损")
        self.assertIn("星巴克", r["reply"])
        self.assertEqual(r["tools"][0]["tool"], "delegate_to_bot")

    def test_bots_http_api(self):
        from muse.server import serve_in_thread
        agent, llm = make(["已完成直接派单。"])
        agent._force_ready = True
        agent.cfg["server"]["port"] = 0
        agent.cfg["server"]["access_token"] = "tok"
        httpd = serve_in_thread(agent, agent.cfg)
        base = f"http://127.0.0.1:{httpd.server_address[1]}"

        def req(path, body=None):
            r = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                       headers={"X-Muse-Token": "tok", "Content-Type": "application/json"})
            with urllib.request.urlopen(r) as resp:
                return json.loads(resp.read().decode())
        try:
            bots = req("/api/bots")["bots"]
            self.assertEqual(bots[0]["name"], "星巴克")
            added = req("/api/bots/add", {"name": "写作", "duty": "整理书稿和周报"})
            self.assertTrue(added["ok"])
            bid = added["id"]
            dr = req("/api/bots/dispatch", {"id": bid, "task": "列出提纲"})
            self.assertTrue(dr["ok"])
            self.assertEqual(len(req(f"/api/bots/tasks?bot_id={bid}")["tasks"]), 1)
            self.assertTrue(req("/api/bots/read", {"id": bid})["ok"])
            self.assertFalse(next(b for b in req("/api/bots")["bots"] if b["id"] == bid)["unread"])
            self.assertTrue(req("/api/bots/delete", {"id": bid})["ok"])
            # Test duplicate + pin ordering + portable .md team export/import
            sb = req("/api/bots")["bots"][0]
            dup = req("/api/bots/duplicate", {"id": sb["id"]})
            self.assertTrue(dup["ok"])
            req("/api/bots/update", {"id": dup["id"], "pinned": True, "provider": "deepseek", "model": "deepseek-chat"})
            ordered = req("/api/bots")["bots"]
            self.assertEqual(ordered[0]["id"], dup["id"])
            self.assertEqual(ordered[0]["model"], "deepseek-chat")
            exp = req("/api/bots/export")
            self.assertIn("muse-team-v1", exp["markdown"])
            self.assertNotIn("api_key", exp["markdown"])
            req("/api/bots/delete", {"id": dup["id"]})
            imp = req("/api/bots/import", {"markdown": exp["markdown"]})
            self.assertTrue(imp["ok"])
            self.assertEqual(len(imp["created"]), 1)
            self.assertIn("星巴克", imp["skipped"])
        finally:
            httpd.shutdown()


class SitesTests(unittest.TestCase):
    def test_create_site_and_backup(self):
        agent, _ = make()
        from muse.approval import set_policy
        set_policy(agent.store, "strict")
        # Unapproved bot call in strict mode MUST generate pending approval request
        pend = agent.tools.execute("create_site", {
            "slug": "My Demo!", "title": "测试看板", "html": "<h1>v1</h1>", "description": "demo"
        })
        self.assertIsNotNone(pend["pending_id"])
        out = agent.tools.execute("create_site", {
            "slug": "My Demo!", "title": "测试看板", "html": "<h1>v1</h1>", "description": "demo"
        }, approved=True)
        self.assertIn("/sites/my-demo/", out["result"])
        site = agent.store.get_site("my-demo")
        self.assertIsNotNone(site)
        self.assertEqual(site["status"], "local")
        # Updating overwrites with a local backup saved
        agent.tools.execute("create_site", {"slug": "my-demo", "title": "测试看板", "html": "<h1>v2</h1>"}, approved=True)
        baks = list((agent.tools.workspace / ".site_backups" / "my-demo").glob("*.html"))
        self.assertEqual(len(baks), 1)
        self.assertIn("v1", baks[0].read_text(encoding="utf-8"))

    def test_publish_requires_approval(self):
        agent, _ = make()
        agent.tools.execute("create_site", {"slug": "demo", "title": "Demo", "html": "<h1>hi</h1>"}, approved=True)
        out = agent.tools.execute("publish_site", {"slug": "demo"})
        self.assertIsNotNone(out["pending_id"])
        self.assertIn("需要授权", out["result"])

    def test_sites_http_hosting_and_api(self):
        from muse.server import serve_in_thread
        agent, _ = make()
        agent._force_ready = True
        agent.cfg["server"]["port"] = 0
        agent.cfg["server"]["access_token"] = "tok"
        httpd = serve_in_thread(agent, agent.cfg)
        base = f"http://127.0.0.1:{httpd.server_address[1]}"

        def req(path, body=None, token="tok"):
            r = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                       headers={"X-Muse-Token": token, "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(r) as resp:
                    return resp.status, resp.read().decode("utf-8", "replace")
            except urllib.error.HTTPError as e:
                return e.code, e.read().decode("utf-8", "replace")
        try:
            code, body = req("/api/sites/add", {"title": "周报站点", "slug": "weekly", "html": "<h1>Weekly OK</h1>"})
            self.assertEqual(code, 200)
            sid = json.loads(body)["sites"][0]["id"]
            # Private by default when token is set -> 401 without token
            self.assertEqual(req("/sites/weekly/", token="bad")[0], 401)
            code, html = req("/sites/weekly/")
            self.assertEqual(code, 200)
            self.assertIn("Weekly OK", html)
            # Make public -> accessible without token
            self.assertEqual(req("/api/sites/update", {"id": sid, "public_access": True})[0], 200)
            self.assertEqual(req("/sites/weekly/", token="")[0], 200)
            # Publish creates approval card
            pub = json.loads(req("/api/sites/publish", {"id": sid})[1])
            self.assertIsNotNone(pub["pending_id"])
            # Path traversal blocked
            self.assertIn(req("/sites/weekly/../../etc/passwd")[0], (403, 404))
            # Delete site
            self.assertEqual(req("/api/sites/delete", {"id": sid, "remove_files": True})[0], 200)
            self.assertEqual(json.loads(req("/api/sites")[1])["sites"], [])
        finally:
            httpd.shutdown()


class SkillsAndLifeTests(unittest.TestCase):
    def test_skill_save_list_load_and_prompt(self):
        agent, _ = make()
        out = agent.tools.execute("save_skill", {
            "slug": "sbux-weekly", "title": "星巴克周报", "description": "分析周销售与报损",
            "content": "1. 读取表\n2. 总结异常"
        })
        self.assertIn("skills/sbux-weekly/SKILL.md", out["result"])
        self.assertIn("星巴克周报", agent.tools.execute("list_skills", {})["result"])
        self.assertIn("读取表", agent.tools.execute("load_skill", {"slug": "sbux-weekly"})["result"])
        self.assertIn("sbux-weekly", agent.build_system())

    def test_life_log_and_summary(self):
        agent, _ = make()
        agent.tools.execute("log_life", {"kind": "workout", "title": "练胸", "value": 50})
        agent.tools.execute("log_life", {"kind": "sleep", "title": "昨晚睡眠", "value": 6.5})
        agent.tools.execute("log_life", {"kind": "expense", "title": "午饭", "value": 35})
        s = agent.tools.execute("life_summary", {"days": 7})["result"]
        self.assertIn("运动：1 次（共 50 分钟）", s)
        self.assertIn("平均睡眠：6.5 小时", s)
        self.assertIn("35 元", s)

    def test_private_local_blocks_cloud_fallback(self):
        agent, _ = make(["should not run on cloud"])
        bid = agent.store.add_bot("财务", "处理个人账单", private_local=True)
        res = agent.run_worker_bot(bid, "帮我分析本月账单")
        self.assertFalse(res["ok"])
        self.assertIn("私密模式", res["error"])

    def test_skills_and_life_http_api(self):
        from muse.server import serve_in_thread
        agent, _ = make()
        agent._force_ready = True
        agent.cfg["server"]["port"] = 0
        agent.cfg["server"]["access_token"] = "tok"
        httpd = serve_in_thread(agent, agent.cfg)
        base = f"http://127.0.0.1:{httpd.server_address[1]}"

        def req(path, body=None):
            r = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                       headers={"X-Muse-Token": "tok", "Content-Type": "application/json"})
            with urllib.request.urlopen(r) as resp:
                return json.loads(resp.read().decode())
        try:
            self.assertTrue(req("/api/skills/save", {"slug": "demo", "title": "Demo Skill", "content": "step 1"})["ok"])
            self.assertEqual(len(req("/api/skills")["skills"]), 1)
            self.assertTrue(req("/api/skills/delete", {"slug": "demo"})["ok"])
            self.assertEqual(len(req("/api/skills")["skills"]), 0)
            added = req("/api/life/add", {"kind": "workout", "title": "跑步", "value": 40, "unit": "分钟"})
            self.assertTrue(added["ok"])
            self.assertEqual(added["summary"]["workout_count"], 1)
            self.assertTrue(req("/api/life/delete", {"id": added["id"]})["ok"])
            self.assertEqual(req("/api/life")["summary"]["workout_count"], 0)
            # CSV bill import (with preamble header + income row + duplicate check)
            csv_data = (
                "账单导出时间,2026-12-22\n"
                "交易时间,交易对方,商品,收/支,金额(元),备注\n"
                "2026-12-21 12:30:00,美团,午饭外卖,支出,35.50,外卖\n"
                "2026-12-21 15:00:00,公司,报销,收入,200.00,\n"
            )
            imp = req("/api/life/import_csv", {"csv": csv_data})
            self.assertEqual(imp["imported"], 1)
            self.assertEqual(imp["skipped"], 1)
            imp2 = req("/api/life/import_csv", {"csv": csv_data})
            self.assertEqual(imp2["imported"], 0)
            # Bot tools endpoint never exposes supervisor tools
            tools = {t["name"] for t in req("/api/bots/tools")["tools"]}
            self.assertIn("log_life", tools)
            self.assertNotIn("delegate_to_bot", tools)
            self.assertNotIn("create_bot", tools)
            # Reminders add / list / cancel
            ra = req("/api/reminders/add", {"due_at": "+2h", "text": "喝水"})
            self.assertTrue(ra["ok"])
            self.assertEqual(len(req("/api/reminders")["reminders"]), 1)
            self.assertTrue(req("/api/reminders/cancel", {"id": ra["id"]})["ok"])
            self.assertEqual(len(req("/api/reminders")["reminders"]), 0)
            # Site backups + rollback
            req("/api/sites/add", {"title": "V1", "slug": "rb-test", "html": "<h1>v1</h1>"})
            req("/api/sites/add", {"title": "V2", "slug": "rb-test", "html": "<h1>v2</h1>"})
            baks = req("/api/sites/backups?slug=rb-test")["backups"]
            self.assertEqual(len(baks), 1)
            self.assertTrue(req("/api/sites/rollback", {"slug": "rb-test", "file": baks[0]["file"]})["ok"])
            with urllib.request.urlopen(urllib.request.Request(base + "/sites/rb-test/", headers={"X-Muse-Token": "tok"})) as resp:
                self.assertIn("v1", resp.read().decode())
        finally:
            httpd.shutdown()


class LinZeV1PortsTests(unittest.TestCase):
    def test_conversations_uploads_next_steps_briefing_usage_snapshot(self):
        import base64
        from muse.server import serve_in_thread

        agent, _ = make(["收到，第一条会话", "收到，第二条会话"])
        agent._force_ready = True
        agent.cfg["server"]["port"] = 0
        agent.cfg["server"]["access_token"] = "tok"
        httpd = serve_in_thread(agent, agent.cfg)
        base = f"http://127.0.0.1:{httpd.server_address[1]}"

        def req(path, body=None):
            r = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                       headers={"X-Muse-Token": "tok", "Content-Type": "application/json"})
            with urllib.request.urlopen(r) as resp:
                return json.loads(resp.read().decode())
        try:
            # 1) Multi-conversation isolation
            c2 = req("/api/conversations/add", {"title": "星巴克周报"})["id"]
            req("/api/chat", {"text": "主聊天内容", "conversation_id": 1})
            req("/api/chat", {"text": "二号会话内容", "conversation_id": c2})
            self.assertEqual(len(req("/api/state?cid=1")["messages"]), 2)
            self.assertEqual(len(req(f"/api/state?cid={c2}")["messages"]), 2)
            self.assertFalse(req("/api/conversations/delete", {"id": 1})["ok"])  # main chat protected
            self.assertTrue(req("/api/conversations/delete", {"id": c2})["ok"])
            # 2) Attachment upload
            up = req("/api/upload", {"name": "../report.csv", "content_b64": base64.b64encode(b"a,b\n1,2").decode()})
            self.assertTrue(up["ok"])
            self.assertTrue(up["path"].startswith("uploads/"))
            # 3) "我有 5 分钟" next steps
            s5 = req("/api/next_steps/add", {"text": "写开头第一句", "est_minutes": 5})["id"]
            req("/api/next_steps/add", {"text": "整理完整季报", "est_minutes": 45})
            self.assertEqual(len(req("/api/next_steps?max_minutes=5")["steps"]), 1)
            self.assertTrue(req("/api/next_steps/done", {"id": s5, "done": True})["ok"])
            self.assertEqual(len(req("/api/next_steps?max_minutes=5")["steps"]), 0)
            # 4) Daily briefing
            bf = req("/api/briefing")
            self.assertIn("life_7d", bf)
            self.assertIn("reminders_today", bf)
            # 5) Usage tracking recorded our two chat calls
            us = req("/api/usage?days=7")
            self.assertGreaterEqual(us["total_calls"], 2)
            # 6) Snapshot create & restore
            snap = req("/api/snapshots/create", {})
            self.assertTrue(snap["ok"])
            self.assertEqual(len(req("/api/snapshots")["snapshots"]), 1)
            # 7) TTS config endpoint
            tc = req("/api/tts/config")
            self.assertIn("voices", tc)
            self.assertTrue(req("/api/tts/config", {"voice": "male-qn-daxuesheng", "speed": 1.05})["ok"])
            # Add a memory after snapshot, then restore and confirm it disappears
            req("/api/memories/add", {"category": "fact", "content": "临时记忆"})
            self.assertEqual(len(req("/api/memories")["memories"]), 1)
            self.assertTrue(req("/api/snapshots/restore", {"file": snap["file"]})["ok"])
            self.assertEqual(len(req("/api/memories")["memories"]), 0)
        finally:
            httpd.shutdown()


if __name__ == "__main__":
    unittest.main()
