import json
import tempfile
import unittest
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from muse.agent import Agent
from muse.assets import add_asset, audit_assets
from muse.config import load_config
from muse.echo_api import add_book, add_highlight, anti_spoiler_recap, update_book_progress
from muse.ext_tools import detect_external_ais, run_roundtable
from muse.journal import add_note, generate_nightly_reflection, list_notes
from muse.llm import ScriptedLLM
from muse.router import check_daily_budget, local_reply, select_tool_names
from muse.server import serve_in_thread
from muse.store import Store


def make_agent(script=None):
    tmp = tempfile.mkdtemp()
    cfg = load_config(Path(tmp) / "none.json")
    cfg["data_dir"] = tmp + "/data"
    cfg["workspace_dir"] = tmp + "/ws"
    return Agent(cfg, Store(cfg["data_dir"]), ScriptedLLM(script))


class RouterTests(unittest.TestCase):
    def test_zero_token_rules(self):
        ag = make_agent(["should NOT be called"])
        r1 = ag.chat("现在几点了")
        self.assertEqual(r1.get("tier"), "local-0token")
        self.assertEqual(len(ag.llm.calls), 0)
        r2 = ag.chat("记住 冰美式=每天一杯")
        self.assertIn("记下了", r2["reply"])
        r3 = ag.chat("回忆 冰美式")
        self.assertIn("每天一杯", r3["reply"])
        self.assertEqual(len(ag.llm.calls), 0)
        self.assertIn("今日简报", ag.chat("今日简报")["reply"])

    def test_lazy_tool_wakeup(self):
        avail = {"remember", "search_memory", "get_current_time", "list_bots", "create_bot",
                 "delegate_to_bot", "web_search", "add_asset", "audit_assets", "book_recap", "create_site"}
        small = select_tool_names("哥今天好累", avail)
        self.assertNotIn("audit_assets", small)
        self.assertNotIn("book_recap", small)
        assets_sel = select_tool_names("看看我的服务器和域名什么时候续费", avail)
        self.assertIn("audit_assets", assets_sel)
        echo_sel = select_tool_names("帮我回顾这本书，别剧透", avail)
        self.assertIn("book_recap", echo_sel)

    def test_daily_budget_circuit_breaker(self):
        ag = make_agent(["hi"])
        ag.cfg["routing"]["max_calls_per_day"] = 1
        ag.store.log_llm_usage("linze", "mmx", "MiniMax-M2.7", 100, True)
        ok, msg = check_daily_budget(ag.store, ag.cfg)
        self.assertFalse(ok)
        self.assertIn("预算上限", msg)
        r = ag.chat("聊个复杂的长话题吧")
        self.assertIn("预算上限", r["reply"])
        self.assertEqual(len(ag.llm.calls), 0)


class JournalAssetsEchoTests(unittest.TestCase):
    def test_natural_notes_preserve_raw_and_reflection(self):
        ag = make_agent()
        nid = add_note(ag.store, "idea", "书稿灵感", "原话一字不差留着 2046 年再看", summary="摘要")
        self.assertEqual(list_notes(ag.store)[0]["id"], nid)
        self.assertIn("一字不差", list_notes(ag.store)[0]["raw_text"])
        ag.store.add_message("user", "今天忙完了")
        ref = generate_nightly_reflection(ag.store)
        self.assertIn("夜间复盘", ref["title"])
        self.assertIn("今天一共聊了 1 轮", ref["content"])

    def test_assets_audit_cost_expiring_overlap(self):
        ag = make_agent()
        soon = (datetime.now() + timedelta(days=10)).strftime("%Y-%m-%d")
        add_asset(ag.store, "server", "海外机 cache01", cost_monthly=35, renews_at=soon)
        add_asset(ag.store, "subscription", "AI 会员 A", cost_monthly=140)
        add_asset(ag.store, "subscription", "AI 会员 B", cost_monthly=140)
        aud = audit_assets(ag.store)
        self.assertEqual(aud["monthly_total"], 315.0)
        self.assertEqual(aud["yearly_total"], 3780.0)
        self.assertEqual(len(aud["expiring_soon"]), 1)
        self.assertEqual(len(aud["overlaps"]), 1)

    def test_echo_anti_spoiler_recap(self):
        ag = make_agent()
        bid = add_book(ag.store, "三体", "刘慈欣", progress=40)
        add_highlight(ag.store, bid, "给岁月以文明", progress=25, note="震撼")
        add_highlight(ag.store, bid, "后期剧透句子", progress=85)
        rec = anti_spoiler_recap(ag.store, bid)
        self.assertEqual(len(rec["highlights"]), 1)
        self.assertEqual(rec["highlights"][0]["quote"], "给岁月以文明")
        update_book_progress(ag.store, bid, 100)
        self.assertEqual(len(anti_spoiler_recap(ag.store, bid)["highlights"]), 2)

    def test_external_clis_and_roundtable(self):
        clis = detect_external_ais()
        self.assertTrue(any(c["name"] == "mmx" for c in clis))
        ag = make_agent(["观点一", "观点二", "观点三"])
        rt = run_roundtable(ag, "要不要换服务器")
        self.assertEqual(len(rt["perspectives"]), 3)


