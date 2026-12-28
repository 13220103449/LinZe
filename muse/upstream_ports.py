"""Latest upstream feature ports for LinZe v3.22.0 (pure stdlib).

Adapted from verified 2026 upstream releases:
- OpenMausBot v0.1.223:
  * Partial file editing (`edit_file_impl`) with exact-match guard & atomic replace
  * Precise line-range reading (`read_file_lines_impl`)
  * Customizable `welcome.json` & contextual empty-state suggestions (`load_welcome_config`)
- OpenClaw v2026.12.18:
  * Isolated side-question channel `/btw` & `/side` (`side_question`) — zero thread pollution
  * Recurring automation suggestion detector (`suggest_cron_opportunities`)
- Hermes Agent Desktop:
  * File version history listing, unified diff & safe restore (`list_file_versions`,
    `diff_file_version`, `restore_file_version`) built on `.auto_backups/manifest.jsonl`
"""
from __future__ import annotations

import difflib
import json
import os
import re
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

from .approval import _touches_secret, backup_before_overwrite_strict


# ------------------------------------------------------------------ 1. Partial edit & line-range read (OpenMausBot v0.1.223)
def read_file_lines_impl(target: Path, start_line: int = 1, end_line: int = 200) -> dict[str, Any]:
    if not target.is_file():
        return {"ok": False, "error": f"文件不存在：{target}"}
    s = max(1, int(start_line or 1))
    e = max(s, min(s + 500, int(end_line or (s + 199))))
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    total = len(lines)
    chunk = lines[s - 1:e]
    numbered = "\n".join(f"{s + idx}: {ln}" for idx, ln in enumerate(chunk))
    return {
        "ok": True,
        "path": str(target),
        "start_line": s,
        "end_line": min(e, total),
        "total_lines": total,
        "content": numbered[:24000],
    }


