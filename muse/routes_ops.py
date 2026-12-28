"""Modular route handlers extracted from server.py (jobs, approval, compaction, handover, vault)."""
from __future__ import annotations

import base64
import json


def _qint(q: dict, name: str, default: int = 0) -> int:
    try:
        raw = (q.get(name) or [str(default)])[0]
        return int(raw) if raw != "" else default
    except (ValueError, TypeError):
        return default


def handle_ops_get(path: str, q: dict, cfg: dict, store, agent) -> tuple[int, dict] | None:
    """Return (http_code, payload) if path belongs to ops routes, else None."""
    if path == "/api/jobs":
        from .jobs import list_jobs, queue_stats
        status = (q.get("status") or [""])[0]
        limit = max(1, min(200, _qint(q, "limit", 40)))
        return 200, {"ok": True, "stats": queue_stats(store), "jobs": list_jobs(store, status, limit)}
    if path == "/api/jobs/get":
        from .jobs import get_job
        j = get_job(store, _qint(q, "id", 0))
        return (200, {"ok": True, "job": j}) if j else (404, {"ok": False, "error": "任务不存在"})
    if path == "/api/approval":
        from .approval import MODE_LABELS, approval_audit_summary, get_logs, get_policy, list_always_allow
        mode = get_policy(store)
        return 200, {
            "ok": True,
            "mode": mode,
            "label": MODE_LABELS.get(mode, mode),
            "modes": [{"id": k, "label": v} for k, v in MODE_LABELS.items()],
            "always_allow": list_always_allow(store),
            "logs": get_logs(store, 30),
            "audit": approval_audit_summary(store),
        }
    if path == "/api/approval/audit":
        from .approval import approval_audit_summary
        return 200, approval_audit_summary(store)
    if path == "/api/cron":
        from .cron_sched import list_cron_jobs, list_cron_runs
        return 200, {"ok": True, "jobs": list_cron_jobs(store), "runs": list_cron_runs(store, "", 30)}
    if path == "/api/cron/runs":
        from .cron_sched import list_cron_runs
        return 200, {"ok": True, "runs": list_cron_runs(store, (q.get("job_id") or [""])[0], _qint(q, "limit", 40))}
    if path == "/api/approval/always_allow":
        from .approval import MAX_ALWAYS_ALLOW, list_always_allow
        return 200, {"ok": True, "limit": MAX_ALWAYS_ALLOW, "rules": list_always_allow(store)}
    if path == "/api/context/budget":
        cid = _qint(q, "conversation_id", _qint(q, "cid", 1))
        return 200, agent.context_budget(cid)
    if path == "/api/handover":
        from .handover import list_handovers
        return 200, {"handovers": list_handovers(store)}
    if path == "/api/handover/snapshots":
        from .handover_sync import list_handover_snapshots
        aid = (q.get("agent_id") or [""])[0].strip()
        return 200, {"ok": True, "snapshots": list_handover_snapshots(store, aid, _qint(q, "limit", 20))}
    if path == "/api/a2a":
        from .a2a import list_tasks
        return 200, {"ok": True, "tasks": list_tasks(store, (q.get("status") or [""])[0])}
    if path == "/api/vault":
        from .vault import list_items
        return 200, {"items": list_items(store)}
    if path == "/api/clarify":
        from .clarify import list_pending_clarifications
        cid = _qint(q, "cid", _qint(q, "conversation_id", 0))
        return 200, {"ok": True, "clarifications": list_pending_clarifications(store, cid or None)}
    if path == "/api/mcp/servers":
        from .mcp_client import public_servers
        routing_cfg = cfg.get("routing") or {}
        mcp_override = store.get_setting("routing_overrides", {}) or {}
        return 200, {
            "ok": True,
            "servers": public_servers(store),
            "mcp_lazy": bool(mcp_override.get("mcp_lazy", routing_cfg.get("mcp_lazy", False))),
            "mcp_direct_limit": int(mcp_override.get("mcp_direct_limit", routing_cfg.get("mcp_direct_limit", 12))),
        }
    if path == "/api/hooks":
        from .hooks import HOOK_EVENTS, get_hooks
        return 200, {"ok": True, "events": list(HOOK_EVENTS), "hooks": get_hooks(store)}
    if path == "/api/conversations/export":
        from .hooks import export_conversation_markdown
        cid = _qint(q, "cid", _qint(q, "conversation_id", 1))
        md = export_conversation_markdown(store, cid, bot_name=str(cfg.get("bot_name") or "林泽"))
        return 200, {"ok": True, "conversation_id": cid, "markdown": md}
    if path == "/api/feishu/status":
        from .feishu import feishu_status
        br = getattr(agent, "feishu_bridge", None)
        return 200, {"ok": True, "cli": feishu_status(), "bridge": br.status() if br else {"running": False}}
    if path == "/api/acceptance":
        from .acceptance import collect_version_matrix, get_acceptance_run, list_acceptance_runs, list_check_catalog
        port = int((cfg.get("server") or {}).get("port") or 8765)
        if port <= 0:
            port = 8765
        hub_url = f"http://127.0.0.1:{port}"
        hist = list_acceptance_runs(store, _qint(q, "limit", 20))
        latest = get_acceptance_run(store, hist[0]["id"]) if hist else None
        return 200, {
            "ok": True,
            "catalog": list_check_catalog(),
            "versions": collect_version_matrix(hub_url),
            "latest": latest,
            "history": hist,
        }
    if path == "/api/acceptance/history":
        from .acceptance import list_acceptance_runs
        return 200, {"ok": True, "history": list_acceptance_runs(store, _qint(q, "limit", 20))}
    if path == "/api/acceptance/run":
        from .acceptance import get_acceptance_run
        run = get_acceptance_run(store, _qint(q, "id", 0))
        return (200, {"ok": True, "run": run}) if run else (404, {"ok": False, "error": "验收记录不存在"})
    if path == "/api/acceptance/compare":
        from .acceptance import compare_acceptance_runs
        res = compare_acceptance_runs(store, _qint(q, "a", 0), _qint(q, "b", 0))
        return (200 if res.get("ok") else 404), res
    return None