class V2EndpointsTests(unittest.TestCase):
    def test_all_new_endpoints(self):
        ag = make_agent(["试发消息来了", "观点A", "观点B", "观点C"])
        ag._force_ready = True
        ag.cfg["server"]["port"] = 0
        ag.cfg["server"]["access_token"] = "tok"
        httpd = serve_in_thread(ag, ag.cfg)
        base = f"http://127.0.0.1:{httpd.server_address[1]}"

        def req(path, body=None):
            r = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                       headers={"X-Muse-Token": "tok", "Content-Type": "application/json"})
            with urllib.request.urlopen(r) as resp:
                return json.loads(resp.read().decode())
        try:
            self.assertTrue(req("/api/notes/add", {"kind": "idea", "title": "测试", "raw_text": "原话"})["ok"])
            self.assertEqual(len(req("/api/notes")["notes"]), 1)
            self.assertTrue(req("/api/moments/reflect", {})["ok"])
            self.assertEqual(len(req("/api/moments")["moments"]), 1)
            self.assertTrue(req("/api/assets/add", {"kind": "domain", "name": "dhmip.cn", "cost_monthly": 10})["ok"])
            self.assertEqual(req("/api/assets")["audit"]["monthly_total"], 10.0)
            b = req("/api/echo/books/add", {"title": "百年孤独", "progress": 30})
            self.assertTrue(b["ok"])
            req("/api/echo/highlight", {"book_id": b["id"], "quote": "多年以后", "progress": 10})
            self.assertEqual(len(req(f"/api/echo/recap?book_id={b['id']}")["highlights"]), 1)
            self.assertTrue(req("/api/routing", {"max_calls_per_day": 50})["ok"])
            self.assertEqual(req("/api/routing")["max_calls_per_day"], 50)
            self.assertIn("clis", req("/api/external_ais"))
            self.assertTrue(req("/api/companion/test", {})["ok"])
            self.assertEqual(len(req("/api/roundtable", {"topic": "测试圆桌"})["perspectives"]), 3)
            # CDN Node Mesh: /api/ping + live probe + capability routing + failover
            with urllib.request.urlopen(base + "/api/ping") as resp:
                self.assertTrue(json.loads(resp.read().decode())["ok"])
            self.assertEqual(len(req("/api/nodes")["nodes"]), 1)
            gpu = req("/api/nodes/add", {"name": "Windows GPU", "url": base, "region": "lan",
                                         "capabilities": "chat,gpu,ollama"})
            dead = req("/api/nodes/add", {"name": "Offline Overseas", "url": "http://127.0.0.1:1",
                                          "region": "overseas", "capabilities": "overseas"})
            req("/api/nodes/probe", {"id": gpu["id"]})
            req("/api/nodes/probe", {"id": dead["id"]})
            best_gpu = req("/api/nodes/best?cap=gpu")
            self.assertTrue(best_gpu["matched_capability"])
            self.assertEqual(best_gpu["best"]["id"], gpu["id"])
            best_ov = req("/api/nodes/best?cap=overseas")
            self.assertFalse(best_ov["matched_capability"])  # offline -> graceful fallback
            self.assertTrue(req("/api/nodes/delete", {"id": dead["id"]})["ok"])
            # Hermes-style Self-Evolution: lessons, static eval, secret block, auto-propose, approve, rollback
            l1 = req("/api/evolve/lesson", {"domain": "starbucks", "mistake": "编造销售数字", "fix": "先查工作区报表"})
            self.assertTrue(l1["ok"])
            # Prompt injection check
            self.assertIn("编造销售数字", ag.build_system())
            # Secret leak must be rejected by static safety gate
            from muse.evolve import approve_draft, evaluate_skill_draft, propose_skill_draft, rollback_draft
            sc, note, ok = evaluate_skill_draft("bad-skill", "Bad", "use key ghp_1234567890abcdef12345")
            self.assertFalse(ok)
            self.assertEqual(sc, 0)
            # Pre-seed an existing skill so we can verify atomic backup + exact rollback
            sfile = ag.tools.workspace / "skills" / "lessons-starbucks" / "SKILL.md"
            sfile.parent.mkdir(parents=True, exist_ok=True)
            sfile.write_text("# OLD SKILL", encoding="utf-8")
            # Auto-propose from real DB lessons
            prop = req("/api/evolve/propose", {})
            self.assertGreaterEqual(prop["created"], 1)
            did = prop["drafts"][0]["id"]
            app = req("/api/evolve/draft/approve", {"id": did})
            self.assertTrue(app["ok"])
            self.assertIn("编造销售数字", sfile.read_text(encoding="utf-8"))
            rb = req("/api/evolve/draft/rollback", {"id": did})
            self.assertTrue(rb["ok"])
            self.assertEqual(sfile.read_text(encoding="utf-8"), "# OLD SKILL")
            # SSE real-time push endpoint
            with urllib.request.urlopen(urllib.request.Request(
                    base + "/api/events?after=0&cid=1&max_loops=1", headers={"X-Muse-Token": "tok"}), timeout=5) as resp:
                self.assertIn("text/event-stream", resp.headers.get("Content-Type", ""))
                sse_lines = resp.readline().decode("utf-8") + resp.readline().decode("utf-8")
                self.assertIn("event: update", sse_lines)
                self.assertIn("data: {", sse_lines)
            # Automatic daily backup + rotation
            from muse.backup import maybe_daily_backup, rotate_snapshots
            snap = maybe_daily_backup(ag.store, ag.cfg, ag.tools.workspace)
            self.assertIsNotNone(snap)
            self.assertIsNone(maybe_daily_backup(ag.store, ag.cfg, ag.tools.workspace))  # once per day
            self.assertEqual(rotate_snapshots(ag.cfg["data_dir"], keep=0), 1)
            # Handover HTTP endpoints
            ho_scan = req("/api/handover/scan", {})
            self.assertTrue(ho_scan["ok"])
            self.assertIsInstance(ho_scan["handovers"], list)
            ho_get = req("/api/handover")
            self.assertIn("handovers", ho_get)
            if ho_get["handovers"]:
                aid = ho_get["handovers"][0]["agent_id"]
                self.assertTrue(req("/api/handover/status", {"agent_id": aid, "status": "shadowing"})["ok"])
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    req("/api/handover/status", {"agent_id": aid, "status": "invalid"})
                self.assertEqual(ctx.exception.code, 400)
            # Importer HTTP endpoints (ChatGPT, generic JSON, Markdown)
            cgpt = json.dumps([{
                "title": "星巴克周报自动化",
                "create_time": 1730000000,
                "mapping": {
                    "n1": {"message": {"author": {"role": "user"}, "content": {"parts": ["帮我整理上周销售报表"]}}},
                    "n2": {"message": {"author": {"role": "assistant"}, "content": {"parts": ["好的"]}}},
                },
            }], ensure_ascii=False)
            prev = req("/api/import/preview", {"content": cgpt, "filename": "conversations.json"})
            self.assertEqual(prev["format"], "chatgpt")
            self.assertEqual(prev["total_conversations"], 1)
            self.assertEqual(prev["total_messages"], 2)
            comm = req("/api/import/commit", {"content": cgpt, "filename": "conversations.json", "save_memories": True})
            self.assertTrue(comm["ok"])
            self.assertEqual(comm["notes_added"], 1)
            self.assertEqual(comm["memories_added"], 1)
            # Deduplication on re-import of memory
            comm2 = req("/api/import/commit", {"content": cgpt, "filename": "conversations.json", "save_memories": True})
            self.assertEqual(comm2["memories_added"], 0)
            # Markdown import
            md = "# 健身计划\n每周四练，胸背腿肩。"
            md_prev = req("/api/import/preview", {"content": md, "filename": "plan.md"})
            self.assertEqual(md_prev["format"], "markdown")
            self.assertEqual(md_prev["total_conversations"], 1)
        finally:
            httpd.shutdown()


