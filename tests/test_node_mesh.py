"""Unit and isolated real multi-process tests for LinZe Distributed Node Mesh (v4)."""
from __future__ import annotations

import ast
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from muse.agent import Agent
from muse.config import load_config
from muse.node_mesh import (
    aggregate_results,
    auth_gateway_node,
    cancel_distributed_task,
    collect_node_profile,
    create_distributed_task,
    dispatch_and_wait,
    dispatch_parallel_tasks,
    expire_stale_leases,
    is_safe_public_url,
    list_distributed_tasks,
    list_mesh_nodes,
    mesh_overview,
    poll_task_for_node,
    record_node_outcome,
    refresh_local_controller_node,
    register_gateway_worker,
    revoke_and_delete_node,
    rotate_node_credential,
    schedule_node,
)
from muse.nodes import create_node_invite
from muse.server import make_handler
from muse.store import Store


def _extract_invite(res: dict) -> str:
    m = re.search(r"lz_join_[A-Za-z0-9_-]+", res["agent_prompt"])
    assert m is not None, "invite token missing in prompt"
    return m.group(0)


def _http_json(url: str, body: dict | None = None, headers: dict | None = None, timeout: float = 10.0) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = {"Content-Type": "application/json"} if body is not None else {}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"raw": raw}


class NodeMeshUnitTests(unittest.TestCase):
    def test_all_muse_modules_avoid_py310_fstring_backslash_syntax(self):
        root = Path(__file__).resolve().parent.parent
        bad = []
        for path in sorted(glob.glob(str(root / "muse" / "*.py"))):
            src = Path(path).read_text(encoding="utf-8")
            ast.parse(src, path)
            for idx, line in enumerate(src.splitlines(), 1):
                if ('f"' in line or "f'" in line) and "\\" in line:
                    for m in re.finditer(r"\{([^{}]+)\}", line):
                        expr = m.group(1)
                        # Check for backslashes inside f-string expressions (PEP 701 only)
                        if "\\" in expr and "repr(" not in expr:
                            # Ignore literal string escapes inside regular quotes only if not f-string expr?
                            # In Python 3.10/3.11 ANY backslash inside {} in an f-string is SyntaxError!
                            bad.append(f"{Path(path).name}:{idx}: {expr[:60]}")
        self.assertEqual(bad, [], f"Python 3.10/3.11 incompatible f-strings found: {bad}")

    def test_ssrf_guard_blocks_private_and_metadata_ips(self):
        for blocked in (
            "http://127.0.0.1:8765/api/ping",
            "http://localhost/admin",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.5/internal",
            "http://192.168.1.1/router",
            "file:///etc/passwd",
        ):
            ok, _ = is_safe_public_url(blocked)
            self.assertFalse(ok, f"Should block SSRF URL: {blocked}")

        with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]):
            ok, _ = is_safe_public_url("https://example.com/")
            self.assertTrue(ok)

    def test_separated_metadata_and_device_recovery_and_cred_rotation(self):
        with tempfile.TemporaryDirectory() as tmp:
            with Store(tmp + "/data") as store:
                refresh_local_controller_node(store, 8765)
                inv = create_node_invite(store, "豆包云容器", "https://linze.dhmip.cn", region="auto")
                tok = _extract_invite(inv)

                prof = collect_node_profile(role="worker", physical_region="cn", egress_region="us")
                code, r1 = register_gateway_worker(store, tok, device_id="dev_cloud_001", profile=prof)
                self.assertEqual(code, 200)
                self.assertFalse(r1["recovered"])
                cred1 = r1["node_credential"]
                nid = r1["node_id"]
                self.assertIsNotNone(auth_gateway_node(store, cred1))

                # Different device_id replaying the consumed invite MUST fail
                code_bad, _ = register_gateway_worker(store, tok, device_id="dev_other_999", profile=prof)
                self.assertEqual(code_bad, 403)

                # Same device_id recovering an interrupted handshake succeeds and invalidates cred1
                code_rec, r2 = register_gateway_worker(store, tok, device_id="dev_cloud_001", profile=prof)
                self.assertEqual(code_rec, 200)
                self.assertTrue(r2["recovered"])
                cred2 = r2["node_credential"]
                self.assertNotEqual(cred1, cred2)
                self.assertIsNone(auth_gateway_node(store, cred1))
                self.assertIsNotNone(auth_gateway_node(store, cred2))

                # Separated metadata preserved
                node = next(n for n in list_mesh_nodes(store) if n["id"] == nid)
                self.assertEqual(node["conn_mode"], "reverse_poll")
                self.assertEqual(node["physical_region"], "cn")
                self.assertEqual(node["egress_region"], "us")
                self.assertEqual(node["role"], "worker")
                self.assertNotIn("credential_hash", node)

                # Credential rotation invalidates cred2 immediately
                rot = rotate_node_credential(store, nid)
                self.assertTrue(rot["ok"])
                self.assertIsNone(auth_gateway_node(store, cred2))
                self.assertIsNotNone(auth_gateway_node(store, rot["node_credential"]))

    def test_two_stage_scheduler_dynamic_scoring_and_honest_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            with Store(tmp + "/data") as store:
                refresh_local_controller_node(store, 8765)
                for name, dev, phys, egress, caps, load, mem_mb, gpu in (
                    ("国内Mac", "dev_cn_mac", "cn", "cn", ["chat", "web_search", "compile", "python"], 0, 12000, "Apple M2"),
                    ("美国VPS", "dev_us_vps", "us", "us", ["chat", "web_search", "overseas", "python"], 0, 2048, ""),
                    ("日本VPS", "dev_jp_vps", "jp", "jp", ["chat", "web_search", "overseas"], 1, 2048, ""),
                    ("国内慢机", "dev_cn_low", "cn", "cn", ["chat", "web_search"], 0, 1024, ""),
                ):
                    inv = create_node_invite(store, name, "https://linze.dhmip.cn", region="auto")
                    tok = _extract_invite(inv)
                    register_gateway_worker(
                        store, tok, device_id=dev,
                        profile={
                            "role": "worker",
                            "physical_region": phys,
                            "egress_region": egress,
                            "verified_caps": caps,
                            "cpu_cores": 4,
                            "mem_total_mb": max(2048, mem_mb),
                            "mem_avail_mb": mem_mb,
                            "disk_free_gb": 50,
                            "gpu_info": gpu,
                            "running_tasks": load,
                            "max_concurrent": 2,
                        },
                    )

                # US Google search selects US egress node (not local CN Mac!)
                us_pick = schedule_node(store, "查询 Google 美国活动", required_caps=["web_search"], require_egress="us")
                self.assertTrue(us_pick["ok"])
                self.assertEqual(us_pick["selected"]["egress_region"], "us")
                self.assertTrue(us_pick["selection_reason"])

                # Record failures on US node and verify JP node or stats change reflected
                us_id = us_pick["selected"]["id"]
                record_node_outcome(store, us_id, "search_global", False, 9000)
                record_node_outcome(store, us_id, "search_global", False, 9000)
                ov_any = schedule_node(store, "海外搜索", required_caps=["overseas"])
                self.assertTrue(ov_any["ok"])
                self.assertEqual(ov_any["selected"]["name"], "日本VPS")

                # Missing capability MUST honestly fail with NO_CAPABLE_NODE, never silent fallback!
                nope = schedule_node(store, "运行 Xcode 打包", required_caps=["xcode_ios_sign"])
                self.assertFalse(nope["ok"])
                self.assertEqual(nope["error_code"], "NO_CAPABLE_NODE")
                self.assertIsNone(nope["selected"])

                # Paused node is excluded from scheduling
                jp_id = ov_any["selected"]["id"]
                store._exec("UPDATE nodes SET paused=1 WHERE id=?", (jp_id,))
                after_pause = schedule_node(store, "海外搜索", required_caps=["overseas"])
                self.assertTrue(after_pause["ok"])
                self.assertNotEqual(after_pause["selected"]["id"], jp_id)

    def test_task_lifecycle_idempotency_side_effect_uncertain_and_revoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            with Store(tmp + "/data") as store:
                inv = create_node_invite(store, "执行机A", "https://linze.dhmip.cn")
                _, r1 = register_gateway_worker(
                    store, _extract_invite(inv), device_id="dev_exec_a",
                    profile={"role": "worker", "egress_region": "cn", "verified_caps": ["chat", "web_search"], "cpu_cores": 2, "mem_avail_mb": 1024},
                )
                nid_a = r1["node_id"]

                # Idempotency dedup: same idempotency_key returns existing task
                t1 = create_distributed_task(store, "ping", {}, require_node_id=nid_a, idempotency_key="idem_123")
                t2 = create_distributed_task(store, "ping", {}, require_node_id=nid_a, idempotency_key="idem_123")
                self.assertTrue(t1["ok"] and t2["ok"])
                self.assertEqual(t1["task"]["task_id"], t2["task"]["task_id"])

                # Poll assigns lease; side_effect=1 lease expiry turns into UNCERTAIN (no blind retry!)
                polled_ro = poll_task_for_node(store, nid_a, wait_s=0)
                self.assertEqual(polled_ro["task_id"], t1["task"]["task_id"])

                t_se = create_distributed_task(store, "ping", {}, require_node_id=nid_a, side_effect=True)
                polled_se = poll_task_for_node(store, nid_a, wait_s=0)
                self.assertEqual(polled_se["task_id"], t_se["task"]["task_id"])

                store._exec(
                    "UPDATE distributed_tasks SET lease_until='2020-01-01T00:00:00' WHERE task_id IN (?,?)",
                    (polled_ro["task_id"], polled_se["task_id"]),
                )
                exp = expire_stale_leases(store)
                self.assertEqual(exp["requeued"], 1)
                self.assertEqual(exp["uncertain"], 1)

                row_se = store._one("SELECT status FROM distributed_tasks WHERE task_id=?", (polled_se["task_id"],))
                self.assertEqual(row_se["status"], "uncertain")

                # Cancel queued task works
                self.assertTrue(cancel_distributed_task(store, polled_ro["task_id"]))
                row_ro = store._one("SELECT status FROM distributed_tasks WHERE task_id=?", (polled_ro["task_id"],))
                self.assertEqual(row_ro["status"], "cancelled")

                # Revoking/deleting node immediately cancels/uncertains active tasks
                t_act = create_distributed_task(store, "ping", {}, require_node_id=nid_a, side_effect=True)
                poll_task_for_node(store, nid_a, wait_s=0)
                self.assertTrue(revoke_and_delete_node(store, nid_a))
                row_act = store._one("SELECT status FROM distributed_tasks WHERE task_id=?", (t_act["task"]["task_id"],))
                self.assertEqual(row_act["status"], "uncertain")

    def test_result_aggregator_dedups_urls_with_attribution(self):
        agg = aggregate_results([
            {
                "ok": True,
                "node_name": "国内节点",
                "egress_region": "cn",
                "result": {"items": [
                    {"title": "798 展讯", "url": "https://example.com/a/"},
                    {"title": "独有内容1", "url": "https://example.com/cn"},
                ]},
            },
            {
                "ok": True,
                "node_name": "美国节点",
                "egress_region": "us",
                "result": {"items": [
                    {"title": "798 English", "url": "https://example.com/a"},
                    {"title": "Global news", "url": "https://example.com/us"},
                ]},
            },
            {"ok": False, "node_name": "离线节点", "error": "timeout"},
        ])
        self.assertEqual(agg["unique_count"], 3)
        self.assertEqual(agg["deduped_count"], 1)
        self.assertEqual(agg["succeeded_nodes"], ["国内节点", "美国节点"])
        self.assertEqual(len(agg["failed_nodes"]), 1)


