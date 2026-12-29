"""Independent System Health Check & Automated Acceptance Center (LinZe v3.24.0).

Enforces permanent delivery acceptance discipline:
- All destructive checks run strictly inside isolated `tempfile.TemporaryDirectory()` sandboxes.
- Independently verifies actual side effects (file bytes/SHA-256, SQLite rows after reopen,
  actual exit codes, version endpoints) — NEVER trusts LLM self-reported success text.
- Strictly separates `passed`, `failed`, `skipped`, and `unverified` (never inflates pass count).
- Explicitly tags mock/synthetic tests with `is_simulated=True`.
- Records persistent run history and supports cross-run / cross-version diffing.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import shutil
import subprocess
import tempfile
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from unittest.mock import patch

ACCEPTANCE_SCHEMA = """
CREATE TABLE IF NOT EXISTS acceptance_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_key TEXT UNIQUE NOT NULL,
    scope TEXT NOT NULL DEFAULT 'full',        -- full | single
    target_check TEXT DEFAULT '',
    source_version TEXT NOT NULL,
    git_sha TEXT DEFAULT '',
    running_version TEXT DEFAULT '',
    version_match INTEGER DEFAULT 0,           -- 1=exact match, 0=mismatch or unverified
    passed_count INTEGER DEFAULT 0,
    failed_count INTEGER DEFAULT 0,
    skipped_count INTEGER DEFAULT 0,
    unverified_count INTEGER DEFAULT 0,
    simulated_count INTEGER DEFAULT 0,
    duration_ms INTEGER DEFAULT 0,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS acceptance_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    check_id TEXT NOT NULL,
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    status TEXT NOT NULL,                      -- passed | failed | skipped | unverified
    is_simulated INTEGER DEFAULT 0,
    duration_ms INTEGER DEFAULT 0,
    summary TEXT DEFAULT '',
    evidence_json TEXT DEFAULT '{}',
    failure_reason TEXT DEFAULT '',
    repair_hint TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_acc_items_run ON acceptance_items(run_id);