class HandoverAndImporterTests(unittest.TestCase):
    def test_safe_scan_skips_secrets_and_counts_docs(self):
        from muse.handover import safe_scan_dirs
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "SKILL.md").write_text("# demo skill", encoding="utf-8")
            (root / "SOUL.md").write_text("# persona", encoding="utf-8")
            (root / "notes.txt").write_text("hello", encoding="utf-8")
            (root / ".env").write_text("SECRET=123", encoding="utf-8")
            (root / "github_token.txt").write_text("ghp_should_never_be_read", encoding="utf-8")
            (root / "id_rsa").write_text("PRIVATE", encoding="utf-8")
            rep = safe_scan_dirs([str(root)])
            self.assertEqual(rep["skill_files"], ["SKILL.md"])
            self.assertEqual(rep["doc_files"], ["SOUL.md"])
            self.assertEqual(rep["files_scanned"], 3)
            self.assertEqual(rep["sensitive_skipped"], 3)
            self.assertNotIn("ghp_should_never_be_read", json.dumps(rep))
            self.assertNotIn(".env", json.dumps(rep["top_entries"]))
            self.assertNotIn("github_token.txt", json.dumps(rep["top_entries"]))

    def test_scan_and_status_lifecycle(self):
        from unittest.mock import patch
        from muse.handover import list_handovers, scan_and_register, set_handover_status
        with tempfile.TemporaryDirectory() as td:
            st = Store(Path(td) / "t.db")
            fake = [{"agent_id": "openclaw", "agent_name": "OpenClaw", "bin_path": "/bin/oc", "found_dirs": [td]}]
            with patch("muse.handover.detect_existing_agents", return_value=fake):
                rows = scan_and_register(st)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["status"], "detected")
            self.assertTrue(set_handover_status(st, "openclaw", "shadowing"))
            self.assertEqual(list_handovers(st)[0]["status"], "shadowing")
            self.assertTrue(set_handover_status(st, "openclaw", "ready"))
            self.assertTrue(set_handover_status(st, "openclaw", "taken_over"))
            self.assertFalse(set_handover_status(st, "openclaw", "bogus"))

    def test_handover_digest_reads_skills_and_redacts(self):
        from unittest.mock import patch
        from muse.handover import run_handover_digest, scan_and_register
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sk = root / "skills" / "sbux-report"
            sk.mkdir(parents=True)
            (sk / "SKILL.md").write_text(
                "---\nname: sbux-report\ndescription: 星巴克报表自动化\n---\n# 报表\ntoken=sk-SHOULD_BE_REDACTED_123456\n",
                encoding="utf-8",
            )
            (root / "SOUL.md").write_text("# 人设\n我是旧管家，负责盯邮件和日报。", encoding="utf-8")
            st = Store(root / "h.db")
            fake = [{"agent_id": "opencode", "agent_name": "OpenCode", "bin_path": "/bin/oc", "found_dirs": [str(root)]}]
            with patch("muse.handover.detect_existing_agents", return_value=fake):
                scan_and_register(st)
            res = run_handover_digest(st, "opencode")
            self.assertTrue(res["ok"])
            self.assertEqual(res["skills_count"], 1)
            self.assertEqual(res["docs_count"], 1)
            dump = json.dumps(res["handovers"], ensure_ascii=False)
            self.assertIn("sbux-report", dump)
            self.assertNotIn("sk-SHOULD_BE_REDACTED_123456", dump)
            mems = st.list_memories()
            self.assertTrue(any("sbux-report" in m["content"] for m in mems))
            # Assign handover to a brand new bot and verify inheritance
            from muse.handover import assign_handover_to_bot
            ab = assign_handover_to_bot(st, "opencode", bot_id=None, new_bot_name="OpenCode 专员")
            self.assertTrue(ab["ok"])
            self.assertEqual(ab["bot_name"], "OpenCode 专员")
            b = st.get_bot(ab["bot_id"])
            self.assertIn("sbux-report", b["system_prompt"])
            self.assertIn("sbux-report", b["keywords"])

    def test_auto_assign_handover_and_import(self):
        from unittest.mock import patch
        from muse.handover import auto_assign_handover, scan_and_register
        from muse.importer import commit_import
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sk = root / "skills" / "sbux-report"
            sk.mkdir(parents=True)
            (sk / "SKILL.md").write_text("---\nname: sbux-report\ndescription: 星巴克报表\n---\n", encoding="utf-8")
            st = Store(root / "aa.db")
            sbux = next(b for b in st.list_bots() if b["name"] == "星巴克")
            sbux_id = sbux["id"]
            st.update_bot(sbux_id, keywords="星巴克,报表,sbux")
            fake = [{"agent_id": "oc2", "agent_name": "HelperAgent", "bin_path": "", "found_dirs": [str(root)]}]
            with patch("muse.handover.detect_existing_agents", return_value=fake):
                scan_and_register(st)
            res = auto_assign_handover(st, "oc2")
            self.assertTrue(res["ok"])
            self.assertEqual(res["bot_id"], sbux_id)  # matched existing 星巴克 bot automatically!
            # Auto-assign ChatGPT import mentioning 星巴克报表 -> same 星巴克 bot
            cgpt = json.dumps([{"title": "星巴克周报", "mapping": {"n1": {"message": {"author": {"role": "user"}, "content": {"parts": ["整理星巴克报表"]}}}}}], ensure_ascii=False)
            ir = commit_import(st, cgpt, "conversations.json", save_memories=True, auto_assign=True)
            self.assertEqual(ir["assigned_bot"]["id"], sbux_id)

    def test_generic_json_import(self):
        from muse.importer import preview_import
        raw = json.dumps([{"role": "user", "content": "我想学游泳"}, {"role": "assistant", "content": "好呀"}])
        p = preview_import(raw, "doubao.json")
        self.assertEqual(p["format"], "json")
        self.assertEqual(p["total_conversations"], 1)
        self.assertEqual(p["total_messages"], 2)

    def test_chatgpt_zip_import(self):
        import io, zipfile
        from muse.importer import commit_import_zip, preview_import_zip
        conv = json.dumps([{
            "title": "林泽设计理念",
            "create_time": 1730000000,
            "mapping": {"n1": {"message": {"author": {"role": "user"}, "content": {"parts": ["做个年下男友AI"]}}}},
        }], ensure_ascii=False)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("conversations.json", conv)
            zf.writestr("user.json", "{}")
        raw = buf.getvalue()
        prev = preview_import_zip(raw, "export.zip")
        self.assertEqual(prev["format"], "chatgpt")
        self.assertEqual(prev["zip_inner"], "conversations.json")
        self.assertEqual(prev["total_conversations"], 1)
        with tempfile.TemporaryDirectory() as td:
            st = Store(Path(td) / "z.db")
            res = commit_import_zip(st, raw, "export.zip", save_memories=True)
            self.assertTrue(res["ok"])
            self.assertEqual(res["notes_added"], 1)
            self.assertEqual(res["memories_added"], 1)

    def test_import_does_not_truncate_at_25(self):
        from muse.importer import commit_import
        convs = [
            {"title": f"对话主题 {i}", "mapping": {"n1": {"message": {"author": {"role": "user"}, "content": {"parts": [f"内容 {i}"]}}}}}
            for i in range(30)
        ]
        with tempfile.TemporaryDirectory() as td:
            st = Store(Path(td) / "big.db")
            r = commit_import(st, json.dumps(convs, ensure_ascii=False), "conversations.json",
                              save_memories=False, auto_assign=False)
            self.assertEqual(r["total_conversations"], 30)
            self.assertEqual(r["notes_added"], 30)