def edit_file_impl(workspace: Path, target: Path, old_text: str, new_text: str, *,
                   replace_all: bool = False) -> dict[str, Any]:
    if not target.is_file():
        return {"ok": False, "error_type": "not_found", "error": f"文件不存在：{target}"}
    if not old_text:
        return {"ok": False, "error_type": "bad_arguments", "error": "old_text 不能为空"}
    raw = target.read_text(encoding="utf-8")
    count = raw.count(old_text)
    if count == 0:
        return {"ok": False, "error_type": "match_not_found", "error": "未在文件中找到完全匹配的 old_text"}
    if count > 1 and not replace_all:
        return {
            "ok": False,
            "error_type": "ambiguous_match",
            "error": f"old_text 在文件中命中 {count} 处，请提供更多上下文行使其唯一（或传 replace_all=true）",
        }
    bak = backup_before_overwrite_strict(workspace, target)
    if not bak.get("ok"):
        return {
            "ok": False,
            "error_type": "backup_failed",
            "error": f"备份原件失败（{bak.get('error')}），已中止局部编辑以保护原文件",
        }
    updated = raw.replace(old_text, new_text) if replace_all else raw.replace(old_text, new_text, 1)
    fd, tmp_name = tempfile.mkstemp(prefix=".linze_ed_", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(updated)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except Exception as exc:  # noqa: BLE001
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        return {"ok": False, "error_type": type(exc).__name__, "error": f"原子写入失败：{exc}"}
    return {
        "ok": True,
        "path": str(target),
        "replacements": count if replace_all else 1,
        "backup": bak.get("backup"),
        "sha256_before": bak.get("sha256"),
    }


# ------------------------------------------------------------------ 2. File Version History, Diff & Restore (Hermes Desktop)
def _load_manifest(workspace: Path) -> list[dict[str, Any]]:
    mf = workspace.resolve() / ".auto_backups" / "manifest.jsonl"
    if not mf.is_file():
        return []
    out: list[dict[str, Any]] = []
    for ln in mf.read_text(encoding="utf-8", errors="replace").splitlines():
        if not ln.strip():
            continue
        try:
            out.append(json.loads(ln))
        except json.JSONDecodeError:
            continue
    return out


def list_file_versions(workspace: Path, rel_path: str = "", limit: int = 50) -> list[dict[str, Any]]:
    entries = _load_manifest(workspace)
    rp = (rel_path or "").strip().lstrip("/")
    if rp:
        entries = [e for e in entries if str(e.get("rel_path") or "") == rp]
    return list(reversed(entries))[:max(1, min(200, int(limit or 50)))]


def _safe_backup_path(workspace: Path, backup_rel: str) -> Path | None:
    ws_res = workspace.resolve()
    broot = (ws_res / ".auto_backups").resolve()
    try:
        cand = (ws_res / str(backup_rel or "")).resolve()
        cand.relative_to(broot)
        return cand if cand.is_file() else None
    except (ValueError, OSError):
        return None


def diff_file_version(workspace: Path, rel_path: str, backup_rel: str) -> dict[str, Any]:
    ws_res = workspace.resolve()
    bak_p = _safe_backup_path(ws_res, backup_rel)
    if not bak_p:
        return {"ok": False, "error": "备份版本不存在或路径越界"}
    try:
        cur_p = (ws_res / rel_path.strip().lstrip("/")).resolve()
        cur_p.relative_to(ws_res)
    except (ValueError, OSError):
        return {"ok": False, "error": "目标路径越界"}
    old_lines = bak_p.read_text(encoding="utf-8", errors="replace").splitlines()
    new_lines = cur_p.read_text(encoding="utf-8", errors="replace").splitlines() if cur_p.is_file() else []
    diff_txt = "\n".join(difflib.unified_diff(
        old_lines, new_lines, fromfile=f"backup:{backup_rel}", tofile=f"current:{rel_path}", lineterm="",
    ))
    return {"ok": True, "rel_path": rel_path, "backup_rel": backup_rel, "diff": diff_txt[:16000]}


def restore_file_version(workspace: Path, rel_path: str, backup_rel: str) -> dict[str, Any]:
    ws_res = workspace.resolve()
    rp = rel_path.strip().lstrip("/")
    if _touches_secret(rp):
        return {"ok": False, "error": "禁止恢复敏感凭据路径"}
    bak_p = _safe_backup_path(ws_res, backup_rel)
    if not bak_p:
        return {"ok": False, "error": "备份版本不存在或路径越界"}
    try:
        cur_p = (ws_res / rp).resolve()
        cur_p.relative_to(ws_res)
    except (ValueError, OSError):
        return {"ok": False, "error": "目标路径越界"}
    # Save current state before restoring so restore itself is reversible!
    pre_bak = backup_before_overwrite_strict(ws_res, cur_p) if cur_p.is_file() else {"ok": True, "backup": None}
    if not pre_bak.get("ok"):
        return {"ok": False, "error": f"恢复前备份当前文件失败：{pre_bak.get('error')}"}
    raw = bak_p.read_bytes()
    cur_p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".linze_rst_", dir=str(cur_p.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, cur_p)
    except Exception as exc:  # noqa: BLE001
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        return {"ok": False, "error": f"恢复写入失败：{exc}"}
    return {"ok": True, "rel_path": rp, "restored_from": backup_rel, "pre_restore_backup": pre_bak.get("backup")}


# ------------------------------------------------------------------ 3. Isolated Side-Question Channel /btw & /side (OpenClaw v2026.12.18)
def side_question(agent, question: str, conversation_id: int = 1) -> dict[str, Any]:
    """Answer a quick side-question using a read-only snapshot without touching chat history."""
    q = (question or "").strip()
    if not q:
        return {"ok": False, "error": "请在 /btw 后输入问题"}
    cid = int(conversation_id or 1)
    # Read-only snapshot: NEVER writes to messages table, NEVER calls mutating tools!
    hist = agent.history_messages(cid)[-10:]
    msgs = [
        {"role": "system", "content": (
            f"你是{agent.cfg.get('bot_name', '林泽')}。哥正在进行旁路快问（/btw），"
            "仅根据以下只读对话快照简洁回答，不要声称已修改任何文件或执行工具。"
        )},
        *hist,
        {"role": "user", "content": f"[旁路快问·不写入主对话] {q}"},
    ]
    llm = agent.aux_llm or agent.llm
    if llm is None:
        return {"ok": False, "error": "模型未配置"}
    try:
        res = llm.chat(msgs, temperature=0.3, max_tokens=600)
        ans = str((res or {}).get("content") or "").strip()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"旁路提问失败：{type(exc).__name__}: {exc}"}
    return {"ok": True, "side": True, "question": q, "reply": ans or "暂时没生成回答。", "persisted": False}


