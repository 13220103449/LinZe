"""Tests for roadmap completion items R03 (WSS/WS), R18 (Memory v2), R19 (Handover Sync), R20 (Mesh HA & Idle), R21 (Pairing URI)."""
from __future__ import annotations

import json
import re
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.server import ThreadingHTTPServer
from pathlib import Path

from muse.agent import Agent
from muse.config import load_config
from muse.handover import init_schema as init_handover_schema
from muse.handover_sync import (
    apply_handover_snapshot,
    list_handover_snapshots,
    preview_handover_diff,
    rollback_handover_snapshot,
)
from muse.memory_v2 import (
    hybrid_recall,
    link_memories,
    memory_history,
    peer_profile_summary,
    upsert_temporal_fact,
)
from muse.mesh_ha import (
    add_gateway,
    current_leader,
    enqueue_idle_job,
    find_idle_node,
    ordered_gateway_urls,
    release_leader,
    run_idle_tick,
    try_acquire_leader,
)
from muse.node_mesh import (
    dispatch_and_wait,
    list_mesh_nodes,
    refresh_local_controller_node,
    register_gateway_worker,
)
from muse.nodes import create_node_invite
from muse.server import make_handler
from muse.store import Store
from muse.ws_gateway import WSUpgradeRejected, run_ws_worker_session, ws_accept_key, ws_connect


def _extract_invite(res: dict) -> str:
    m = re.search(r"lz_join_[A-Za-z0-9_-]+", res["agent_prompt"])
    assert m is not None
    return m.group(0)


