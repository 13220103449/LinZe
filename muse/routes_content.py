"""Modular route handlers for notes, moments, assets, Echo, routing, nodes, evolve, and LLM pool."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path


def _qint(q: dict, name: str, default: int = 0) -> int:
    try:
        raw = (q.get(name) or [str(default)])[0]
        return int(raw) if raw != "" else default
    except (ValueError, TypeError):
        return default


def handle_content_get(path: str, q: dict, cfg: dict, store, agent) -> tuple[int, dict] | None:
    if path == "/api/notes":
        from .journal import list_notes
        return 200, {"notes": list_notes(store, (q.get("kind") or [""])[0] or None)}
    if path == "/api/moments":
        from .journal import list_moments
        return 200, {"moments": list_moments(store, (q.get("kind") or [""])[0] or None)}
    if path == "/api/assets":
        from .assets import audit_assets, list_assets
        return 200, {"assets": list_assets(store), "audit": audit_assets(store)}
    if path == "/api/echo/books":
        from .echo_api import list_books
        return 200, {"books": list_books(store)}
    if path == "/api/echo/recap":
        from .echo_api import anti_spoiler_recap
        rec = anti_spoiler_recap(store, _qint(q, "book_id", 0))
        return (200, rec) if rec else (404, {"error": "书籍不存在"})
    if path == "/api/external_ais":
        from .ext_tools import detect_external_ais
        return 200, {"clis": detect_external_ais()}
    if path == "/api/routing":
        r = cfg.get("routing", {}) or {}
        return 200, {
            "local_zero_token": bool(r.get("local_zero_token", True)),
            "lazy_tools": bool(r.get("lazy_tools", True)),
            "max_calls_per_day": int(r.get("max_calls_per_day") or 0),
        }
    if path == "/api/opportunities":
        from .proactive import goal_opportunity_hints
        return 200, {"ok": True, "hints": goal_opportunity_hints(store, _qint(q, "limit", 5))}
    if path == "/api/welcome":
        from .upstream_ports import load_welcome_config
        return 200, load_welcome_config(cfg["data_dir"], str(cfg.get("bot_name") or "林泽"))
    if path == "/api/cron/suggestions":
        from .upstream_ports import suggest_cron_opportunities
        return 200, {"ok": True, "suggestions": suggest_cron_opportunities(store, _qint(q, "min_hits", 2))}
    if path == "/api/files/versions":
        from .upstream_ports import list_file_versions
        rp = (q.get("path") or [""])[0]
        return 200, {"ok": True, "versions": list_file_versions(agent.tools.workspace, rp, _qint(q, "limit", 50))}
    if path == "/api/files/diff":
        from .upstream_ports import diff_file_version
        rp = (q.get("path") or [""])[0]
        br = (q.get("backup") or [""])[0]
        res = diff_file_version(agent.tools.workspace, rp, br)
        return (200 if res.get("ok") else 400), res
    if path == "/api/nodes":
        from .node_mesh import list_distributed_tasks, list_mesh_nodes, mesh_overview, schedule_node
        from .nodes import detect_lan_ip, list_node_invites
        port = int(cfg["server"].get("port") or 8765)
        nodes = list_mesh_nodes(store, port)
        sched = schedule_node(store, "通用对话", required_caps=["chat"], default_port=port)
        return 200, {
            "nodes": nodes,
            "overview": mesh_overview(store, port),
            "tasks": list_distributed_tasks(store, 30),
            "best": {
                "best": sched.get("selected"),
                "failover": sched.get("candidates", [])[1:] if sched.get("ok") else [],
                "matched_capability": bool(sched.get("ok")),
                "selection_reason": sched.get("selection_reason") or sched.get("reason", ""),
            },
            "invites": list_node_invites(store, default_port=port),
            "suggested_hub_url": cfg["server"].get("public_url") or f"http://{detect_lan_ip()}:{port}",
        }
    if path == "/api/nodes/best":
        from .node_mesh import schedule_node
        port = int(cfg["server"].get("port") or 8765)
        cap = (q.get("cap") or [""])[0].strip() or None
        egress = (q.get("egress") or [""])[0].strip() or ""
        goal = (q.get("goal") or [""])[0].strip() or "通用任务"
        res = schedule_node(store, goal, required_caps=[cap] if cap else None, require_egress=egress, default_port=port)
        return 200, {
            "best": res.get("selected"),
            "failover": res.get("candidates", [])[1:] if res.get("ok") else [],
            "matched_capability": bool(res.get("ok")),
            "required_cap": cap or "",
            **res,
        }
    if path == "/api/mesh/ha":
        from .mesh_ha import ha_status
        return 200, ha_status(store)
    if path == "/api/memories/search_hybrid":
        from .memory_v2 import hybrid_recall
        kw = (q.get("q") or [""])[0]
        sc = (q.get("scope") or [""])[0]
        inc = (q.get("include_history") or ["0"])[0] in ("1", "true", "yes")
        return 200, hybrid_recall(store, kw, scope=sc, limit=_qint(q, "limit", 12), include_history=inc)
    if path == "/api/memories/history":
        from .memory_v2 import memory_history
        ek = (q.get("entity_key") or [""])[0]
        sc = (q.get("scope") or ["global"])[0]
        return 200, {"ok": True, "entity_key": ek, "scope": sc, "history": memory_history(store, ek, sc, _qint(q, "limit", 30))}
    if path == "/api/memories/profile":
        from .memory_v2 import peer_profile_summary
        sc = (q.get("scope") or ["global"])[0]
        return 200, peer_profile_summary(store, sc, _qint(q, "limit", 12))
    if path == "/api/evolve":
        from .evolve import growth_report, list_drafts, list_lessons
        return 200, {
            "report": growth_report(store),
            "lessons": list_lessons(store),
            "drafts": list_drafts(store),
        }
    if path == "/api/llm/pool":
        from .llm_pool import TIERS, public_pool, routing_summary
        return 200, {
            "providers": public_pool(store),
            "routing": routing_summary(store),
            "tiers": TIERS,
        }
    if path == "/api/harness2":
        from .harness2 import inventory, list_library_entries, list_runs, snapshot_workspace_tree
        tree = snapshot_workspace_tree(agent.tools.workspace, agent.persona())
        return 200, {
            "ok": True,
            "inventory": inventory(tree),
            "runs": list_runs(store, 15),
            "library": list_library_entries(store.data_dir),
        }
    return None


def handle_content_post(path: str, body: dict, cfg: dict, store, agent) -> tuple[int, dict] | None:
    if path == "/api/notes/add":
        from .journal import add_note, list_notes
        nid = add_note(store, str(body.get("kind") or "idea"), str(body.get("title") or ""),
                       str(body.get("raw_text") or body.get("content") or ""),
                       str(body.get("summary") or ""), str(body.get("tags") or ""))
        return 200, {"ok": True, "id": nid, "notes": list_notes(store)}
    if path == "/api/notes/delete":
        from .journal import delete_note, list_notes
        delete_note(store, int(body["id"]))
        return 200, {"ok": True, "notes": list_notes(store)}
    if path == "/api/moments/reflect":
        from .journal import generate_nightly_reflection, list_moments
        r = generate_nightly_reflection(store, body.get("date"))
        return 200, {"ok": True, "created": r, "moments": list_moments(store)}
    if path == "/api/assets/add":
        from .assets import add_asset, audit_assets, list_assets
        aid = add_asset(store, str(body.get("kind") or "subscription"), str(body.get("name") or ""),
                        str(body.get("provider") or ""), float(body.get("cost_monthly") or 0),
                        str(body.get("renews_at") or ""), str(body.get("note") or ""))
        return 200, {"ok": True, "id": aid, "assets": list_assets(store), "audit": audit_assets(store)}
    if path == "/api/assets/delete":
        from .assets import audit_assets, delete_asset, list_assets
        delete_asset(store, int(body["id"]))
        return 200, {"ok": True, "assets": list_assets(store), "audit": audit_assets(store)}
    if path == "/api/echo/books/add":
        from .echo_api import add_book, list_books
        bid = add_book(store, str(body.get("title") or ""), str(body.get("author") or ""),
                       str(body.get("status") or "reading"), int(body.get("progress") or 0),
                       int(body.get("total_pages") or 0), str(body.get("source") or "manual"))
        return 200, {"ok": True, "id": bid, "books": list_books(store)}
    if path in ("/api/echo/books/progress", "/api/echo/highlight"):
        from .echo_api import EchoConflict, add_highlight, list_books, update_book_progress
        sync = {"event_id": body.get("event_id"), "device_id": body.get("device_id", "")}
        try:
            if path == "/api/echo/books/progress":
                applied = update_book_progress(store, int(body["id"]), int(body["progress"]),
                                               body.get("status"), base_revision=body.get("base_revision"), **sync)
                return 200, {"ok": True, "applied": applied, "books": list_books(store)}
            hid = add_highlight(store, int(body["book_id"]), str(body["quote"]), str(body.get("note") or ""),
                                body.get("progress"), str(body.get("chapter") or ""), **sync)
            return 200, {"ok": True, "id": hid}
        except EchoConflict as exc:
            return 409, {"ok": False, "error": str(exc)}
        except (KeyError, TypeError, ValueError, OverflowError):
            return 400, {"ok": False, "error": "书籍或同步参数格式错误"}
        except LookupError:
            return 404, {"ok": False, "error": "书籍不存在"}
    if path == "/api/echo/books/delete":
        from .echo_api import delete_book, list_books
        delete_book(store, int(body["id"]))
        return 200, {"ok": True, "books": list_books(store)}
    if path == "/api/roundtable":
        from .ext_tools import run_roundtable
        topic = str(body.get("topic") or "").strip()
        if not topic:
            return 400, {"error": "请填写讨论话题"}
        return 200, {"ok": True, **run_roundtable(agent, topic)}
    if path == "/api/routing":
        rc = cfg.setdefault("routing", {})
        if "local_zero_token" in body:
            rc["local_zero_token"] = bool(body["local_zero_token"])
        if "lazy_tools" in body:
            rc["lazy_tools"] = bool(body["lazy_tools"])
        if "max_calls_per_day" in body:
            rc["max_calls_per_day"] = max(0, int(body["max_calls_per_day"] or 0))
        cpath = Path(cfg.get("_config_path") or (Path(__file__).resolve().parent.parent / "config.json"))
        disk = json.loads(cpath.read_text(encoding="utf-8")) if cpath.exists() else {}
        disk["routing"] = dict(rc)
        cpath.write_text(json.dumps(disk, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            cpath.chmod(0o600)
        except OSError:
            pass
        return 200, {"ok": True, **rc}
    if path == "/api/companion/test":
        from .proactive import COMPANION_INSTRUCTION
        res = agent.proactive("companion", COMPANION_INSTRUCTION.format(
            now=datetime.now().strftime("%m-%d %H:%M"), gap="刚刚（测试试发一条）"))
        if not res:
            return 200, {"ok": False, "error": "试发被跳过或模型调用失败"}
        return 200, {"ok": True, **res}
    if path == "/api/nodes/add":
        from .nodes import add_node, list_nodes, pick_best_node
        name = str(body.get("name") or "").strip()
        url = str(body.get("url") or "").strip()
        if not name or not url:
            return 400, {"error": "节点名称和地址不能为空"}
        raw_caps = body.get("capabilities")
        if isinstance(raw_caps, str):
            caps = [c.strip() for c in raw_caps.replace("，", ",").split(",") if c.strip()]
        elif isinstance(raw_caps, list):
            caps = raw_caps
        else:
            caps = ["chat"]
        nid = add_node(store, name, url, str(body.get("region") or "lan"), caps,
                       int(body.get("priority") or 10), bool(body.get("is_primary", False)))
        return 200, {"ok": True, "id": nid, "nodes": list_nodes(store), "best": pick_best_node(store)}
    if path == "/api/nodes/update":
        from .nodes import list_nodes, pick_best_node, update_node
        fields = {k: body[k] for k in ("name", "url", "region", "capabilities", "priority", "is_primary", "enabled") if k in body}
        update_node(store, int(body["id"]), **fields)
        return 200, {"ok": True, "nodes": list_nodes(store), "best": pick_best_node(store)}
    if path == "/api/nodes/delete":
        from .node_mesh import list_mesh_nodes, revoke_and_delete_node
        from .nodes import pick_best_node
        revoke_and_delete_node(store, int(body["id"]))
        return 200, {"ok": True, "nodes": list_mesh_nodes(store), "best": pick_best_node(store)}
    if path == "/api/nodes/pause":
        from .node_mesh import init_mesh_schema, list_mesh_nodes
        init_mesh_schema(store)
        nid = int(body["id"])
        paused = int(bool(body.get("paused", True)))
        store._exec("UPDATE nodes SET paused=? WHERE id=?", (paused, nid))
        return 200, {"ok": True, "paused": bool(paused), "nodes": list_mesh_nodes(store)}
    if path == "/api/nodes/rotate_credential":
        from .node_mesh import rotate_node_credential
        res = rotate_node_credential(store, int(body["id"]))
        return (200 if res.get("ok") else 404), res
    if path == "/api/nodes/test":
        from .node_mesh import dispatch_and_wait, refresh_local_controller_node
        port = int(cfg["server"].get("port") or 8765)
        nid = int(body["id"])
        action = str(body.get("action") or "health_check")
        if action not in ("ping", "health_check", "system_info"):
            action = "health_check"
        target = store._one("SELECT conn_mode FROM nodes WHERE id=?", (nid,))
        if target and target.get("conn_mode") == "local":
            refresh_local_controller_node(store, port)
        res = dispatch_and_wait(store, action, {}, require_node_id=nid, timeout_s=float(body.get("timeout_s") or 18.0))
        return 200, res
    if path == "/api/nodes/self_update":
        import re as _re
        from . import __version__ as APP_VER
        from .node_mesh import dispatch_and_wait
        if not body.get("confirm"):
            return 400, {"ok": False, "error": "受控节点更新属于变更操作，需传入 confirm=true 确认执行"}
        nid = int(body.get("id") or 0)
        target_ref = str(body.get("target_ref") or f"v{APP_VER}").strip()
        if not _re.match(r"^(?:main|v\d+\.\d+\.\d+|[0-9a-f]{7,40})$", target_ref):
            return 400, {"ok": False, "error": f"非法的更新目标：{target_ref}"}
        node = store._one("SELECT id, name, conn_mode FROM nodes WHERE id=?", (nid,))
        if not node:
            return 404, {"ok": False, "error": "节点不存在"}
        if node.get("conn_mode") == "local":
            return 400, {"ok": False, "error": "主控节点请直接在本机拉取重启，不走远程 self_update"}
        res = dispatch_and_wait(
            store,
            "self_update",
            {
                "target_ref": target_ref,
                "expected_version": str(body.get("expected_version") or "").strip(),
            },
            require_node_id=nid,
            side_effect=True,
            timeout_s=float(body.get("timeout_s") or 90.0),
        )
        return (200 if res.get("ok") else 400), res
    if path == "/api/nodes/task/cancel":
        from .node_mesh import cancel_distributed_task, list_distributed_tasks
        ok = cancel_distributed_task(store, str(body.get("task_id") or ""))
        return (200 if ok else 404), {"ok": ok, "tasks": list_distributed_tasks(store, 30)}
    if path == "/api/nodes/dispatch":
        from .node_mesh import dispatch_and_wait
        raw_caps = body.get("required_caps")
        caps = [c.strip() for c in raw_caps.replace("，", ",").split(",") if c.strip()] if isinstance(raw_caps, str) else raw_caps
        res = dispatch_and_wait(
            store,
            str(body.get("action") or "health_check"),
            body.get("payload") if isinstance(body.get("payload"), dict) else {},
            required_caps=caps if isinstance(caps, list) else None,
            require_egress=str(body.get("require_egress") or ""),
            require_node_id=int(body["node_id"]) if body.get("node_id") else None,
            task_type=str(body.get("task_type") or ""),
            side_effect=bool(body.get("side_effect", False)),
            timeout_s=float(body.get("timeout_s") or 30.0),
        )
        return 200, res
    if path == "/api/nodes/parallel":
        from .node_mesh import dispatch_parallel_tasks
        subs = body.get("subtasks")
        if not isinstance(subs, list) or not subs:
            return 400, {"ok": False, "error": "subtasks 不能为空"}
        return 200, dispatch_parallel_tasks(store, subs[:8], timeout_s=float(body.get("timeout_s") or 35.0))
    if path == "/api/mesh/gateway/add":
        from .mesh_ha import add_gateway
        res = add_gateway(
            store, str(body.get("name") or ""), str(body.get("url") or ""),
            region=str(body.get("region") or "auto"), role=str(body.get("role") or "relay"),
            priority=int(body.get("priority") or 10),
        )
        return (200 if res.get("ok") else 400), res
    if path == "/api/mesh/gateway/delete":
        from .mesh_ha import delete_gateway, list_gateways
        delete_gateway(store, int(body["id"]))
        return 200, {"ok": True, "gateways": list_gateways(store)}
    if path == "/api/mesh/gateway/probe":
        from .mesh_ha import probe_gateways
        return 200, {"ok": True, "gateways": probe_gateways(store)}
    if path == "/api/mesh/idle/enqueue":
        from .mesh_ha import enqueue_idle_job, list_idle_jobs
        raw_caps = body.get("required_caps")
        caps = [c.strip() for c in raw_caps.split(",") if c.strip()] if isinstance(raw_caps, str) else (raw_caps if isinstance(raw_caps, list) else [])
        res = enqueue_idle_job(
            store, str(body.get("action") or "health_check"),
            body.get("payload") if isinstance(body.get("payload"), dict) else {},
            required_caps=caps,
            max_cpu_pct=float(body.get("max_cpu_pct") or 35.0),
            min_mem_mb=int(body.get("min_mem_mb") or 512),
            require_charging=bool(body.get("require_charging", True)),
        )
        return 200, {**res, "idle_jobs": list_idle_jobs(store, 20)}
    if path == "/api/mesh/idle/tick":
        from .mesh_ha import list_idle_jobs, run_idle_tick
        res = run_idle_tick(store, max_jobs=int(body.get("max_jobs") or 3))
        return 200, {**res, "idle_jobs": list_idle_jobs(store, 20)}
    if path == "/api/memories/upsert_fact":
        from .memory_v2 import upsert_temporal_fact
        res = upsert_temporal_fact(
            store, str(body.get("entity_key") or ""), str(body.get("content") or ""),
            category=str(body.get("category") or "fact"),
            scope=str(body.get("scope") or "global"),
            importance=int(body.get("importance") or 4),
            confidence=float(body.get("confidence") if body.get("confidence") is not None else 0.9),
            source=str(body.get("source") or "user"),
            source_ref=str(body.get("source_ref") or ""),
        )
        return (200 if res.get("ok") else 400), res
    if path == "/api/nodes/probe":
        from .nodes import list_nodes, pick_best_node, probe_all_nodes, probe_node
        if body.get("id"):
            probe_node(store, int(body["id"]))
            nodes = list_nodes(store)
        else:
            nodes = probe_all_nodes(store)
        return 200, {"ok": True, "nodes": nodes, "best": pick_best_node(store)}
    if path == "/api/nodes/invite":
        from .nodes import create_node_invite, detect_lan_ip, list_node_invites, list_nodes
        port = int(cfg["server"].get("port") or 8765)
        hub_url = str(body.get("hub_url") or "").strip() or (cfg["server"].get("public_url") or f"http://{detect_lan_ip()}:{port}")
        raw_caps = body.get("capabilities")
        if isinstance(raw_caps, str):
            caps = [c.strip() for c in raw_caps.replace("，", ",").split(",") if c.strip()]
        elif isinstance(raw_caps, list):
            caps = raw_caps
        else:
            caps = ["chat"]
        res = create_node_invite(
            store,
            str(body.get("name") or ""),
            hub_url,
            region=str(body.get("region") or "auto").strip().lower(),
            capabilities=caps,
            ttl_hours=int(body.get("ttl_hours") or 24),
            default_port=port,
        )
        if not res.get("ok"):
            return 400, res
        return 200, {**res, "nodes": list_nodes(store, port), "invites": list_node_invites(store, default_port=port)}
    if path == "/api/nodes/invite/revoke":
        from .nodes import list_node_invites, revoke_node_invite
        revoke_node_invite(store, int(body["id"]))
        return 200, {"ok": True, "invites": list_node_invites(store)}
    if path == "/api/evolve/lesson":
        from .evolve import list_lessons, record_lesson
        lid = record_lesson(store, str(body.get("domain") or "general"),
                            str(body.get("mistake") or ""), str(body.get("fix") or ""),
                            str(body.get("source") or "user_correction"))
        return 200, {"ok": True, "id": lid, "lessons": list_lessons(store)}
    if path == "/api/evolve/lesson/delete":
        from .evolve import delete_lesson, list_lessons
        delete_lesson(store, int(body["id"]))
        return 200, {"ok": True, "lessons": list_lessons(store)}
    if path == "/api/evolve/propose":
        from .evolve import growth_report, list_drafts, reflect_and_propose
        created = reflect_and_propose(store, agent.tools.workspace)
        return 200, {"ok": True, "created": len(created), "report": growth_report(store), "drafts": list_drafts(store)}
    if path == "/api/evolve/draft/approve":
        from .evolve import approve_draft
        return 200, approve_draft(store, agent.tools.workspace, int(body["id"]))
    if path == "/api/evolve/draft/reject":
        from .evolve import reject_draft
        return 200, {"ok": reject_draft(store, int(body["id"]))}
    if path == "/api/evolve/draft/rollback":
        from .evolve import rollback_draft
        return 200, rollback_draft(store, agent.tools.workspace, int(body["id"]))
    if path == "/api/llm/pool/provider/add":
        from .llm_pool import add_provider, routing_summary
        r = add_provider(store, str(body.get("name") or ""), str(body.get("base_url") or ""),
                         str(body.get("api_key") or ""), str(body.get("first_model") or ""),
                         str(body.get("first_tier") or "auto"))
        r["routing"] = routing_summary(store)
        return (200 if r.get("ok") else 400), r
    if path == "/api/llm/pool/provider/update":
        from .llm_pool import routing_summary, update_provider
        r = update_provider(store, str(body.get("id") or ""),
                            body.get("name"), body.get("base_url"),
                            body.get("api_key"), body.get("enabled"))
        r["routing"] = routing_summary(store)
        return (200 if r.get("ok") else 404), r
    if path == "/api/llm/pool/provider/delete":
        from .llm_pool import delete_provider, routing_summary
        r = delete_provider(store, str(body.get("id") or ""))
        r["routing"] = routing_summary(store)
        return 200, r
    if path == "/api/llm/pool/model/add":
        from .llm_pool import add_model, routing_summary
        r = add_model(store, str(body.get("provider_id") or ""), str(body.get("model_id") or ""),
                      str(body.get("tier") or "auto"), str(body.get("label") or ""))
        r["routing"] = routing_summary(store)
        return (200 if r.get("ok") else 400), r
    if path == "/api/llm/pool/model/update":
        from .llm_pool import routing_summary, update_model
        r = update_model(store, str(body.get("provider_id") or ""), str(body.get("model_id") or ""),
                         body.get("tier"), body.get("enabled"))
        r["routing"] = routing_summary(store)
        return (200 if r.get("ok") else 404), r
    if path == "/api/llm/pool/model/delete":
        from .llm_pool import delete_model, routing_summary
        r = delete_model(store, str(body.get("provider_id") or ""), str(body.get("model_id") or ""))
        r["routing"] = routing_summary(store)
        return 200, r
    if path == "/api/harness2/run":
        from .harness2 import list_library_entries, list_runs, run_recursion
        llm_fn = None
        if body.get("use_llm") and agent.aux_llm is not None:
            def _call(p: str) -> str:
                resp = agent.aux_llm.chat([{"role": "user", "content": p}], temperature=0.3, max_tokens=1000)
                return str(resp.get("content") or "")
            llm_fn = _call
        r = run_recursion(
            store,
            agent.tools.workspace,
            str(body.get("task") or ""),
            str(body.get("domain") or "general"),
            str(body.get("mode") or "parallel"),
            int(body.get("k") or 1),
            persona_text=agent.persona(),
            llm_fn=llm_fn,
        )
        r["runs"] = list_runs(store, 15)
        r["library"] = list_library_entries(store.data_dir)
        return (200 if r.get("ok") else 400), r
    if path == "/api/harness2/promote":
        from .harness2 import promote_library_entry
        r = promote_library_entry(
            store, agent.tools.workspace, str(body.get("domain") or "general"), str(body.get("entry_id") or "")
        )
        if r.get("ok"):
            agent.invalidate_skill_cache()
        return (200 if r.get("ok") else 404), r
    if path == "/api/harness2/delete":
        from .harness2 import delete_library_entry, list_library_entries
        r = delete_library_entry(store, str(body.get("domain") or "general"), str(body.get("entry_id") or ""))
        r["library"] = list_library_entries(store.data_dir)
        return 200, r
    if path == "/api/files/restore":
        from .upstream_ports import restore_file_version
        r = restore_file_version(agent.tools.workspace, str(body.get("path") or ""), str(body.get("backup") or ""))
        return (200 if r.get("ok") else 400), r
    if path == "/api/chat/side":
        from .upstream_ports import side_question
        r = side_question(agent, str(body.get("question") or body.get("text") or ""), int(body.get("conversation_id") or 1))
        return (200 if r.get("ok") else 400), r
    return None