# ------------------------------------------------------------------ 4. Recurring Automation Suggestions (OpenClaw v2026.12.18 + Hermes)
_ROUTINE_PATTERNS = [
    ("周报", "0 9 * * 1", "每周一 09:00", r"周报|fsa\s*周报|weekly"),
    ("日报 / ADT 巡检", "0 9 * * *", "每天 09:00", r"日报|半小时\s*adt|adt\s*报表|每日.*销售"),
    ("晨检 / 汇总", "30 8 * * 1-5", "工作日 08:30", r"早安|晨检|今天.*安排|今天.*待办|日程"),
    ("月度盘点 / 账单", "0 10 1 * *", "每月 1 号 10:00", r"月报|月度|盘点|账单"),
    ("送货单 / 归档", "0 21 * * *", "每晚 21:00", r"送货单|归档|整理.*报表"),
]


def suggest_cron_opportunities(store, min_hits: int = 2) -> list[dict[str, Any]]:
    """Zero-token analyzer spotting repeated user routines suitable for Cron automation."""
    rows = store._all(
        "SELECT content, substr(created_at,1,10) AS day FROM messages WHERE role='user' ORDER BY id DESC LIMIT 300"
    )
    by_pat: dict[str, set[str]] = {}
    counts: Counter[str] = Counter()
    for r in rows:
        txt = str(r.get("content") or "")
        day = str(r.get("day") or "")
        for label, expr, human, rx in _ROUTINE_PATTERNS:
            if re.search(rx, txt, re.I):
                counts[label] += 1
                by_pat.setdefault(label, set()).add(day)
    out: list[dict[str, Any]] = []
    for label, expr, human, _ in _ROUTINE_PATTERNS:
        if counts[label] >= max(1, int(min_hits)):
            out.append({
                "name": label,
                "suggested_expr": expr,
                "schedule_label": human,
                "hits": counts[label],
                "distinct_days": len(by_pat.get(label) or ()),
                "sample_task": f"自动执行「{label}」并把结果汇总发给哥",
            })
    return sorted(out, key=lambda x: (-x["hits"], -x["distinct_days"]))


# ------------------------------------------------------------------ 5. welcome.json & Smart Empty-State Starters (OpenMausBot v0.1.223)
def load_welcome_config(data_dir: str | Path, bot_name: str = "林泽") -> dict[str, Any]:
    p = Path(data_dir) / "welcome.json"
    default = {
        "title": f"今天想让{bot_name}帮你处理什么？",
        "subtitle": "聊天已按天清爽开启，历史记录可随时点顶部按钮回看",
        "starters": [
            {"label": "查星巴克昨日 ADT", "prompt": "帮我用只读库查昨天的半小时 ADT 和销售汇总"},
            {"label": "看看定时任务", "prompt": "列出当前所有 Cron 定时任务和下次执行时间"},
            {"label": "整理今日待办", "prompt": "帮我梳理今天要做的重点事项"},
            {"label": "检查节点状态", "prompt": "查看所有分布式节点的在线状态和负载"},
        ],
    }
    if not p.is_file():
        return default
    try:
        custom = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(custom, dict):
            return {
                "title": str(custom.get("title") or default["title"])[:80],
                "subtitle": str(custom.get("subtitle") or default["subtitle"])[:160],
                "starters": [
                    {"label": str(s.get("label") or "")[:30], "prompt": str(s.get("prompt") or "")[:200]}
                    for s in (custom.get("starters") or default["starters"])
                    if isinstance(s, dict) and s.get("prompt")
                ][:6],
                "custom": True,
            }
    except Exception:  # noqa: BLE001
        pass
    return default
