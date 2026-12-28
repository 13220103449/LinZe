"""0-token local intent rules, lazy tool wakeup, and daily call budget guard."""
from __future__ import annotations

import re
from datetime import datetime

# Always exposed to Supervisor so it can manage memory & delegate effortlessly
CORE_TOOLS = {
    "remember", "search_memory", "get_current_time", "clarify",
    "load_skill",
    "list_bots", "create_bot", "delegate_to_bot", "dispatch_bot_async", "list_jobs",
    "scan_local_agents", "handover_agent",
}

TOOL_GROUPS = {
    "web": ({"web_search", "fetch_url"}, r"搜|查一下|网上|新闻|官网|链接|http|天气|价格|最新"),
    "handover": ({"scan_local_agents", "handover_agent", "list_files", "read_file", "inspect_spreadsheet", "run_shell",
                  "inspect_agent_workspace", "get_cli_help", "browser_status", "browser_list_tabs", "browser_read_page", "read_application_logs"},
                 r"交接|接管|接手|openclaw|hermes|爱马仕|opencode|claude|codex|探测|本机.*agent|其他.*agent"),
    "diag": ({"search_files", "inspect_process", "check_service", "get_cli_help",
              "browser_status", "browser_list_tabs", "browser_read_page",
              "read_application_logs", "inspect_agent_workspace"},
             r"排查|故障|崩溃|报错|错误|日志|进程|端口|服务|帮助|help|版本|浏览器|标签页|openclaw|cdp|脚本|检索|搜索文件|workspace|工作区|为什么.*(?:无法|不能|失败|打不开)|修.*bug|单元测试|回归测试"),
    "files": ({"list_files", "read_file", "read_file_lines", "inspect_spreadsheet", "sbux_pg_query", "write_file", "edit_file", "delete_file", "run_shell"},
              r"文件|目录|代码|读取|写入|修改|替换|编辑|保存|删除|工作区|报表|csv|xlsx|excel|表格|adt|星巴克|sbux|boh|门店|49962|798|客单|折扣|报数|upt|usd|fsa|食安|存款|保险柜|挂账|李凉凉|西子|应收|sku|notional|定时任务|日盘|送货单|售罄率|跨年夜|数据库|pg|sql|脚本|上传|uploads|memory|记忆|销售|报损|库存"),
    "memory_adv": ({"update_memory", "forget_memory", "search_history"},
                   r"改一下记忆|更新记忆|忘掉|删掉记忆|之前说过|历史记录|搜记录"),
    "schedule": ({"set_reminder", "list_reminders", "cancel_reminder", "configure_companion",
                  "schedule_cron_job", "list_cron_jobs", "toggle_cron_job", "delete_cron_job", "run_cron_job_now", "import_openclaw_cron"},
                 r"提醒|闹钟|点喊我|分钟后|小时后|明天.*点|主动消息|陪伴|cron|定时|周期|每天|每周|每月|每隔|表达式|调度|例行|周报|日报|月报|计划任务"),
    "bots_adv": ({"update_bot"}, r"暂停.*bot|恢复.*bot|改.*bot|修改.*机器人|启用.*bot"),
    "sites": ({"create_site", "list_sites", "publish_site", "cf_pages_status", "cf_pages_deploy"},
              r"站点|网站|网页|看板|上线|部署|发布|html|页面|回滚|pages|cloudflare|哨兵|cf"),
    "skills": ({"save_skill", "list_skills", "load_skill", "record_lesson", "propose_skill", "list_lessons", "run_harness2"},
               r"技能|skill|流程|sop|沉淀|模板|教训|踩坑|纠正|改进|进化|别再|harness|递归优化"),
    "life": ({"log_life", "life_summary", "add_next_step", "pick_next_step"},
             r"练|健身|跑步|游泳|睡|小时|花了|块|元|开销|体重|kg|状态|下一步|5\s*分钟|碎片时间"),
    "journal": ({"capture_note", "list_notes", "nightly_reflect"},
                r"日记|灵感|想法|书稿|记录|手记|决策|复盘|回忆|反思"),
    "assets": ({"add_asset", "list_assets", "audit_assets"},
               r"服务器|域名|ssl|证书|会员|订阅|续费|资产|到期|vps"),
    "echo": ({"add_book", "log_reading", "book_recap", "list_books"},
             r"书|阅读|回响|echo|读到|章节|剧透|高亮|划线|书架|poke"),
    "roundtable": ({"roundtable", "list_external_ais"},
                   r"圆桌|多模型|对比一下|codex|claude|opencode|gemini|外部\s*ai"),
    "desktop": ({"desktop_smart_action", "desktop_app_action", "desktop_screenshot"},
                r"操控电脑|打开\s*app|打开软件|截屏|截图|点击|桌面|快捷键|新建会话|z\s*code|zcode|微信|备忘录|屏幕"),
    "feishu": ({"feishu_status", "feishu_create_doc", "feishu_fetch_doc", "feishu_search_docs", "feishu_import_file"},
               r"飞书|feishu|lark|云文档|在线文档|多维表格|bitable|周报|月报|日报|报告|方案|纪要|清单|sop|文档|表格|ppt|幻灯片"),
    "nodes": ({"list_nodes_status", "dispatch_node_task", "parallel_node_search"},
              r"节点|多节点|跨设备|并行搜索|并发搜索|节点状态|体检|worker|海外节点|美国节点|日本节点|国内节点|798.*活动|google|谷歌"),
}