def handle_ops_post(path: str, body: dict, cfg: dict, store, agent) -> tuple[int, dict] | None:
    """Return (http_code, payload) if path belongs to ops POST routes, else None."""
    if path == "/api/jobs/enqueue":
        from .jobs import enqueue, queue_stats
        kind = str(body.get("kind") or "bot_task").strip()
        cid = int(body.get("conversation_id") or 1)
        if kind == "bot_task":
            ref = body.get("bot_id") if body.get("bot_id") is not None else body.get("bot_name")
            if isinstance(ref, (int, float)) or (isinstance(ref, str) and ref.isdigit()):
                b = store.get_bot(int(ref))
            else:
                b = store.get_bot_by_name(str(ref or ""))
            if not b:
                return 404, {"ok": False, "error": "目标 Bot 不存在"}
            task = str(body.get("task") or "").strip()
            if not task:
                return 400, {"ok": False, "error": "任务不能为空"}
            job = enqueue(
                store, "bot_task", str(body.get("title") or task[:80]),
                {"bot_name": b["name"], "task": task, "context": str(body.get("context") or "")},
                conversation_id=cid, bot_id=b["id"], bot_name=b["name"],
            )
        elif kind == "handover":
            aid = str(body.get("agent_id") or "").strip().lower()
            if not aid:
                return 400, {"ok": False, "error": "缺少 agent_id"}
            job = enqueue(
                store, "handover", f"交接本机 Agent：{aid}",
                {"agent_id": aid}, conversation_id=cid, bot_name=aid,
            )
        else:
            return 400, {"ok": False, "error": f"不支持的任务类型：{kind}"}
        jw = getattr(agent, "job_worker", None)
        if jw is not None:
            jw.wake()
        return 200, {"ok": True, "job": job, "stats": queue_stats(store)}
    if path == "/api/jobs/cancel":
        from .jobs import cancel_job, queue_stats
        res = cancel_job(store, int(body["id"]))
        return (200 if res.get("ok") else 400), {**res, "stats": queue_stats(store)}
    if path == "/api/jobs/retry":
        from .jobs import queue_stats, retry_job
        res = retry_job(store, int(body["id"]))
        jw = getattr(agent, "job_worker", None)
        if res.get("ok") and jw is not None:
            jw.wake()
        return (200 if res.get("ok") else 400), {**res, "stats": queue_stats(store)}
    if path == "/api/jobs/steer":
        from .jobs import queue_stats, steer_job
        res = steer_job(store, int(body["id"]), str(body.get("note") or body.get("context") or ""))
        return (200 if res.get("ok") else 400), {**res, "stats": queue_stats(store)}
    if path == "/api/approval/set":
        from .approval import set_policy
        res = set_policy(store, str(body.get("mode") or ""))
        return (200 if res.get("ok") else 400), res
    if path == "/api/approval/always_allow/add":
        from .approval import grant_always_allow
        res = grant_always_allow(
            store, str(body.get("tool") or ""), body.get("args") or {}, str(body.get("summary") or "")
        )
        return (200 if res.get("ok") else 400), res
    if path == "/api/approval/always_allow/revoke":
        from .approval import revoke_always_allow
        res = revoke_always_allow(store, str(body.get("key") or ""))
        return 200, res
    if path == "/api/approval/scoped_rules/add":
        from .task_auth import grant_scoped_rule
        res = grant_scoped_rule(
            store,
            str(body.get("rule_type") or "long_term"),
            tool=str(body.get("tool") or "*"),
            action=str(body.get("action") or "*"),
            resource_scope=str(body.get("resource_scope") or "*"),
            max_risk=str(body.get("max_risk") or "L1"),
            task_id=str(body.get("task_id") or ""),
            conversation_id=int(body["conversation_id"]) if body.get("conversation_id") is not None else None,
            ttl_minutes=int(body.get("ttl_minutes") or 0),
            label=str(body.get("label") or ""),
        )
        return (200 if res.get("ok") else 400), res
    if path == "/api/approval/scoped_rules/revoke":
        from .task_auth import revoke_scoped_rule
        ok = revoke_scoped_rule(store, int(body["id"]))
        return 200, {"ok": ok}
    if path == "/api/approval/grant/revoke":
        from .task_auth import close_task_grant
        ok = close_task_grant(store, str(body.get("task_id") or ""), "cancelled")
        return 200, {"ok": ok}
    if path == "/api/cron/add":
        from .cron_sched import create_cron_job
        res = create_cron_job(
            store,
            str(body.get("name") or ""),
            str(body.get("payload_text") or body.get("task") or ""),
            schedule_kind=str(body.get("schedule_kind") or "cron"),
            expr=str(body.get("expr") or ""),
            every_seconds=int(body.get("every_seconds") or 0),
            at_iso=str(body.get("at_iso") or ""),
            tz=str(body.get("tz") or "Asia/Shanghai"),
            payload_kind=str(body.get("payload_kind") or "bot_task"),
            target_bot=str(body.get("target_bot") or ""),
            enabled=bool(body.get("enabled", True)),
            misfire_policy=str(body.get("misfire_policy") or "skip"),
        )
        return (200 if res.get("ok") else 400), res
    if path == "/api/cron/toggle":
        from .cron_sched import update_cron_job
        res = update_cron_job(store, str(body.get("id") or ""), enabled=bool(body.get("enabled", True)))
        return (200 if res.get("ok") else 404), res
    if path == "/api/cron/delete":
        from .cron_sched import delete_cron_job
        return 200, {"ok": delete_cron_job(store, str(body.get("id") or ""))}
    if path == "/api/cron/run":
        from .cron_sched import run_cron_job_now
        res = run_cron_job_now(store, agent, str(body.get("id") or ""), async_run=bool(body.get("async", True)))
        return (200 if res.get("ok") else 400), res
    if path == "/api/cron/import_openclaw":
        from .cron_sched import import_openclaw_cron_jobs
        res = import_openclaw_cron_jobs(store, body.get("path") or None, enable_imported=bool(body.get("enable", False)))
        return (200 if res.get("ok") else 400), res
    if path == "/api/storage/maintain":
        # Safe SQLite maintenance (adapted from Hermes session_retention.py): VACUUM only when freelist >= 25% or forced
        force = bool(body.get("force", False))
        with store._lock:
            pages = store.db.execute("PRAGMA page_count").fetchone()[0] or 0
            freelist = store.db.execute("PRAGMA freelist_count").fetchone()[0] or 0
            ratio = round((freelist / pages), 4) if pages > 0 else 0.0
            vacuumed = False
            if force or ratio >= 0.25:
                store.db.execute("VACUUM")
                vacuumed = True
                pages = store.db.execute("PRAGMA page_count").fetchone()[0] or 0
                freelist = store.db.execute("PRAGMA freelist_count").fetchone()[0] or 0
        db_bytes = store.path.stat().st_size if store.path.exists() else 0
        return 200, {
            "ok": True,
            "pages": pages,
            "freelist": freelist,
            "freelist_ratio": ratio,
            "vacuumed": vacuumed,
            "db_bytes": db_bytes,
        }
    if path == "/api/conversations/compact":
        cid = int(body.get("conversation_id") or body.get("id") or 1)
        keep = int(body.get("keep_recent") or 10)
        res = agent.compact_conversation(cid, keep_recent=keep)
        return (200 if res.get("ok") else 400), res
    if path == "/api/handover/scan":
        from .handover import scan_and_register
        return 200, {"ok": True, "handovers": scan_and_register(store)}
    if path == "/api/handover/status":
        from .handover import list_handovers, set_handover_status
        ok = set_handover_status(store, str(body.get("agent_id") or ""), str(body.get("status") or ""))
        return (200 if ok else 400), {"ok": ok, "handovers": list_handovers(store)}
    if path == "/api/handover/digest":
        from .handover import run_handover_digest
        res = run_handover_digest(store, str(body.get("agent_id") or ""))
        return (200 if res.get("ok") else 400), res
    if path == "/api/handover/assign":
        from .handover import assign_handover_to_bot, auto_assign_handover
        aid = str(body.get("agent_id") or "")
        if body.get("auto"):
            res = auto_assign_handover(store, aid)
        else:
            bid = int(body["bot_id"]) if body.get("bot_id") else None
            res = assign_handover_to_bot(store, aid, bid, str(body.get("new_bot_name") or ""))
        return (200 if res.get("ok") else 400), res
    if path == "/api/handover/diff":
        from .handover_sync import preview_handover_diff
        res = preview_handover_diff(store, str(body.get("agent_id") or ""))
        return (200 if res.get("ok") else 400), res
    if path == "/api/handover/sync":
        from .handover_sync import apply_handover_snapshot, list_handover_snapshots
        aid = str(body.get("agent_id") or "")
        res = apply_handover_snapshot(store, aid, dry_run=bool(body.get("dry_run", False)))
        if res.get("ok") and not res.get("dry_run"):
            res["snapshots"] = list_handover_snapshots(store, aid, 10)
        return (200 if res.get("ok") else 400), res
    if path == "/api/handover/rollback":
        from .handover_sync import rollback_handover_snapshot
        res = rollback_handover_snapshot(store, int(body["snapshot_id"]))
        return (200 if res.get("ok") else 400), res
    if path == "/api/import/preview":
        from .importer import preview_import, preview_import_zip
        try:
            fname = str(body.get("filename") or "")
            if body.get("content_b64"):
                raw = base64.b64decode(body["content_b64"])
                return 200, preview_import_zip(raw, fname)
            return 200, preview_import(str(body.get("content") or ""), fname)
        except (ValueError, json.JSONDecodeError) as e:
            return 400, {"error": f"解析失败：{e}"}
    if path == "/api/import/commit":
        from .importer import commit_import, commit_import_zip
        try:
            fname = str(body.get("filename") or "")
            save_m = bool(body.get("save_memories", True))
            t_bid = int(body["target_bot_id"]) if body.get("target_bot_id") else None
            new_b = str(body.get("create_bot_name") or "").strip()
            auto_a = bool(body.get("auto_assign", True))
            if body.get("content_b64"):
                raw = base64.b64decode(body["content_b64"])
                return 200, commit_import_zip(store, raw, fname, save_m, t_bid, new_b, auto_a)
            return 200, commit_import(
                store, str(body.get("content") or ""), fname, save_m, t_bid, new_b, auto_a)
        except (ValueError, json.JSONDecodeError) as e:
            return 400, {"error": f"导入失败：{e}"}
    if path == "/api/a2a/dispatch":
        from .a2a import create_task
        t = create_task(store, str(body.get("target_agent") or ""), str(body.get("objective") or ""),
                        str(body.get("constraints") or ""), str(body.get("acceptance_criteria") or ""))
        return 200, {"ok": True, "task": t}
    if path == "/api/a2a/submit":
        from .a2a import submit_result
        res = submit_result(store, int(body["id"]), str(body.get("result_summary") or ""), body.get("artifacts") or [])
        return (200 if res.get("ok") else 404), res
    if path == "/api/a2a/verify":
        from .a2a import verify_task
        res = verify_task(store, int(body["id"]), bool(body.get("accepted")), str(body.get("verification_note") or ""))
        return (200 if res.get("ok") else 404), res
    if path == "/api/vault/add":
        from .vault import add_item, list_items
        res = add_item(store, cfg["data_dir"], str(body.get("name") or ""),
                       str(body.get("secret") or ""), str(body.get("category") or "password"),
                       str(body.get("username") or ""), str(body.get("note") or ""))
        if not res.get("ok"):
            return 400, res
        if body.get("notify_chat"):
            uname = f"，账号：{res['username']}" if res.get("username") else ""
            store.add_message(
                "assistant",
                f"🔒 已安全存入凭据保险箱：「{res['name']}」{uname}（密码/密钥已加密保存，未进入对话记录或大模型）",
                conversation_id=int(body.get("conversation_id") or 1),
            )
        return 200, {**res, "items": list_items(store)}
    if path == "/api/vault/reveal":
        from .vault import reveal_item
        res = reveal_item(store, cfg["data_dir"], int(body["id"]))
        return (200 if res.get("ok") else 404), res
    if path == "/api/vault/delete":
        from .vault import delete_item, list_items
        return 200, {"ok": delete_item(store, int(body["id"])), "items": list_items(store)}
    if path == "/api/clarify/resolve":
        res = agent.continue_after_clarify(
            int(body["id"]),
            answers=body.get("answers") or {},
            cancelled=bool(body.get("cancelled") or body.get("cancel")),
        )
        return (200 if res.get("ok") else 400), res
    if path == "/api/mcp/servers/add":
        from .mcp_client import add_server, sync_mcp_tools
        res = add_server(
            store,
            str(body.get("name") or ""),
            str(body.get("transport") or "http"),
            command=str(body.get("command") or ""),
            args=body.get("args"),
            env=body.get("env") if isinstance(body.get("env"), dict) else None,
            url=str(body.get("url") or ""),
            headers=body.get("headers") if isinstance(body.get("headers"), dict) else None,
            auth_token=str(body.get("auth_token") or ""),
            require_approval=bool(body.get("require_approval", True)),
        )
        if res.get("ok"):
            sync_mcp_tools(agent.tools, store)
        return (200 if res.get("ok") else 400), res
    if path == "/api/mcp/servers/update":
        from .mcp_client import sync_mcp_tools, update_server
        res = update_server(
            store,
            str(body.get("id") or ""),
            name=body.get("name"),
            enabled=body.get("enabled"),
            require_approval=body.get("require_approval"),
            url=body.get("url"),
            auth_token=body.get("auth_token"),
        )
        if res.get("ok"):
            sync_mcp_tools(agent.tools, store)
        return (200 if res.get("ok") else 404), res
    if path == "/api/mcp/servers/delete":
        from .mcp_client import delete_server, sync_mcp_tools
        res = delete_server(store, str(body.get("id") or ""))
        sync_mcp_tools(agent.tools, store)
        return 200, res
    if path == "/api/mcp/servers/refresh":
        from .mcp_client import refresh_server
        res = refresh_server(store, str(body.get("id") or ""), toolbox=agent.tools)
        return (200 if res.get("ok") else 502), res
    if path == "/api/mcp/routing":
        cur = store.get_setting("routing_overrides", {}) or {}
        if "mcp_lazy" in body:
            cur["mcp_lazy"] = bool(body["mcp_lazy"])
        if "mcp_direct_limit" in body:
            cur["mcp_direct_limit"] = max(0, min(200, int(body["mcp_direct_limit"])))
        store.set_setting("routing_overrides", cur)
        return 200, {"ok": True, **cur}
    if path == "/api/hooks/save":
        from .hooks import save_hooks
        res = save_hooks(store, body.get("hooks") if isinstance(body.get("hooks"), dict) else {})
        return (200 if res.get("ok") else 400), res
    if path == "/api/hooks/test":
        from .hooks import run_hooks
        ev = str(body.get("event") or "Stop")
        cid = int(body.get("conversation_id") or 1)
        res = run_hooks(store, ev, {"test": True}, conversation_id=cid,
                        workspace=agent.tools.workspace, persist_notices=bool(body.get("persist", False)))
        return 200, {"ok": True, **res}
    if path == "/api/acceptance/run":
        from .acceptance import run_acceptance
        port = int((cfg.get("server") or {}).get("port") or 8765)
        if port <= 0:
            port = 8765
        hub_url = f"http://127.0.0.1:{port}"
        res = run_acceptance(store, check_id=str(body.get("check_id") or "").strip(), hub_url=hub_url)
        return (200 if res.get("ok") else 400), res
    return None