class AuthTests(unittest.TestCase):
    def test_password_session_and_smtp_honesty(self):
        from muse.auth import (
            auth_status, hash_password, login_with_password, login_with_token,
            request_email_code, revoke_session, setup_account, verify_password, verify_session,
        )
        with tempfile.TemporaryDirectory() as td:
            st = Store(Path(td) / "a.db")
            h = hash_password("secret123")
            self.assertTrue(verify_password("secret123", h))
            self.assertFalse(verify_password("wrong", h))
            self.assertTrue(setup_account(st, "linze_owner", "StrongPass99", "me@example.com")["ok"])
            self.assertFalse(login_with_password(st, "linze_owner", "bad", "1.1.1.1")["ok"])
            ok = login_with_password(st, "linze_owner", "StrongPass99", "1.1.1.1")
            self.assertTrue(ok["ok"])
            self.assertEqual(verify_session(st, ok["session"]), "linze_owner")
            revoke_session(st, ok["session"])
            self.assertIsNone(verify_session(st, ok["session"]))
            tok = login_with_token(st, "tok123", "tok123", "2.2.2.2")
            self.assertTrue(tok["ok"])
            self.assertFalse(login_with_token(st, "wrong", "tok123", "2.2.2.2")["ok"])
            status_anon = auth_status(st, {"server": {"access_token": "tok123"}}, authenticated=False)
            self.assertTrue(status_anon["has_account"])
            self.assertNotIn("email_masked", status_anon)
            status = auth_status(st, {"server": {"access_token": "tok123"}}, authenticated=True)
            self.assertTrue(status["has_account"])
            self.assertEqual(status["email_masked"], "m***@example.com")
            self.assertFalse(status["email_smtp_ready"])
            em = request_email_code(st, {}, "me@example.com", "2.2.2.2")
            self.assertFalse(em["ok"])
            self.assertIn("SMTP", em["error"])


