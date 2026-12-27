"""Agent Handover & Shadow Mode: detect existing local agents, safely scan workspaces (read-only, secret-safe), and manage shadow -> takeover lifecycle."""
from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path

KNOWN_AGENTS = [
    {"id": "openclaw", "name": "OpenClaw", "bins": ["openclaw"], "dirs": ["~/.openclaw", "~/openclaw"]},
    {"id": "hermes", "name": "Hermes (爱马仕)", "bins": ["hermes"], "dirs": ["~/.hermes", "~/.config/hermes"]},
    {"id": "zcode", "name": "ZCode", "bins": ["zcode"], "dirs": ["~/.zcode"]},
    {"id": "opencode", "name": "OpenCode", "bins": ["opencode"], "dirs": ["~/.config/opencode", "~/.opencode"]},
    {"id": "claude", "name": "Claude Code", "bins": ["claude"], "dirs": ["~/.claude"]},
    {"id": "codex", "name": "OpenAI Codex", "bins": ["codex"], "dirs": ["~/.codex"]},
    {"id": "gemini", "name": "Gemini CLI", "bins": ["gemini"], "dirs": ["~/.gemini"]},
    {"id": "openmaus", "name": "OpenMausBot", "bins": ["openmausbot", "maus"], "dirs": ["~/.openmausbot"]},
]