class RoadmapV316Tests(unittest.TestCase):
    def test_r03_websocket_gateway_upgrade_task_and_fallback_reject(self):
        # Verify RFC 6455 test vector from spec section 1.3
        self.assertEqual(
            ws_accept_key("dGhlIHNhbXBsZSBub25jZQ=="),
            "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=",
        )
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(None)
            cfg["data_dir"] = tmp + "/data"
            cfg["workspace"] = tmp + "/ws"
            cfg["server"]["host"] = "127.0.0.1"
            cfg["server"]["port"] = 0
            cfg["server"]["access_token"] = "admin_ws_test_tok_123456"
            cfg["llm"] = {"provider": "openai", "base_url": "", "api_key": "", "model": ""}
            with Store(cfg["data_dir"]) as store:
                refresh_local_controller_node(store, 0)
                agent = Agent(cfg, store, llm=None, aux_llm=None)
                httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(agent, cfg))
                port = httpd.server_address[1]
                hub_url = f"http://127.0.0.1:{port}"
                srv_t = threading.Thread(target=httpd.serve_forever, daemon=True)
                srv_t.start()
                stopper = threading.Event()
                try:
                    inv = create_node_invite(store, "WS测试节点", hub_url, region="us")
                    tok = _extract_invite(inv)
                    # Verify R21 deep-link pairing URI returned with zero admin token leak
                    self.assertTrue(inv["pair_uri"].startswith("linze://pair?"))
                    parsed = urllib.parse.parse_qs(urllib.parse.urlparse(inv["pair_uri"]).query)
                    self.assertEqual(parsed["hub"][0], hub_url)
                    self.assertEqual(parsed["invite"][0], tok)
                    self.assertNotIn(cfg["server"]["access_token"], inv["pair_uri"])

                    code, reg = register_gateway_worker(
                        store, tok, device_id="dev_ws_001",
                        profile={"role": "worker", "egress_region": "us", "verified_caps": ["ping", "health_check"]},
                    )
                    self.assertEqual(code, 200)
                    cred = reg["node_credential"]
                    nid = reg["node_id"]

                    # Rejected upgrade against non-WS endpoint triggers fallback signal
                    with self.assertRaises(WSUpgradeRejected):
                        ws_connect(hub_url, cred, path="/api/ping", timeout=3.0)

                    # Rejected auth token fails Upgrade cleanly
                    with self.assertRaises(WSUpgradeRejected):
                        ws_connect(hub_url, "invalid_cred", path="/api/gateway/ws", timeout=3.0)

                    # Live persistent WS worker session receives pushed task and replies
                    sess_out: dict = {}

                    def _run_ws():
                        sess_out["res"] = run_ws_worker_session(
                            hub_url, cred,
                            profile_fn=lambda: {"role": "worker", "egress_region": "us", "verified_caps": ["ping", "health_check"]},
                            exec_fn=lambda act, pl: {"ok": True, "action": act, "pong": True, "via": "ws"},
                            stop_event=stopper,
                            heartbeat_interval_s=30,
                        )

                    wt = threading.Thread(target=_run_ws, daemon=True)
                    wt.start()
                    deadline = time.monotonic() + 5.0
                    while time.monotonic() < deadline:
                        nd = next((n for n in list_mesh_nodes(store) if n["id"] == nid), None)
                        if nd and nd["conn_mode"] == "reverse_ws":
                            break
                        time.sleep(0.1)

                    res = dispatch_and_wait(store, "health_check", {}, require_node_id=nid, timeout_s=8.0)
                    self.assertTrue(res["ok"], res)
                    self.assertEqual(res["result"]["via"], "ws")
                    self.assertEqual(res["conn_mode"], "reverse_ws")
                    stopper.set()
                    wt.join(timeout=4.0)
                    self.assertEqual(sess_out["res"]["processed"], 1)
                finally:
                    stopper.set()
                    httpd.shutdown()
                    httpd.server_close()

    def test_r18_memory_v2_temporal_versioning_graph_and_hybrid_rrf(self):
        with tempfile.TemporaryDirectory() as tmp:
            with Store(tmp + "/data") as store:
                f1 = upsert_temporal_fact(store, "主门店", "主门店是甲店", scope="user", importance=5, source_ref="notes/store.md")
                self.assertTrue(f1["ok"])
                f2 = upsert_temporal_fact(store, "主门店", "主门店已变更为乙店", scope="user", importance=5)
                self.assertEqual(f2["superseded_ids"], [f1["id"]])

                # Graph neighbor memory linked to active fact
                f_tip = upsert_temporal_fact(store, "排班规则", "早班 7 点开店", scope="user", importance=4)
                self.assertTrue(link_memories(store, f2["id"], f_tip["id"], relation="related", weight=1.0))

                # Default hybrid recall excludes superseded 甲店 and finds 乙店 + graph neighbor
                rec = hybrid_recall(store, "主门店", scope="user", limit=10)
                self.assertTrue(rec["ok"])
                contents = [m["content"] for m in rec["memories"]]
                self.assertTrue(any("乙店" in c for c in contents))
                self.assertFalse(any("甲店" in c for c in contents))
                self.assertTrue(any("早班" in c for c in contents))

                # History query returns full timeline including superseded 甲店
                hist = memory_history(store, "主门店", scope="user")
                self.assertEqual(len(hist), 2)
                self.assertEqual(hist[0]["status"], "active")
                self.assertEqual(hist[1]["status"], "superseded")

                # Scoped peer profile ignores unrelated bot-scoped secret note
                upsert_temporal_fact(store, "bot_cfg", "仅机器人可见", scope="bot:99")
                prof = peer_profile_summary(store, scope="user")
                all_txt = json.dumps(prof, ensure_ascii=False)
                self.assertIn("乙店", all_txt)
                self.assertNotIn("仅机器人可见", all_txt)

    def test_r19_handover_incremental_diff_sqlite_meta_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            agent_dir = Path(tmp) / "fake_agent"
            (agent_dir / "skills" / "demo").mkdir(parents=True)
            (agent_dir / "skills" / "demo" / "SKILL.md").write_text("---\nname: demo-skill\n---\nFirst version", encoding="utf-8")
            (agent_dir / ".env").write_text("API_KEY=SHOULD_NEVER_BE_READ", encoding="utf-8")
            sess_db = agent_dir / "history.sqlite"
            c = sqlite3.connect(str(sess_db))
            c.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, text TEXT)")
            c.commit()
            c.close()

            with Store(tmp + "/data") as store:
                init_handover_schema(store)
                store._exec(
                    "INSERT INTO handovers(agent_id, agent_name, status, found_dirs, created_at, updated_at) "
                    "VALUES ('fake', 'FakeAgent', 'detected', ?, '2026-12-28T00:00:00', '2026-12-28T00:00:00')",
                    (json.dumps([str(agent_dir)]),),
                )
                d1 = preview_handover_diff(store, "fake")
                self.assertTrue(d1["ok"])
                self.assertEqual(d1["diff"]["added"], 1)
                self.assertEqual(len(d1["sessions"]["sqlite_dbs"]), 1)
                self.assertNotIn("SHOULD_NEVER_BE_READ", json.dumps(d1))

                s1 = apply_handover_snapshot(store, "fake")
                self.assertTrue(s1["ok"])
                self.assertEqual(s1["summary"]["added"], 1)

                # Unchanged second diff shows 0 added, 0 modified
                d2 = preview_handover_diff(store, "fake")
                self.assertEqual(d2["diff"]["added"], 0)
                self.assertEqual(d2["diff"]["modified"], 0)
                self.assertEqual(d2["diff"]["unchanged"], 1)

                # Modify skill -> incremental diff detects 1 modified -> apply -> rollback restores v1 memory!
                (agent_dir / "skills" / "demo" / "SKILL.md").write_text("---\nname: demo-skill\n---\nUpdated v2", encoding="utf-8")
                d3 = preview_handover_diff(store, "fake")
                self.assertEqual(d3["diff"]["modified"], 1)
                s2 = apply_handover_snapshot(store, "fake")
                self.assertTrue(s2["ok"])
                self.assertEqual(len(list_handover_snapshots(store, "fake")), 2)

                rb = rollback_handover_snapshot(store, s2["snapshot_id"])
                self.assertTrue(rb["ok"])
                self.assertGreaterEqual(rb["reverted_memories"], 1)
                # Predecessor memory from s1 should be active again
                active_prev = store._one("SELECT status FROM memories WHERE id=?", (s1["created_memory_ids"][0],))
                self.assertEqual(active_prev["status"], "active")

    def test_r20_multi_gateway_leader_lease_and_idle_compute_scheduler(self):
        with tempfile.TemporaryDirectory() as tmp:
            with Store(tmp + "/data") as store:
                # Multi-gateway registry & priority ordering
                add_gateway(store, "主网关", "https://linze.dhmip.cn", role="primary", priority=100)
                add_gateway(store, "备网关", "https://gw2.example.com", role="relay", priority=50)
                urls = ordered_gateway_urls(store)
                self.assertEqual(urls, ["https://linze.dhmip.cn", "https://gw2.example.com"])

                # Leader lease election + epoch fencing + takeover after expiry
                l1 = try_acquire_leader(store, "ctrl-A", ttl_s=60)
                self.assertTrue(l1["is_leader"])
                self.assertEqual(l1["epoch"], 1)
                l2 = try_acquire_leader(store, "ctrl-B", ttl_s=60)
                self.assertFalse(l2["is_leader"])
                self.assertEqual(l2["holder_id"], "ctrl-A")

                store._exec("UPDATE controller_leases SET lease_until='2020-01-01T00:00:00' WHERE lease_name='controller_primary'")
                l3 = try_acquire_leader(store, "ctrl-B", ttl_s=60)
                self.assertTrue(l3["is_leader"])
                self.assertTrue(l3["took_over"])
                self.assertEqual(l3["epoch"], 2)
                self.assertTrue(release_leader(store, "ctrl-B"))
                self.assertIsNone(current_leader(store))

                # Idle-compute skips busy / battery-discharging phone and runs on idle plugged-in node
                inv_bat = create_node_invite(store, "未充电手机", "https://linze.dhmip.cn")
                register_gateway_worker(
                    store, _extract_invite(inv_bat), device_id="dev_phone_bat",
                    profile={"role": "worker", "cpu_pct": 5.0, "mem_avail_mb": 2048, "battery_pct": 60, "charging": False, "verified_caps": ["health_check"]},
                )
                self.assertIsNone(find_idle_node(store, required_caps=["health_check"], require_charging=True))

                refresh_local_controller_node(store, 8765)
                # Force local controller metrics to deterministic idle values for unit test
                store._exec("UPDATE nodes SET cpu_pct=5.0, mem_avail_mb=4096, running_tasks=0 WHERE conn_mode='local'")
                picked = find_idle_node(store, require_charging=True)
                self.assertIsNotNone(picked)
                self.assertEqual(picked["conn_mode"], "local")

                q = enqueue_idle_job(store, "health_check", {}, require_charging=True)
                self.assertTrue(q["ok"])
                tick = run_idle_tick(store, max_jobs=2)
                self.assertEqual(len(tick["dispatched"]), 1)
                self.assertEqual(tick["dispatched"][0]["status"], "completed")


if __name__ == "__main__":
    unittest.main()