class VaultTests(unittest.TestCase):
    def test_encrypt_at_rest_and_never_leak_in_list(self):
        from muse.vault import add_item, decrypt_secret, delete_item, list_items, reveal_item
        with tempfile.TemporaryDirectory() as td:
            st = Store(Path(td) / "v.db")
            res = add_item(st, td, "星巴克后台", "MySuperSecret!@#", "password", "boss@sbux.cn", "备注")
            self.assertTrue(res["ok"])
            # Raw DB row must NOT contain plaintext secret
            raw_row = st._one("SELECT secret_enc FROM vault_items WHERE id=?", (res["id"],))
            self.assertNotIn("MySuperSecret", raw_row["secret_enc"])
            self.assertEqual(decrypt_secret(raw_row["secret_enc"], td), "MySuperSecret!@#")
            # Listing must NOT expose plaintext secret
            items = list_items(st)
            self.assertEqual(len(items), 1)
            self.assertNotIn("MySuperSecret", json.dumps(items))
            self.assertEqual(items[0]["masked"], "••••••••")
            # Tamper detection
            tampered = raw_row["secret_enc"][:-2] + ("AA" if not raw_row["secret_enc"].endswith("AA") else "BB")
            with self.assertRaises(ValueError):
                decrypt_secret(tampered, td)
            # Reveal & delete
            rev = reveal_item(st, td, res["id"])
            self.assertTrue(rev["ok"])
            self.assertEqual(rev["secret"], "MySuperSecret!@#")
            self.assertTrue(delete_item(st, res["id"]))
            self.assertEqual(list_items(st), [])