# Strictly skip sensitive files/folders and noisy runtime bloat during handover inspection
SKIP_NAMES = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "ocr_venv", "pg_venv",
    "Cache", "cache", "backups", "logs", "log", "tmp", "browser", "media",
    "openclaw-weixin", "processes", "state", "sessions", "sandboxes", "cron",
    "delivery-queue-media", ".pytest_cache", ".secret", ".secrets",
    "IndexedDB", "Local Storage", "Session Storage", "Cookies",
}
SKIP_SECRET_PAT = re.compile(
    r"(token|secret|password|passwd|apikey|api_key|credential|auth|email_creds|openclaw\.json|trajectory\.jsonl|key\.pem|id_rsa|id_ed25519|hosts\.yml|\.env$|\.keystore$|\.bak)",
    re.I,
)
INTERESTING_DOCS = {"readme.md", "soul.md", "agents.md", "memory.md", "skill.md", "persona.md", "heartbeat.md", "tools.md", "session-state.md", "user.md"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS handovers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id TEXT NOT NULL UNIQUE,
    agent_name TEXT NOT NULL,
    status TEXT DEFAULT 'detected',   -- detected | shadowing | ready | taken_over
    bin_path TEXT DEFAULT '',
    found_dirs TEXT DEFAULT '[]',
    report TEXT DEFAULT '{}',         -- JSON summary (file counts, skills, docs found — never raw secrets!)
    handover_note TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def init_schema(store) -> None:
    with store._lock:
        store.db.executescript(SCHEMA)
        store.db.commit()


def detect_existing_agents() -> list[dict]:
    """Read-only detection of installed AI agent binaries and config/workspace folders."""
    found = []
    for spec in KNOWN_AGENTS:
        bin_path = ""
        for b in spec["bins"]:
            p = shutil.which(b)
            if p:
                bin_path = p
                break
        dirs = []
        for d in spec["dirs"]:
            dp = Path(d).expanduser()
            if dp.is_dir():
                dirs.append(str(dp))
        if bin_path or dirs:
            found.append({
                "agent_id": spec["id"],
                "agent_name": spec["name"],
                "bin_path": bin_path,
                "found_dirs": dirs,
            })
    return found


def safe_scan_dirs(dirs: list[str], max_files: int = 400) -> dict:
    """Read-only scan prioritizing workspace/skills/agents/memory first. Zero secrets read."""
    doc_files: list[str] = []
    skill_files: list[str] = []
    sub_agents: list[str] = []
    top_entries: list[str] = []
    total_seen = 0
    skipped_sensitive = 0
    seen_rels: set[str] = set()
    priority_subs = ("workspace/agents", "workspace", "skills", "agents", "memory", "plugin-skills")

    for d in dirs:
        root = Path(d).expanduser()
        if not root.is_dir():
            continue
        try:
            for item in sorted(root.iterdir(), key=lambda x: x.name)[:40]:
                if item.name not in SKIP_NAMES and not SKIP_SECRET_PAT.search(item.name):
                    top_entries.append(f"{root.name}/{item.name}" + ("/" if item.is_dir() else ""))
        except PermissionError:
            continue

        for sub_name in ("workspace/agents", "agents"):
            sp = root / sub_name
            if sp.is_dir():
                try:
                    for a in sorted(sp.iterdir(), key=lambda x: x.name):
                        if a.is_dir() and not a.name.startswith(".") and a.name not in SKIP_NAMES:
                            sub_agents.append(f"{sub_name}/{a.name}")
                except PermissionError:
                    pass

        scan_roots = [root / s for s in priority_subs if (root / s).is_dir()] + [root]
        for sroot in scan_roots:
            sub_seen = 0
            sub_cap = 200 if sroot.name == "skills" else 160
            try:
                if sroot.name == "skills":
                    # Grab SKILL.md directly first so large folders don't starve skill discovery
                    candidates = list(sroot.glob("*/SKILL.md")) + list(sroot.rglob("*.md"))
                elif sroot != root:
                    candidates = sroot.rglob("*")
                else:
                    candidates = root.glob("*")
                for p in candidates:
                    if total_seen >= max_files * 2 or sub_seen >= sub_cap:
                        break
                    try:
                        rel_parts = p.relative_to(root).parts
                    except ValueError:
                        continue
                    if any(part in SKIP_NAMES for part in rel_parts[:-1]):
                        continue
                    if not p.is_file():
                        continue
                    if SKIP_SECRET_PAT.search(p.name):
                        skipped_sensitive += 1
                        continue
                    rel = str(p.relative_to(root))
                    if rel in seen_rels:
                        continue
                    seen_rels.add(rel)
                    total_seen += 1
                    sub_seen += 1
                    low = p.name.lower()
                    if low == "skill.md":
                        skill_files.append(rel)
                    elif low in INTERESTING_DOCS:
                        doc_files.append(rel)
            except PermissionError:
                continue
    return {
        "top_entries": top_entries[:25],
        "sub_agents": sorted(set(sub_agents))[:30],
        "doc_files": doc_files[:40],
        "skill_files": skill_files[:50],
        "files_scanned": total_seen,
        "sensitive_skipped": skipped_sensitive,
        "scanned_at": _now(),
    }


def scan_and_register(store) -> list[dict]:
    """Detect agents on this machine, perform read-only scan, and save/update handover records."""
    init_schema(store)
    from .oldchat import sources, regular, selected, NAMES
    found = detect_existing_agents()
    try:
        available = {NAMES[k] for k, p in sources() if regular(p)}
        approved = [NAMES[r[0]] for r in selected()[0] if isinstance(r, list) and len(r)==3 and isinstance(r[0], str) and r[0] in NAMES]
    except (OSError, ValueError, TypeError):
        available, approved = set(), []
    for f in found:
        report = safe_scan_dirs(f["found_dirs"])
        msg = (
            f"检测到本机装有「{f['agent_name']}」（{len(f['found_dirs'])} 个目录，"
            f"发现 {len(report['skill_files'])} 份 SKILL.md，{len(report['doc_files'])} 份人设/记忆文档，"
            f"已自动跳过 {report['sensitive_skipped']} 个敏感凭证文件）。"
            "建议先进入「潜伏期」观察并核对交接项，确认后再正式接管。"
        )
        source = {"openclaw":"OpenClaw", "hermes":"Hermes", "zcode":"ZCode CLI"}.get(f["agent_id"])
        if source:
            report["history"] = {"candidate_file":source in available, "selected_sessions":approved.count(source)}
            msg += (" 发现候选历史文件。" if source in available else " 默认位置未找到支持的历史文件。")
            msg += f"已选 {approved.count(source)} 个会话。查询结果以本机 /查旧聊 为准。"
        cur = store._one("SELECT id, status FROM handovers WHERE agent_id=?", (f["agent_id"],))
        if cur:
            store._exec(
                "UPDATE handovers SET bin_path=?, found_dirs=?, report=?, handover_note=?, updated_at=? WHERE id=?",
                (f["bin_path"], json.dumps(f["found_dirs"], ensure_ascii=False),
                 json.dumps(report, ensure_ascii=False), msg, _now(), cur["id"]))
        else:
            store._exec(
                "INSERT INTO handovers(agent_id, agent_name, status, bin_path, found_dirs, report, handover_note, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (f["agent_id"], f["agent_name"], "detected", f["bin_path"],
                 json.dumps(f["found_dirs"], ensure_ascii=False),
                 json.dumps(report, ensure_ascii=False), msg, _now(), _now()))
    return list_handovers(store)