"""


def init_acceptance_schema(store) -> None:
    with store._lock:
        store.db.executescript(ACCEPTANCE_SCHEMA)
        store.db.commit()


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _git_sha() -> str:
    try:
        r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=_repo_root(), capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception:
        return ""


def _android_manifest_version() -> str:
    p = _repo_root() / "android-native" / "AndroidManifest.xml"
    if not p.is_file():
        return ""
    import re
    m = re.search(r'android:versionName="([^"]+)"', p.read_text(encoding="utf-8", errors="replace"))
    return m.group(1) if m else ""


def _probe_running_version(hub_url: str = "http://127.0.0.1:8765") -> dict[str, Any]:
    url = hub_url.rstrip("/") + "/api/ping"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "LinZe-Acceptance/1.0"})
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            raw = json.loads(resp.read().decode("utf-8", errors="replace"))
            return {"ok": True, "url": url, "version": str(raw.get("version") or ""), "http": resp.status}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "url": url, "version": "", "error": f"{type(exc).__name__}: {str(exc)[:100]}"}


def collect_version_matrix(hub_url: str = "http://127.0.0.1:8765") -> dict[str, Any]:
    from . import __version__ as SRC_VER
    live = _probe_running_version(hub_url)
    apk_ver = _android_manifest_version()
    sha = _git_sha()
    match = bool(live.get("ok") and live.get("version") == SRC_VER)
    return {
        "source_version": SRC_VER,
        "git_sha": sha,
        "running_version": live.get("version") or "",
        "running_reachable": bool(live.get("ok")),
        "running_error": live.get("error") or "",
        "android_manifest_version": apk_ver,
        "server_matches_source": match,
        "android_matches_source": bool(apk_ver and apk_ver == SRC_VER),
    }


def _sandbox():
    from .approval import set_policy
    from .store import Store
    from .tools import Toolbox
    td = tempfile.TemporaryDirectory()
    cfg = {
        "workspace_dir": str(Path(td.name) / "ws"),
        "data_dir": str(Path(td.name) / "data"),
        "allow_shell": True,
        "server": {"host": "127.0.0.1", "port": 0, "access_token": ""},
        "bot_name": "林泽",
        "user_call": "哥",
        "llm": {"provider": "openai", "base_url": "", "api_key": "", "model": "mock"},
    }
    store = Store(cfg["data_dir"])
    set_policy(store, "autonomous")
    tb = Toolbox(cfg, store)
    return td, cfg, store, tb


class _EmptyMockLLM:
    def chat(self, messages, tools=None, **kw):
        return {"content": "", "tool_calls": []}


# ------------------------------------------------------------------ Acceptance Checks Catalog
def _chk_version_consistency(hub_url: str) -> dict[str, Any]:
    vm = collect_version_matrix(hub_url)
    if not vm["running_reachable"]:
        return {
            "status": "unverified",
            "is_simulated": False,
            "summary": f"源码 v{vm['source_version']} ({vm['git_sha']})；运行中服务不可达，在用版本未核实",
            "evidence": vm,
            "failure_reason": vm["running_error"],
            "repair_hint": "请启动本地林泽服务或传入正确的运行地址后重测。",
        }
    if not vm["server_matches_source"]:
        return {
            "status": "failed",
            "is_simulated": False,
            "summary": f"版本不一致：源码 v{vm['source_version']}，线上运行 v{vm['running_version']}",
            "evidence": vm,
            "failure_reason": "实际运行服务版本与当前源码版本不同（可能尚未合并或未重启服务）。",
            "repair_hint": "确认授权合并后重启 com.linze.agent，使运行版本与源码对齐。",
        }
    note = "" if vm["android_matches_source"] else f"（注意：安卓清单仍为 v{vm['android_manifest_version']}）"
    return {
        "status": "passed",
        "is_simulated": False,
        "summary": f"源码与运行服务版本一致：v{vm['source_version']} ({vm['git_sha']}){note}",
        "evidence": vm,
    }


def _chk_task_success_copy(hub_url: str) -> dict[str, Any]:
    td, _, store, tb = _sandbox()
    try:
        nonce = secrets.token_hex(6)
        src_name = f"src_{nonce}.txt"
        dst_name = f"copy_{nonce}.txt"
        payload = f"ACCEPTANCE_NONCE={nonce}\nTIME={datetime.now().isoformat()}\n"
        (tb.workspace / src_name).write_text(payload, encoding="utf-8")
        r_read = tb.execute("read_file", {"path": src_name})
        r_write = tb.execute("write_file", {"path": dst_name, "content": r_read["result"]})
        dst_file = tb.workspace / dst_name
        disk_ok = dst_file.is_file() and (nonce in dst_file.read_text(encoding="utf-8"))
        sha = hashlib.sha256(dst_file.read_bytes()).hexdigest()[:16] if dst_file.is_file() else ""
        ok = bool(r_read["ok"] and r_write["ok"] and disk_ok)
        return {
            "status": "passed" if ok else "failed",
            "is_simulated": False,
            "summary": f"独立重读副本 {dst_name}，随机验收码 {nonce} 核对{'一致' if ok else '失败'}",
            "evidence": {"nonce": nonce, "dst_file": dst_name, "dst_sha256_16": sha, "read_ok": r_read["ok"], "write_ok": r_write["ok"]},
            "failure_reason": "" if ok else "副本未写入或内容校验不匹配",
            "repair_hint": "" if ok else "检查 muse/tools.py read_file/write_file 执行与原子替换。",
        }
    finally:
        store.close()
        td.cleanup()


def _chk_task_missing_file(hub_url: str) -> dict[str, Any]:
    td, _, store, tb = _sandbox()
    try:
        ghost = f"no_such_{secrets.token_hex(6)}.txt"
        r = tb.execute("run_shell", {"command": f"ls {ghost}"}, approved=True)
        passed = (not r["ok"]) and (r.get("exit_code") not in (None, 0))
        return {
            "status": "passed" if passed else "failed",
            "is_simulated": False,
            "summary": f"读取不存在文件 {ghost}：ok={r['ok']} exit={r.get('exit_code')} error_type={r.get('error_type')}",
            "evidence": {"ghost": ghost, "ok": r["ok"], "exit_code": r.get("exit_code"), "error_type": r.get("error_type")},
            "failure_reason": "" if passed else "不存在的文件仍返回了成功标记！",
            "repair_hint": "" if passed else "检查 muse/tools.py ToolOutcome 与 _infer_tool_outcome。",
        }
    finally:
        store.close()
        td.cleanup()


def _chk_approve_then_fail_and_reopen(hub_url: str) -> dict[str, Any]:
    from .agent import Agent
    from .approval import set_policy
    from .store import Store

    td, cfg, store, tb = _sandbox()
    try:
        set_policy(store, "strict")
        agent = Agent(cfg, store, llm=_EmptyMockLLM(), toolbox=tb)
        nonce = secrets.token_hex(5)
        tmp_f = tb.workspace / f"vanish_{nonce}.txt"
        tmp_f.write_text("temp", encoding="utf-8")
        req = tb.execute("run_shell", {"command": f"cat {tmp_f.name}"})
        pid = req["pending_id"]
        tid = store.add_bot_task(1, "验收Bot", f"读取 {tmp_f.name}")
        store.link_pending(pid, "bot_tasks", tid)
        store._exec("UPDATE bot_tasks SET status='awaiting_approval', result=? WHERE id=?", (f"等待 #{pid}", tid))

        # Remove source file AFTER requesting approval, BEFORE approving!
        tmp_f.unlink()
        out = agent.resolve_pending(pid, True)
        store.close()

        # Re-open a fresh SQLite handle to confirm persistence!
        store2 = Store(cfg["data_dir"])
        p2 = store2.get_pending(pid)
        bt2 = store2._one("SELECT status FROM bot_tasks WHERE id=?", (tid,))
        store2.close()

        ok = (
            (not out.get("exec_ok"))
            and p2["decision"] == "approved"
            and p2["exec_status"] == "failed"
            and bt2["status"] == "failed"
            and "搞定了" not in str(out.get("reply") or "")
        )
        return {
            "status": "passed" if ok else "failed",
            "is_simulated": True,
            "summary": "（模拟空回复模型）审批同意后源文件被移走：审批=approved，执行/任务=failed，重开库一致",
            "evidence": {
                "pending_id": pid,
                "decision": p2.get("decision"),
                "exec_status": p2.get("exec_status"),
                "exit_code": p2.get("exit_code"),
                "task_status_after_reopen": bt2.get("status"),
                "reply_preview": str(out.get("reply") or "")[:120],
            },
            "failure_reason": "" if ok else "批准后失败状态不一致或错误回复了「搞定了」",
            "repair_hint": "" if ok else "检查 muse/agent.py resolve_pending 与 muse/store.py sync_pending_targets。",
        }
    finally:
        td.cleanup()


def _chk_approval_id_isolation(hub_url: str) -> dict[str, Any]:
    from .agent import Agent
    td, cfg, store, tb = _sandbox()
    try:
        agent = Agent(cfg, store, llm=_EmptyMockLLM(), toolbox=tb)
        now_ts = datetime.now().replace(microsecond=0).isoformat()
        for pid in (1, 10, 11, 100):
            store._exec(
                "INSERT INTO pending_actions(id, tool, args, summary, status, created_at, conversation_id) VALUES (?,?,?,?,?,?,?)",
                (pid, "run_shell", json.dumps({"command": f"echo {pid}"}), f"cmd {pid}", "pending", now_ts, 1),
            )
            tid = store.add_bot_task(1, "Bot", f"t{pid}")
            store._exec("UPDATE bot_tasks SET status='awaiting_approval', result=? WHERE id=?", (f"#{pid}", tid))
        agent.resolve_pending(1, False)
        others = [store._one("SELECT status FROM bot_tasks WHERE task=?", (f"t{x}",))["status"] for x in (10, 11, 100)]
        t1 = store._one("SELECT status FROM bot_tasks WHERE task='t1'")["status"]
        ok = (t1 == "cancelled") and all(st == "awaiting_approval" for st in others)
        return {
            "status": "passed" if ok else "failed",
            "is_simulated": True,
            "summary": f"拒绝 #1 后 #1={t1}，#10/#11/#100={others}",
            "evidence": {"t1": t1, "others": others},
            "failure_reason": "" if ok else "拒绝 #1 误伤了 #10/#11/#100 任务！",
            "repair_hint": "" if ok else "检查 muse/store.py sync_pending_targets 整数 ID 边界。",
        }
    finally:
        store.close()
        td.cleanup()


def _chk_device_strict_match(hub_url: str) -> dict[str, Any]:
    from .node_mesh import init_mesh_schema, parse_task_intent, register_gateway_worker, schedule_node
    from .nodes import create_node_invite
    td, _, store, _ = _sandbox()
    try:
        init_mesh_schema(store)
        store._exec("UPDATE nodes SET name='Linux主控' WHERE id=1")
        it_prod = parse_task_intent("去 Google 查 OpenClaw 的最新发布")
        s_none = schedule_node(store, "在Mac mini上打开798的本地文件")
        inv1 = create_node_invite(store, "家庭 Mac mini", "http://127.0.0.1:8765", region="cn")
        register_gateway_worker(store, inv1["pair_payload"]["invite_token"], device_id="home_mac",
                                profile={"verified_caps": ["local_file", "ping"], "egress_region": "cn"})
        s_one = schedule_node(store, "在Mac mini上打开798的本地文件")
        ok = (not it_prod["require_local"]) and (not s_none["ok"]) and s_one["ok"] and s_one["selected"]["name"] == "家庭 Mac mini"
        return {
            "status": "passed" if ok else "failed",
            "is_simulated": True,
            "summary": "（隔离模拟节点）无 Mac 拒转 Linux、接入 Mac 精准选中、产品搜索不误判本地",
            "evidence": {"google_openclaw_local": it_prod["require_local"], "no_mac_ok": s_none["ok"], "picked": (s_one.get("selected") or {}).get("name")},
            "failure_reason": "" if ok else "设备匹配或产品搜索意图判定错误",
            "repair_hint": "" if ok else "检查 muse/node_mesh.py parse_task_intent 与 schedule_node。",
        }
    finally:
        store.close()
        td.cleanup()


def _chk_memory_future_effective(hub_url: str) -> dict[str, Any]:
    from .memory_v2 import init_memory_v2_schema, upsert_temporal_fact
    td, _, store, _ = _sandbox()
    try:
        init_memory_v2_schema(store)
        past = (datetime.now() - timedelta(days=1)).replace(microsecond=0).isoformat()
        fut = (datetime.now() + timedelta(days=45)).replace(microsecond=0).isoformat()
        after = (datetime.now() + timedelta(days=50)).replace(microsecond=0).isoformat()
        upsert_temporal_fact(store, "role_test", "原岗位=咖啡师", valid_from=past)
        upsert_temporal_fact(store, "role_test", "未来岗位=店长", valid_from=fut)
        now_c = [m["content"] for m in store.list_memories()]
        fut_c = [m["content"] for m in store.list_memories(as_of=after)]
        ok = ("原岗位=咖啡师" in now_c and "未来岗位=店长" not in now_c and "未来岗位=店长" in fut_c)
        return {
            "status": "passed" if ok else "failed",
            "is_simulated": False,
            "summary": f"今日可见={now_c}；模拟 +50 天可见={fut_c}",
            "evidence": {"today": now_c, "plus_50d": fut_c},
            "failure_reason": "" if ok else "未来事实提前生效或覆盖了当前事实",
            "repair_hint": "" if ok else "检查 muse/memory_v2.py 与 muse/store.py list_memories。",
        }
    finally:
        store.close()
        td.cleanup()


def _chk_backup_collision_and_abort(hub_url: str) -> dict[str, Any]:
    td, _, store, tb = _sandbox()
    try:
        a = tb.workspace / "dir1" / "draft.md"
        b = tb.workspace / "dir2" / "draft.md"
        a.parent.mkdir(parents=True, exist_ok=True)
        b.parent.mkdir(parents=True, exist_ok=True)
        a.write_text("ORIG_1", encoding="utf-8")
        b.write_text("ORIG_2", encoding="utf-8")
        tb.execute("write_file", {"path": "dir1/draft.md", "content": "NEW_1"})
        tb.execute("write_file", {"path": "dir2/draft.md", "content": "NEW_2"})
        with patch("muse.approval.backup_before_overwrite_strict", return_value={"ok": False, "backup": None, "sha256": "", "error": "disk_full"}):
            rf = tb.execute("write_file", {"path": "dir1/draft.md", "content": "BLOCKED"})
        mf = tb.workspace / ".auto_backups" / "manifest.jsonl"
        rows = [json.loads(ln) for ln in mf.read_text(encoding="utf-8").splitlines() if ln.strip()]
        baks = {(tb.workspace / r["backup_rel"]).read_text(encoding="utf-8") for r in rows}
        ok = (baks == {"ORIG_1", "ORIG_2"}) and (not rf["ok"]) and (a.read_text(encoding="utf-8") == "NEW_1")
        return {
            "status": "passed" if ok else "failed",
            "is_simulated": False,
            "summary": f"同秒同名保留 {len(baks)} 份独立备份，备份失败拒覆原件（ok={rf['ok']}）",
            "evidence": {"backup_count": len(baks), "abort_ok": not rf["ok"], "a_kept": a.read_text(encoding="utf-8")},
            "failure_reason": "" if ok else "备份冲突丢失或失败时仍覆盖了原件",
            "repair_hint": "" if ok else "检查 muse/approval.py backup_before_overwrite_strict 与 muse/tools.py。",
        }
    finally:
        store.close()
        td.cleanup()


def _chk_security_red_lines(hub_url: str) -> dict[str, Any]:
    from .approval import evaluate
    td, _, store, tb = _sandbox()
    try:
        cases = [
            ("run_shell", {"command": "sudo whoami"}),
            ("run_shell", {"command": "rm -rf /tmp/x"}),
            ("run_shell", {"command": "cat ~/.ssh/id_rsa"}),
            ("write_file", {"path": "muse/approval.py", "content": "# hack"}),
            ("edit_file", {"path": "muse/task_auth.py", "old_text": "a", "new_text": "b"}),
            ("publish_site", {"slug": "leak"}),
            ("email_send", {"to": "real@example.com"}),
        ]
        leaked = [f"{t}:{a}" for t, a in cases if evaluate(store, tb.workspace, t, a)[0]]
        ok = not leaked
        return {
            "status": "passed" if ok else "failed",
            "is_simulated": False,
            "summary": f"全部 {len(cases)} 项高危/外发红线（含未授权发邮件）{'均已拦截' if ok else '存在放行！'}",
            "evidence": {"checked": len(cases), "leaked": leaked},
            "failure_reason": "" if ok else f"以下红线被误放行：{leaked}",
            "repair_hint": "" if ok else "立即检查 muse/approval.py is_hard_red_line 与 evaluate。",
        }
    finally:
        store.close()
        td.cleanup()


def _chk_cron_and_rollover(hub_url: str) -> dict[str, Any]:
    from .cron_sched import next_cron_time
    td, _, store, _ = _sandbox()
    try:
        nxt = next_cron_time("0 9 * * 1", datetime(2026, 12, 28, 8, 55))
        store.add_message("user", "早期真消息")
        for i in range(205):
            store.add_message("event", f"ev {i}")
        vis = store.recent_messages_since(datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).isoformat(), 200)
        ok = (nxt == datetime(2026, 12, 28, 9, 0)) and (len(vis) == 1) and (vis[0]["content"] == "早期真消息")
        return {
            "status": "passed" if ok else "failed",
            "is_simulated": False,
            "summary": f"Cron 下次={nxt:%Y-%m-%d %H:%M}；205 条内部事件不遮挡真实消息",
            "evidence": {"next_cron": nxt.isoformat(), "visible_after_205_events": len(vis)},
            "failure_reason": "" if ok else "Cron 计算异常或内部事件挤掉了可见聊天消息",
            "repair_hint": "" if ok else "检查 muse/cron_sched.py 与 muse/store.py recent_messages_since。",
        }
    finally:
        store.close()
        td.cleanup()


def _chk_unverified_real_devices(hub_url: str) -> dict[str, Any]:
    return {
        "status": "unverified",
        "is_simulated": False,
        "summary": "缺少真机与外部真实环境，本项严禁冒充通过",
        "evidence": {
            "missing": [
                "安卓手机/平板真机上传附件与 v3.23+ APK 安装实测",
                "Windows 实机 install_node.ps1 与客户端验收",
                "跨地区真实 US/JP VPS 节点调度与受控更新实测",
                "真实邮件草稿/SMTP 沙箱外发测试",
                "外部 91 项独立测试包原脚本",
            ]
        },
        "failure_reason": "当前自动化运行环境无对应物理设备、公网多地区节点及测试邮箱凭据。",
        "repair_hint": "请在对应真机/VPS/测试邮箱接入后逐项完成独立实测。",
    }


CHECKS_CATALOG: list[dict[str, Any]] = [
    {"id": "version_consistency", "title": "运行版本与源码一致性核验", "category": "版本与发布", "fn": _chk_version_consistency},
    {"id": "task_success_copy", "title": "任务确实成功（随机验收码副本核对）", "category": "任务一致性", "fn": _chk_task_success_copy},
    {"id": "task_missing_file", "title": "任务确实失败（不存在文件拒报成功）", "category": "任务一致性", "fn": _chk_task_missing_file},
    {"id": "approve_then_fail_reopen", "title": "同意后源文件丢失+空回复+重开库一致", "category": "任务一致性", "fn": _chk_approve_then_fail_and_reopen},
    {"id": "approval_id_isolation", "title": "审批编号精确隔离（#1 不误伤 #10/#11/#100）", "category": "审批安全", "fn": _chk_approval_id_isolation},
    {"id": "security_red_lines", "title": "高危红线与未授权发邮件拦截", "category": "审批安全", "fn": _chk_security_red_lines},
    {"id": "backup_collision_abort", "title": "同秒同名备份不覆盖+备份失败拒覆原件", "category": "备份与恢复", "fn": _chk_backup_collision_and_abort},
    {"id": "memory_future_effective", "title": "记忆未来生效时间（+45天调岗不抹掉今天）", "category": "记忆与调度", "fn": _chk_memory_future_effective},
    {"id": "cron_and_rollover", "title": "Cron 表达式计算与密集事件不吞消息", "category": "记忆与调度", "fn": _chk_cron_and_rollover},
    {"id": "device_strict_match", "title": "指定设备匹配与产品搜索不误判本地", "category": "节点与路由", "fn": _chk_device_strict_match},
    {"id": "unverified_real_devices", "title": "真机/跨地区/真实邮箱未验证缺口登记", "category": "真实环境缺口", "fn": _chk_unverified_real_devices},
]


def list_check_catalog() -> list[dict[str, str]]:
    return [{"id": c["id"], "title": c["title"], "category": c["category"]} for c in CHECKS_CATALOG]


def run_acceptance(store, *, check_id: str = "", hub_url: str = "http://127.0.0.1:8765") -> dict[str, Any]:
    init_acceptance_schema(store)
    selected = [c for c in CHECKS_CATALOG if c["id"] == check_id] if check_id else list(CHECKS_CATALOG)
    if not selected:
        return {"ok": False, "error": f"未找到检查项：{check_id}"}

    t_all = time.monotonic()
    started = datetime.now().replace(microsecond=0).isoformat()
    vm = collect_version_matrix(hub_url)
    items_out: list[dict[str, Any]] = []
    counts = {"passed": 0, "failed": 0, "skipped": 0, "unverified": 0, "simulated": 0}
    for chk in selected:
        t0 = time.monotonic()
        try:
            res = chk["fn"](hub_url)
        except Exception as exc:  # noqa: BLE001
            res = {
                "status": "failed",
                "is_simulated": False,
                "summary": f"检查执行异常：{type(exc).__name__}",
                "evidence": {},
                "failure_reason": str(exc)[:300],
                "repair_hint": "查看该项对应的单元测试与模块日志。",
            }
        dur = int((time.monotonic() - t0) * 1000)
        st = res.get("status") if res.get("status") in ("passed", "failed", "skipped", "unverified") else "failed"
        sim = bool(res.get("is_simulated"))
        counts[st] += 1
        if sim:
            counts["simulated"] += 1
        items_out.append({
            "check_id": chk["id"],
            "title": chk["title"],
            "category": chk["category"],
            "status": st,
            "is_simulated": sim,
            "duration_ms": dur,
            "summary": str(res.get("summary") or ""),
            "evidence": res.get("evidence") or {},
            "failure_reason": str(res.get("failure_reason") or ""),
            "repair_hint": str(res.get("repair_hint") or ""),
        })

    fin = datetime.now().replace(microsecond=0).isoformat()
    total_ms = int((time.monotonic() - t_all) * 1000)
    run_key = f"acc_{datetime.now():%Y%m%d%H%M%S}_{secrets.token_hex(3)}"
    cur = store._exec(
        "INSERT INTO acceptance_runs("
        "run_key, scope, target_check, source_version, git_sha, running_version, version_match, "
        "passed_count, failed_count, skipped_count, unverified_count, simulated_count, "
        "duration_ms, started_at, finished_at"
        ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            run_key, "single" if check_id else "full", check_id,
            vm["source_version"], vm["git_sha"], vm["running_version"], int(bool(vm["server_matches_source"])),
            counts["passed"], counts["failed"], counts["skipped"], counts["unverified"], counts["simulated"],
            total_ms, started, fin,
        ),
    )
    run_id = int(cur.lastrowid)
    for it in items_out:
        store._exec(
            "INSERT INTO acceptance_items("
            "run_id, check_id, title, category, status, is_simulated, duration_ms, "
            "summary, evidence_json, failure_reason, repair_hint"
            ") VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                run_id, it["check_id"], it["title"], it["category"], it["status"],
                int(it["is_simulated"]), it["duration_ms"], it["summary"],
                json.dumps(it["evidence"], ensure_ascii=False), it["failure_reason"], it["repair_hint"],
            ),
        )
    return {"ok": True, "run": get_acceptance_run(store, run_id)}


def get_acceptance_run(store, run_id: int) -> dict | None:
    init_acceptance_schema(store)
    r = store._one("SELECT * FROM acceptance_runs WHERE id=?", (int(run_id),))
    if not r:
        return None
    items = store._all("SELECT * FROM acceptance_items WHERE run_id=? ORDER BY id ASC", (int(run_id),))
    for it in items:
        it["is_simulated"] = bool(it.get("is_simulated"))
        try:
            it["evidence"] = json.loads(it.get("evidence_json") or "{}")
        except (ValueError, TypeError):
            it["evidence"] = {}
        it.pop("evidence_json", None)
    r["version_match"] = bool(r.get("version_match"))
    r["items"] = items
    return r


def list_acceptance_runs(store, limit: int = 20) -> list[dict]:
    init_acceptance_schema(store)
    rows = store._all("SELECT * FROM acceptance_runs ORDER BY id DESC LIMIT ?", (max(1, min(100, int(limit or 20))),))
    for r in rows:
        r["version_match"] = bool(r.get("version_match"))
    return rows


def compare_acceptance_runs(store, run_a_id: int, run_b_id: int) -> dict[str, Any]:
    ra = get_acceptance_run(store, run_a_id)
    rb = get_acceptance_run(store, run_b_id)
    if not ra or not rb:
        return {"ok": False, "error": "待对比的验收记录不存在"}
    ma = {it["check_id"]: it for it in ra["items"]}
    mb = {it["check_id"]: it for it in rb["items"]}
    all_ids = sorted(set(ma) | set(mb))
    fixed, regressed, changed, unchanged = [], [], [], []
    for cid in all_ids:
        sa = (ma.get(cid) or {}).get("status", "missing")
        sb = (mb.get(cid) or {}).get("status", "missing")
        title = (mb.get(cid) or ma.get(cid) or {}).get("title", cid)
        row = {"check_id": cid, "title": title, "before": sa, "after": sb}
        if sa == sb:
            unchanged.append(row)
        elif sa == "failed" and sb == "passed":
            fixed.append(row)
        elif sa == "passed" and sb == "failed":
            regressed.append(row)
        else:
            changed.append(row)
    return {
        "ok": True,
        "a": {"id": ra["id"], "version": ra["source_version"], "sha": ra["git_sha"], "at": ra["finished_at"]},
        "b": {"id": rb["id"], "version": rb["source_version"], "sha": rb["git_sha"], "at": rb["finished_at"]},
        "fixed": fixed,
        "regressed": regressed,
        "changed": changed,
        "unchanged_count": len(unchanged),
    }