class LLMPoolTests(unittest.TestCase):
    def test_multi_provider_division_of_labor(self):
        from muse.llm_pool import (
            add_model, add_provider, classify_task_tier, delete_model,
            delete_provider, pick_model_for_task, public_pool, routing_summary,
        )
        with tempfile.TemporaryDirectory() as td:
            st = Store(Path(td) / "p.db")
            p1 = add_provider(st, "DeepSeek", "https://api.deepseek.com/v1", "sk-secret123456",
                              "deepseek-reasoner", "strong")
            self.assertTrue(p1["ok"])
            self.assertTrue(add_model(st, p1["id"], "deepseek-chat", "fast")["ok"])
            p2 = add_provider(st, "SiliconFlow", "https://api.siliconflow.cn/v1", "sk-free999999",
                              "Qwen/Qwen2.5-7B-Instruct", "free")
            self.assertTrue(p2["ok"])
            # Keys must be masked in public_pool
            pub = json.dumps(public_pool(st))
            self.assertNotIn("sk-secret123456", pub)
            self.assertNotIn("sk-free999999", pub)
            # Autonomous division of labor (NOT sequential failover)
            self.assertEqual(classify_task_tier("帮我写一段 Python 爬虫代码并做架构分析"), "strong")
            self.assertEqual(classify_task_tier("帮我把这句话翻译成英文"), "free")
            self.assertEqual(classify_task_tier("哥，晚安"), "fast")
            self.assertEqual(pick_model_for_task(st, "帮我分析报表并写代码")["model"], "deepseek-reasoner")
            self.assertEqual(pick_model_for_task(st, "帮我润色翻译一段文字")["model"], "Qwen/Qwen2.5-7B-Instruct")
            self.assertEqual(pick_model_for_task(st, "今天天气不错")["model"], "deepseek-chat")
            # Summary shows all 3 tiers assigned
            rs = routing_summary(st)
            self.assertEqual(rs["strong"]["tier"], "strong")
            self.assertEqual(rs["fast"]["tier"], "fast")
            self.assertEqual(rs["free"]["tier"], "free")
            # Delete model & provider
            delete_model(st, p1["id"], "deepseek-chat")
            delete_provider(st, p2["id"])
            self.assertEqual(len(public_pool(st)), 1)

    def test_auto_tier_inference(self):
        from muse.llm_pool import infer_model_tier
        self.assertEqual(infer_model_tier("MiniMax-M2.7", "Minimax"), "strong")
        self.assertEqual(infer_model_tier("deepseek-reasoner", "DeepSeek"), "strong")
        self.assertEqual(infer_model_tier("claude-sonnet-4", "Anthropic"), "strong")
        self.assertEqual(infer_model_tier("gpt-4o-mini", "OpenAI"), "fast")
        self.assertEqual(infer_model_tier("deepseek-chat", "DeepSeek"), "fast")
        self.assertEqual(infer_model_tier("Qwen/Qwen2.5-7B-Instruct", "SiliconFlow"), "free")
        self.assertEqual(infer_model_tier("meta-llama/llama-3.3-70b:free", "OpenRouter"), "free")
        self.assertEqual(infer_model_tier("glm-4-flash", "Zhipu"), "free")