def list_handovers(store) -> list[dict]:
    init_schema(store)
    rows = store._all("SELECT * FROM handovers ORDER BY updated_at DESC, id ASC")
    for r in rows:
        try:
            r["found_dirs"] = json.loads(r.get("found_dirs") or "[]")
        except (TypeError, json.JSONDecodeError):
            r["found_dirs"] = []
        try:
            r["report"] = json.loads(r.get("report") or "{}")
        except (TypeError, json.JSONDecodeError):
            r["report"] = {}
    return rows


def set_handover_status(store, agent_id: str, status: str) -> bool:
    init_schema(store)
    if status not in ("detected", "shadowing", "ready", "taken_over"):
        return False
    return store._exec(
        "UPDATE handovers SET status=?, updated_at=? WHERE agent_id=?",
        (status, _now(), agent_id)).rowcount > 0


def _redact(text: str) -> str:
    from .redact import redact_secrets
    return redact_secrets(text or "")


def _summarize_md(path: Path, rel: str, max_chars: int = 360) -> dict:
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")[:4000]
    except OSError:
        return {"path": rel, "title": path.parent.name if path.name.lower() == "skill.md" else path.name, "summary": ""}
    title = path.parent.name if path.name.lower() == "skill.md" else path.name
    has_fm_name = False
    desc_lines = []
    in_fm = False
    for line in raw.splitlines():
        s = line.strip()
        if s == "---":
            in_fm = not in_fm
            continue
        if in_fm:
            m = re.match(r"^(name|description)\s*:\s*(.+)$", s, re.I)
            if m:
                k, v = m.group(1).lower(), m.group(2).strip().strip("'\"")
                if k == "name" and v:
                    title = v
                    has_fm_name = True
                elif k == "description" and v:
                    desc_lines.append(v)
            continue
        if not s:
            continue
        if s.startswith("#"):
            if not has_fm_name and title in (path.name, path.parent.name):
                title = s.lstrip("# ").strip()
            continue
        desc_lines.append(s)
        if len(" ".join(desc_lines)) >= max_chars:
            break
    summary = _redact(" ".join(desc_lines))[:max_chars]
    return {"path": rel, "title": _redact(title)[:60], "summary": summary}