def select_tool_names(text: str, available: set[str], *,
                      mcp_direct_limit: int = 12, mcp_lazy: bool = False) -> set[str]:
    """Lazy wakeup: only send core + intent-relevant tool schemas to the LLM.

    For MCP external tools: when enabled MCP count exceeds `mcp_direct_limit`
    (or `mcp_lazy=True`), switch to progressive disclosure via `search_mcp_tools`
    instead of flooding the prompt with every MCP tool schema.
    """
    selected = set(CORE_TOOLS) & available
    raw = (text or "").lower()
    # Explicit @bot or task-heavy messages keep full matched groups
    for tools, pat in TOOL_GROUPS.values():
        if re.search(pat, raw, re.I):
            selected |= (tools & available)
    # If nothing specialized matched and message is very long/complex, unlock life + journal + web
    if len(selected) <= len(CORE_TOOLS) and len(raw) > 80:
        selected |= ({"web_search", "capture_note", "log_life"} & available)
    # MCP external tools: direct when compact, progressive disclosure when large/lazy
    mcp_all = sorted(name for name in available if name.startswith("mcp__"))
    if mcp_all:
        if mcp_lazy or len(mcp_all) > max(0, int(mcp_direct_limit)):
            if "search_mcp_tools" in available:
                selected.add("search_mcp_tools")
            if raw:
                tokens = {tok for tok in re.findall(r"[a-z0-9_]{2,}", raw) if len(tok) >= 2}
                for mname in mcp_all:
                    parts = [p for p in mname.lower().split("__") if p and p != "mcp"]
                    # Auto-activate if user mentions server slug or tool identifier
                    if any(p in raw or (len(p) >= 3 and p in tokens) for p in parts):
                        selected.add(mname)
        else:
            selected |= set(mcp_all)
    return selected


def _supersede_matching_memories(store, key: str) -> int:
    """Soft-delete older active memories whose subject matches `key` (e.g. 测试门店是甲店 -> 测试门店是乙店)."""
    k = (key or "").strip()
    if len(k) < 2:
        return 0
    pat = re.compile(rf"^{re.escape(k)}\s*(?:[:：=＝]|是|为|改为|改成)")
    removed = 0
    for m in store.list_memories():
        if pat.search((m.get("content") or "").strip()):
            if store.delete_memory(m["id"]):
                removed += 1
    return removed