class NodeMeshMultiProcessE2ETests(unittest.TestCase):
    """Real isolated multi-process test: 1 HTTP Controller + 3 independent Worker OS processes."""

    def test_three_reverse_workers_parallel_dispatch_and_single_node_failure(self):
        from http.server import ThreadingHTTPServer

        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(None)
            cfg["data_dir"] = tmp + "/data"
            cfg["workspace"] = tmp + "/ws"
            cfg["server"]["host"] = "127.0.0.1"
            cfg["server"]["port"] = 0
            cfg["server"]["access_token"] = "test_admin_tok_9876543210"
            cfg["llm"] = {"provider": "openai", "base_url": "", "api_key": "", "model": ""}

            with Store(cfg["data_dir"]) as store:
                refresh_local_controller_node(store, 0)
                agent = Agent(cfg, store, llm=None, aux_llm=None)
                httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(agent, cfg))
                port = httpd.server_address[1]
                hub_url = f"http://127.0.0.1:{port}"
                srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
                srv_thread.start()

                procs: list[subprocess.Popen] = []
                repo_root = str(Path(__file__).resolve().parent.parent)
                try:
                    # Spawn 3 real OS Worker subprocesses with ZERO inbound listening ports!
                    specs = [
                        ("Worker-CN", "cn"),
                        ("Worker-US", "us"),
                        ("Worker-JP", "jp"),
                    ]
                    node_ids: dict[str, int] = {}
                    for nm, egress in specs:
                        inv = create_node_invite(store, nm, hub_url, region=egress)
                        tok = _extract_invite(inv)
                        wcfg = Path(tmp) / f"worker_{egress}.json"
                        wws = Path(tmp) / f"ws_{egress}"
                        p = subprocess.Popen(
                            [
                                sys.executable, "-m", "muse", "worker",
                                "--hub", hub_url,
                                "--invite", tok,
                                "--worker-config", str(wcfg),
                                "--workspace", str(wws),
                                "--physical", egress,
                                "--egress", egress,
                            ],
                            cwd=repo_root,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            text=True,
                        )
                        procs.append(p)

                    # Wait until all 3 independent Workers complete reverse registration
                    deadline = time.monotonic() + 15.0
                    while time.monotonic() < deadline:
                        workers = [n for n in list_mesh_nodes(store, port) if n["conn_mode"] in ("reverse_poll", "reverse_ws") and n["online"]]
                        if len(workers) == 3:
                            node_ids = {n["egress_region"]: n["id"] for n in workers}
                            break
                        time.sleep(0.2)
                    self.assertEqual(len(node_ids), 3, f"Expected 3 reverse workers online, got {list_mesh_nodes(store, port)}")

                    # Check /api/nodes overview endpoint via admin token
                    st_code, nodes_api = _http_json(f"{hub_url}/api/nodes", headers={"X-Muse-Token": cfg["server"]["access_token"]})
                    self.assertEqual(st_code, 200)
                    self.assertEqual(nodes_api["overview"]["online_nodes"], 4)  # 1 local hybrid + 3 reverse workers
                    self.assertEqual(sorted(nodes_api["overview"]["egress_regions"]), ["cn", "jp", "us"])

                    # 1. Dispatch real health_check to Worker-US and confirm credential/node isolation
                    hc = dispatch_and_wait(store, "health_check", {}, require_node_id=node_ids["us"], timeout_s=15.0)
                    self.assertTrue(hc["ok"], hc)
                    self.assertEqual(hc["node_name"], "Worker-US")
                    self.assertIn(hc["conn_mode"], ("reverse_poll", "reverse_ws"))
                    self.assertTrue(hc["result"]["pong"])
                    self.assertIn("profile", hc["result"])

                    # 2. Kill Worker-JP to verify single-node failure does NOT break the other 2 workers!
                    procs[2].terminate()
                    procs[2].wait(timeout=5)
                    # Force JP node offline lease expiry check or let parallel hit timeout cleanly
                    par = dispatch_parallel_tasks(
                        store,
                        [
                            {"action": "system_info", "require_node_id": node_ids["cn"], "subtask_id": "s_cn"},
                            {"action": "system_info", "require_node_id": node_ids["us"], "subtask_id": "s_us"},
                            {"action": "system_info", "require_node_id": node_ids["jp"], "subtask_id": "s_jp"},
                        ],
                        timeout_s=5.0,
                    )
                    self.assertTrue(par["ok"])
                    self.assertEqual(sorted(par["aggregated"]["succeeded_nodes"]), ["Worker-CN", "Worker-US"])
                    self.assertEqual(len(par["aggregated"]["failed_nodes"]), 1)
                    self.assertEqual(par["aggregated"]["failed_nodes"][0]["node"], "Worker-JP")

                    # 3. Verify distributed tasks persisted honestly
                    tasks = list_distributed_tasks(store, 20)
                    self.assertGreaterEqual(len(tasks), 4)
                    self.assertGreaterEqual(mesh_overview(store, port)["total_nodes"], 4)

                    # 4. Verify unauthorized poll without credential returns 401
                    unauth_code, _ = _http_json(f"{hub_url}/api/gateway/poll", {"wait_s": 0})
                    self.assertEqual(unauth_code, 401)
                finally:
                    for p in procs:
                        if p.poll() is None:
                            p.terminate()
                            try:
                                p.wait(timeout=5)
                            except subprocess.TimeoutExpired:
                                p.kill()
                        if p.stdout:
                            p.stdout.close()
                    httpd.shutdown()
                    httpd.server_close()


if __name__ == "__main__":
    unittest.main()