def run_handover_digest(store, agent_id: str) -> dict:
    """Read safe non-secret SKILL.md & doc summaries, save handover briefing to report, notes, and memories."""
    from .journal import add_note

    init_schema(store)
    row = store._one("SELECT * FROM handovers WHERE agent_id=?", (agent_id,))
    if not row:
        return {"ok": False, "error": "未找到该 Agent 的探测记录，请先点击「检测本机状态」"}
    try:
        dirs = json.loads(row.get("found_dirs") or "[]")
    except (TypeError, json.JSONDecodeError):
        dirs = []
    try:
        report = json.loads(row.get("report") or "{}")
    except (TypeError, json.JSONDecodeError):
        report = {}

    skills: list[dict] = []
    docs: list[dict] = []
    for d in dirs:
        root = Path(d).expanduser()
        if not root.is_dir():
            continue
        for rel in (report.get("skill_files") or [])[:30]:
            p = (root / rel).resolve()
            if p.is_file() and root.resolve() in p.parents and not SKIP_SECRET_PAT.search(p.name):
                skills.append(_summarize_md(p, rel, 220))
        for rel in (report.get("doc_files") or [])[:12]:
            p = (root / rel).resolve()
            if p.is_file() and root.resolve() in p.parents and not SKIP_SECRET_PAT.search(p.name):
                docs.append(_summarize_md(p, rel, 360))

    digest = {
        "skills": skills[:30],
        "docs": docs[:12],
        "digested_at": _now(),
    }
    report["digest"] = digest

    # Build readable handover briefing
    lines = [f"# {row['agent_name']} 交接清单（自动只读摘要，已脱敏）", ""]
    if row.get("bin_path"):
        lines.append(f"- 程序路径：`{row['bin_path']}`")
    if dirs:
        lines.append(f"- 工作目录：{', '.join(dirs)}")
    lines.append(f"- 技能（{len(skills)} 份）：")
    for s in skills[:20]:
        lines.append(f"  - **{s['title']}** (`{s['path']}`): {s['summary'][:120]}")
    if docs:
        lines.append(f"- 人设/记忆文档（{len(docs)} 份）：")
        for doc in docs[:8]:
            lines.append(f"  - **{doc['title']}** (`{doc['path']}`): {doc['summary'][:160]}")
    brief_text = "\n".join(lines)[:4000]

    add_note(
        store,
        "diary",
        f"[交接] {row['agent_name']} 技能与文档清单",
        brief_text,
        summary=f"含 {len(skills)} 份技能、{len(docs)} 份文档（只读脱敏）",
        tags=f"handover,{agent_id}",
    )

    skill_names = "、".join(s["title"] for s in skills[:8])
    mem_text = (
        f"本机曾使用「{row['agent_name']}」（{len(skills)} 份技能，{len(docs)} 份文档）。"
        + (f"主要技能：{skill_names}" if skill_names else "")
    )[:240]
    existing = {m["content"] for m in store.list_memories()}
    if mem_text not in existing:
        store.add_memory("fact", mem_text, importance=3)

    note = (
        f"已完成「{row['agent_name']}」只读交接摘要：提取 {len(skills)} 份技能、"
        f"{len(docs)} 份人设/记忆文档（已脱敏），已存入「手账笔记」和「长期记忆」。"
        "以上仅含技能和文档。历史对话须另选会话，可在本机用 /查旧聊 核对。"
    )
    store._exec(
        "UPDATE handovers SET report=?, handover_note=?, updated_at=? WHERE agent_id=?",
        (json.dumps(report, ensure_ascii=False), note, _now(), agent_id),
    )
    return {"ok": True, "skills_count": len(skills), "docs_count": len(docs), "handovers": list_handovers(store)}


def assign_handover_to_bot(store, agent_id: str, bot_id: int | None = None,
                           new_bot_name: str = "") -> dict:
    """Assign a handed-over agent's digested skills/docs to an existing bot or create a new worker bot."""
    init_schema(store)
    row = store._one("SELECT * FROM handovers WHERE agent_id=?", (agent_id,))
    if not row:
        return {"ok": False, "error": "未找到该 Agent 的探测记录"}
    try:
        report = json.loads(row.get("report") or "{}")
    except (TypeError, json.JSONDecodeError):
        report = {}
    if not report.get("digest"):
        dig = run_handover_digest(store, agent_id)
        if not dig.get("ok"):
            return dig
        row = store._one("SELECT * FROM handovers WHERE agent_id=?", (agent_id,))
        report = json.loads(row.get("report") or "{}")

    digest = report.get("digest") or {}
    skills = digest.get("skills") or []
    docs = digest.get("docs") or []
    skill_titles = [s["title"] for s in skills[:20]]
    kw_part = ",".join(s["title"] for s in skills[:10])
    inherit_block = (
        f"\n\n【交接自本机「{row['agent_name']}」（只读脱敏）】\n"
        f"- 技能（{len(skills)} 份）：{'、'.join(skill_titles) or '无'}\n"
        + "\n".join(f"- 技能摘要 {s['title']}：{s['summary'][:120]}" for s in skills[:12])
        + ("\n" + "\n".join(f"- 文档摘要 {d['title']}：{d['summary'][:150]}" for d in docs[:6]) if docs else "")
    ).strip()

    if bot_id:
        bot = store.get_bot(int(bot_id))
        if not bot:
            return {"ok": False, "error": "目标 Bot 不存在"}
        merged_prompt = (bot.get("system_prompt") or "") + "\n\n" + inherit_block
        merged_kw = ",".join(filter(None, [bot.get("keywords") or "", kw_part]))
        store.update_bot(int(bot_id), system_prompt=merged_prompt.strip(), keywords=merged_kw)
        target_id, target_name = int(bot_id), bot["name"]
    else:
        bname = (new_bot_name or row["agent_name"]).strip()[:24]
        duty = f"接管并继承本机「{row['agent_name']}」的技能与工作上下文（{len(skills)} 份技能，{len(docs)} 份文档）"
        target_id = store.add_bot(
            name=bname,
            duty=duty,
            keywords=kw_part,
            system_prompt=inherit_block,
        )
        target_name = bname

    report["assigned_bot"] = {"id": target_id, "name": target_name, "assigned_at": _now()}
    note = f"已将「{row['agent_name']}」的交接能力与文档上下文分配给 Bot「{target_name}」。"
    store._exec(
        "UPDATE handovers SET report=?, handover_note=?, updated_at=? WHERE agent_id=?",
        (json.dumps(report, ensure_ascii=False), note, _now(), agent_id),
    )
    return {
        "ok": True,
        "bot_id": target_id,
        "bot_name": target_name,
        "bots": store.list_bots(),
        "handovers": list_handovers(store),
    }