def local_reply(text: str, store, cfg: dict) -> dict | None:
    """Handle simple deterministic queries locally with 0 LLM tokens."""
    t = (text or "").strip().rstrip("？?！!。.")
    low = t.lower()

    # Time & date
    if re.fullmatch(r"(?:现在)?(?:几点|几点了|时间|日期|今天几号|今天星期几)", t):
        n = datetime.now()
        wd = "一二三四五六日"[n.weekday()]
        return {"reply": f"现在 {n:%Y-%m-%d %H:%M}，星期{wd}。", "tier": "local-0token"}

    # Quick remember key=value OR "X是Y" (auto-supersedes old value for the same key!)
    m = re.fullmatch(r"记住\s+([^=＝]+)[=＝](.+)", t)
    if m:
        k, v = m.group(1).strip(), m.group(2).strip()
        superseded = _supersede_matching_memories(store, k)
        mid = store.add_memory("fact", f"{k}：{v}", 4)
        note = f"（已覆盖旧记录 {superseded} 条）" if superseded else ""
        return {"reply": f"记下了（#{mid}）：{k} = {v}{note}", "tier": "local-0token"}

    m2 = re.fullmatch(r"记住\s+([^\s是改为：:]{2,20})(?:是|为|改为|改成)\s*(.+)", t)
    if m2:
        k, v = m2.group(1).strip(), m2.group(2).strip()
        superseded = _supersede_matching_memories(store, k)
        mid = store.add_memory("fact", f"{k}是{v}", 4)
        note = f"（已覆盖旧记录 {superseded} 条）" if superseded else ""
        return {"reply": f"记下了（#{mid}）：{k}是{v}{note}", "tier": "local-0token"}

    # Quick recall
    m = re.fullmatch(r"回忆\s+(.+)", t)
    if m:
        q = m.group(1).strip()
        hits = store.search_memories(q, limit=5)
        if not hits:
            return {"reply": f"长期记忆里暂时没搜到「{q}」。", "tier": "local-0token"}
        return {"reply": "\n".join(f"- #{h['id']} {h['content']}" for h in hits), "tier": "local-0token"}

    # Daily briefing
    if re.fullmatch(r"(?:今日简报|今天简报|早报|晚报)", t):
        today = datetime.now().strftime("%Y-%m-%d")
        rems = [r for r in store.list_reminders() if r["due_at"].startswith(today)]
        life = store.life_summary(7)
        sleeps = store.list_life_logs(kind="sleep", limit=1)
        five = store.list_next_steps(max_minutes=5)
        lines = [f"今日简报（{today}）："]
        lines.append(f"- 今日提醒：{len(rems)} 条" + ("（" + "、".join(r["text"] for r in rems[:3]) + "）" if rems else ""))
        lines.append(f"- 最近睡眠：{sleeps[0]['value']}{sleeps[0]['unit'] or 'h'}" if sleeps else "- 最近睡眠：未记录")
        lines.append(f"- 近 7 天运动：{life['workout_count']} 次（{life['workout_minutes']:g} 分钟）")
        lines.append(f"- 近 7 天开销：¥{life['expense_total']:g}（{life['expense_count']} 笔）")
        if five:
            lines.append(f"- 5 分钟下一步：「{five[0]['text']}」")
        return {"reply": "\n".join(lines), "tier": "local-0token"}

    # 5-minute next step pick
    m = re.fullmatch(r"(?:我(?:现在)?有\s*(\d+)\s*分钟|(\d+)\s*分钟能干嘛|5\s*分钟下一步)", t)
    if m:
        mins = int(m.group(1) or m.group(2) or 5)
        items = store.list_next_steps(max_minutes=mins)
        if not items:
            return {"reply": f"暂时没有 {mins} 分钟内能做完的下一步，去「目标」留一条吧。", "tier": "local-0token"}
        return {"reply": f"{mins} 分钟内能做这些：\n" + "\n".join(
            f"- [{it['est_minutes']}分钟] {it['text']}" for it in items[:5]), "tier": "local-0token"}

    # Quick bot list / site list / reminder list
    if low in ("我的bot", "我的机器人", "bot列表", "机器人列表"):
        bots = store.list_bots()
        if not bots:
            return {"reply": "目前还没有员工 Bot。", "tier": "local-0token"}
        return {"reply": "员工 Bot：\n" + "\n".join(
            f"- {b['name']} [{'启用' if b['enabled'] else '暂停'}]：{b['duty']}" for b in bots),
            "tier": "local-0token"}

    if low in ("我的站点", "站点列表"):
        sites = store.list_sites()
        if not sites:
            return {"reply": "还没有创建站点。", "tier": "local-0token"}
        return {"reply": "你的站点：\n" + "\n".join(
            f"- {s['title']}：/sites/{s['slug']}/ [{s['status']}]" for s in sites), "tier": "local-0token"}

    if low in ("我的提醒", "待办提醒"):
        rs = store.list_reminders()
        if not rs:
            return {"reply": "没有待办提醒。", "tier": "local-0token"}
        return {"reply": "\n".join(f"- #{r['id']} {r['due_at'].replace('T', ' ')} {r['text']}" for r in rs),
                "tier": "local-0token"}

    return None


def check_daily_budget(store, cfg: dict) -> tuple[bool, str]:
    """Optional circuit breaker for daily LLM calls (0 = unlimited)."""
    limit = int((cfg.get("routing") or {}).get("max_calls_per_day") or 0)
    if limit <= 0:
        return True, ""
    used = store.usage_summary(1)["total_calls"]
    if used >= limit:
        return False, f"今天已达到模型调用预算上限（{used}/{limit} 次），你可以在「设置 → 通用与外观」里调高或设为 0（不限）。"
    return True, ""