class GroupChatTests(unittest.TestCase):
    def test_group_self_invite_and_leave(self):
        from muse.groups import create_group, delete_group, get_group, parse_group_actions, send_group_message
        clean, inv, lv = parse_group_actions("我先看报表。\n[INVITE: 程序员 | 需要写接口]\n[LEAVE: 跑错群了]")
        self.assertEqual(clean, "我先看报表。")
        self.assertEqual(inv, [("程序员", "需要写接口")])
        self.assertEqual(lv, ["跑错群了"])
        # Fullwidth Chinese punctuation must also parse cleanly
        c2, i2, l2 = parse_group_actions("好的\n[INVITE：程序员｜写后端]\n[LEAVE：不对口]")
        self.assertEqual(c2, "好的")
        self.assertEqual(i2, [("程序员", "写后端")])
        self.assertEqual(l2, ["不对口"])

        ag = make_agent([
            "业务流程我熟，技术要拉程序员来。\n[INVITE: 程序员 | 小程序开发]",
            "这群是做小程序的，我先撤了。\n[LEAVE: 不对口]",
            "收到，我来设计后端和小程序页面！",
        ])
        st = ag.store
        sbux = next(b for b in st.list_bots() if b["name"] == "星巴克")
        dev_id = st.add_bot("程序员", "负责写代码和小程序开发", keywords="代码,小程序")
        hr_id = st.add_bot("人事专员", "负责招聘", keywords="招聘")
        cg = create_group(st, "星巴克小程序开发", [sbux["id"], hr_id], "内部工具")
        self.assertTrue(cg["ok"])
        res = send_group_message(ag, cg["id"], "一起讨论怎么开发星巴克小程序")
        self.assertTrue(res["ok"])
        member_ids = res["group"]["member_ids"]
        self.assertIn(dev_id, member_ids)        # autonomously invited!
        self.assertNotIn(hr_id, member_ids)      # autonomously left!
        self.assertIn(sbux["id"], member_ids)
        texts = "\n".join(m["content"] for m in res["messages"])
        self.assertIn("邀请了「程序员」", texts)
        self.assertIn("已自动退群", texts)
        self.assertIn("设计后端", texts)
        self.assertTrue(delete_group(st, cg["id"])["ok"])
        self.assertIsNone(get_group(st, cg["id"]))