def _token_score(haystack: str, bot: dict) -> int:
    h = (haystack or "").lower()
    raw_terms = re.split(r"[\s,，、；;:/|]+", f"{bot.get('name','')} {bot.get('keywords','')} {bot.get('duty','')}")
    score = 0
    seen = set()
    for t in raw_terms:
        t = t.strip().lower()
        if len(t) < 2 or t in seen:
            continue
        seen.add(t)
        if t in h:
            score += 2 if t == (bot.get("name") or "").strip().lower() else 1
    return score


def auto_assign_handover(store, agent_id: str) -> dict:
    """Automatically assign a handed-over agent to the best matching existing bot, or create a new one."""
    init_schema(store)
    row = store._one("SELECT * FROM handovers WHERE agent_id=?", (agent_id,))
    if not row:
        return {"ok": False, "error": "未找到该 Agent 的探测记录"}
    try:
        report = json.loads(row.get("report") or "{}")
    except (TypeError, json.JSONDecodeError):
        report = {}
    if report.get("assigned_bot") and store.get_bot(int(report["assigned_bot"]["id"])):
        return {
            "ok": True,
            "already_assigned": True,
            "bot_id": report["assigned_bot"]["id"],
            "bot_name": report["assigned_bot"]["name"],
            "bots": store.list_bots(),
            "handovers": list_handovers(store),
        }
    if not report.get("digest"):
        dig = run_handover_digest(store, agent_id)
        if not dig.get("ok"):
            return dig
        row = store._one("SELECT * FROM handovers WHERE agent_id=?", (agent_id,))
        report = json.loads(row.get("report") or "{}")

    digest = report.get("digest") or {}
    haystack = " ".join(
        [row["agent_name"], row["agent_id"]]
        + [f"{s.get('title','')} {s.get('summary','')}" for s in (digest.get("skills") or [])]
        + [f"{d.get('title','')} {d.get('summary','')}" for d in (digest.get("docs") or [])]
    )
    best_bot = None
    best_score = 0
    for b in store.list_bots():
        # Exact name match wins immediately (prevents duplicate bots on re-runs)
        if b["name"].strip().lower() in (row["agent_name"].strip().lower(), row["agent_id"].strip().lower()):
            best_bot = b
            best_score = 99
            break
        sc = _token_score(haystack, b)
        if sc > best_score:
            best_score = sc
            best_bot = b

    if best_bot and best_score >= 2:
        res = assign_handover_to_bot(store, agent_id, bot_id=best_bot["id"])
        res["auto_reason"] = f"匹配到现有 Bot「{best_bot['name']}」（相关度 {best_score}）"
    else:
        res = assign_handover_to_bot(store, agent_id, bot_id=None, new_bot_name=row["agent_name"])
        res["auto_reason"] = f"未匹配到合适现有 Bot，已自动新建「{row['agent_name']}」"
    return res