class DesktopControlTests(unittest.TestCase):
    def test_hotkey_builder_and_smart_routing(self):
        from unittest.mock import patch
        from muse.computer import build_hotkey_applescript, smart_desktop_action
        self.assertIn('keystroke "n" using {command down}', build_hotkey_applescript("cmd+n"))
        self.assertIn("key code 36", build_hotkey_applescript("enter"))
        with self.assertRaises(ValueError):
            build_hotkey_applescript("unsupported_key")
        ag = make_agent([])
        # Tier 1 succeeds -> MUST NOT call Tier 2 vision (saves tokens!)
        with patch("muse.computer.tier1_app_action", return_value={"ok": True, "tier": "tier1_applescript", "steps": ["done"]}) as t1, \
             patch("muse.computer.tier2_vision_click") as t2:
            r = smart_desktop_action("在 Z Code 发消息", ag.store, ag.cfg, app_name="Z Code", hotkey="cmd+n", text="您好", press_enter=True)
            self.assertTrue(r["ok"])
            self.assertEqual(r["tier"], "tier1_applescript")
            t1.assert_called_once()
            t2.assert_not_called()
        # Tier 1 fails (non-permission) -> automatically falls back to Tier 2 vision!
        with patch("muse.computer.tier1_app_action", return_value={"ok": False, "tier": "tier1_applescript", "error": "no shortcut"}), \
             patch("muse.computer.tier2_vision_click", return_value={"ok": True, "tier": "tier2_vision"}) as t2:
            r2 = smart_desktop_action("点击发送按钮", ag.store, ag.cfg, hotkey="cmd+shift+z")
            self.assertEqual(r2["tier"], "tier2_vision")
            t2.assert_called_once()
        # All desktop tools must require approval
        for tname in ("desktop_app_action", "desktop_smart_action", "desktop_screenshot"):
            self.assertTrue(ag.tools.tools[tname].needs_approval({}))
        # Lazy router wakes up desktop tools on relevant query
        wl = select_tool_names("去 z code 新建会话并发送您好", set(ag.tools.tools.keys()))
        self.assertIn("desktop_smart_action", wl)


if __name__ == "__main__":
    unittest.main()
