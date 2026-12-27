"""Hermes-style Self-Evolution Engine: lessons learned, skill drafts, static eval, atomic promote & rollback."""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS lessons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    domain TEXT DEFAULT 'general',
    mistake TEXT NOT NULL,
    fix TEXT NOT NULL,
    source TEXT DEFAULT 'user_correction',  -- user_correction | task_failure | nightly
    applied_count INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS skill_drafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    content TEXT NOT NULL,
    reason TEXT DEFAULT '',
    status TEXT DEFAULT 'pending',          -- pending | approved | rejected | rolled_back
    prev_backup TEXT DEFAULT '',
    had_previous INTEGER DEFAULT 0,
    eval_score INTEGER DEFAULT 0,
    eval_note TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    resolved_at TEXT
);
"""

_SECRET_RE = re.compile(r"(ghp_[A-Za-z0-9]{12,}|sk-[A-Za-z0-9]{12,}|BEGIN [A-Z ]*PRIVATE KEY)")


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def _clean_slug(raw: str) -> str:
    s = re.sub(r"[^a-z0-9-]+", "-", (raw or "").strip().lower()).strip("-")
    return s or f"skill-{datetime.now():%m%d%H%M}"


def init_schema(store) -> None:
    with store._lock:
        store.db.executescript(SCHEMA)
        store.db.commit()


# ------------------------------------------------------------------ lessons
def record_lesson(store, domain: str, mistake: str, fix: str, source: str = "user_correction") -> int:
    init_schema(store)
    mistake = (mistake or "").strip()
    fix = (fix or "").strip()
    if not mistake or not fix:
        raise ValueError("mistake 和 fix 不能为空")
    dup = store._one("SELECT id FROM lessons WHERE mistake=? AND fix=?", (mistake, fix))
    if dup:
        return dup["id"]
    cur = store._exec(
        "INSERT INTO lessons(domain, mistake, fix, source, created_at) VALUES (?,?,?,?,?)",
        ((domain or "general").strip(), mistake, fix, source, _now()))
    return cur.lastrowid


def list_lessons(store, domain: str | None = None, limit: int = 40) -> list[dict]:
    init_schema(store)
    if domain:
        return store._all("SELECT * FROM lessons WHERE domain=? ORDER BY id DESC LIMIT ?", (domain, int(limit)))
    return store._all("SELECT * FROM lessons ORDER BY id DESC LIMIT ?", (int(limit),))


def delete_lesson(store, lesson_id: int) -> bool:
    init_schema(store)
    return store._exec("DELETE FROM lessons WHERE id=?", (int(lesson_id),)).rowcount > 0


def lessons_for_prompt(store, limit: int = 8, query: str = "") -> list[str]:
    q = (query or "").strip().lower()
    if not q:
        rows = list_lessons(store, limit=limit)
    else:
        pool = list_lessons(store, limit=max(60, int(limit) * 6))
        tokens: set[str] = set(re.findall(r"[a-z0-9_]{2,}", q))
        for seg in re.findall(r"[\u4e00-\u9fff]{2,}", q):
            for i in range(len(seg) - 1):
                tokens.add(seg[i:i + 2])
        # Boost domain-specific hits cleanly; preserve recency as tie-breaker
        if tokens:
            def _score(r: dict) -> tuple[int, int]:
                hay = f"{r.get('domain','')} {r.get('mistake','')} {r.get('fix','')}".lower()
                hits = sum(1 for tok in tokens if tok in hay)
                return (hits, int(r.get("id") or 0))
            rows = sorted(pool, key=_score, reverse=True)[:int(limit)]
        else:
            rows = pool[:int(limit)]
    return [f"- [{r['domain']}] 避免「{r['mistake']}」→ 应该「{r['fix']}」" for r in rows]


# ------------------------------------------------------------ static eval
def evaluate_skill_draft(slug: str, title: str, content: str) -> tuple[int, str, bool]:
    """Deterministic safety & quality gate before a skill draft can be promoted."""
    issues = []
    score = 100
    if not slug or not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,60}", slug):
        return 0, "slug 格式非法（需为 2-61 位小写字母/数字/短横线）", False
    if _SECRET_RE.search(content or "") or _SECRET_RE.search(title or ""):
        return 0, "安全拦截：检测到疑似 API Key / 私钥内容，禁止入库", False
    if len((title or "").strip()) < 2:
        score -= 30
        issues.append("标题过短")
    body = (content or "").strip()
    if len(body) < 20:
        score -= 40
        issues.append("步骤内容过短（建议至少 20 字）")
    elif len(body) > 12000:
        score -= 25
        issues.append("内容过长（建议精简至 12000 字内以省 Token）")
    if not re.search(r"(^|\n)\s*(\d+[.)]|[-*•])\s+", body):
        score -= 15
        issues.append("建议拆成编号或列表步骤便于复用")
    score = max(0, min(100, score))
    passed = score >= 50
    note = "通过静态安全与结构校验" if not issues else "；".join(issues)
    return score, note, passed


# ------------------------------------------------------------ skill drafts
def propose_skill_draft(store, slug: str, title: str, description: str, content: str,
                        reason: str = "") -> dict:
    init_schema(store)
    s = _clean_slug(slug)
    score, note, passed = evaluate_skill_draft(s, title, content)
    if not passed and score == 0:
        raise ValueError(note)
    cur = store._exec(
        "INSERT INTO skill_drafts(slug, title, description, content, reason, status, eval_score, eval_note, created_at) "
        "VALUES (?,?,?,?,?,'pending',?,?,?)",
        (s, title.strip(), (description or "").strip(), content.strip(),
         (reason or "").strip(), score, note, _now()))
    return store._one("SELECT * FROM skill_drafts WHERE id=?", (cur.lastrowid,))


def list_drafts(store, status: str | None = None, limit: int = 40) -> list[dict]:
    init_schema(store)
    if status:
        return store._all("SELECT * FROM skill_drafts WHERE status=? ORDER BY id DESC LIMIT ?", (status, int(limit)))
    return store._all("SELECT * FROM skill_drafts ORDER BY (status='pending') DESC, id DESC LIMIT ?", (int(limit),))


def _safe_skill_paths(workspace: Path, slug: str) -> tuple[Path, Path]:
    ws = workspace.resolve()
    skill_file = (ws / "skills" / slug / "SKILL.md").resolve()
    bak_dir = (ws / ".skill_backups" / slug).resolve()
    if ws not in skill_file.parents or ws not in bak_dir.parents:
        raise PermissionError("路径越界")
    return skill_file, bak_dir


def approve_draft(store, workspace: Path, draft_id: int) -> dict:
    init_schema(store)
    d = store._one("SELECT * FROM skill_drafts WHERE id=?", (int(draft_id),))
    if not d or d["status"] != "pending":
        return {"ok": False, "error": "草案不存在或已处理"}
    score, note, passed = evaluate_skill_draft(d["slug"], d["title"], d["content"])
    if not passed:
        return {"ok": False, "error": f"静态评测未通过（{score}分）：{note}"}
    skill_file, bak_dir = _safe_skill_paths(workspace, d["slug"])
    prev_backup, had_prev = "", 0
    if skill_file.is_file():
        had_prev = 1
        bak_dir.mkdir(parents=True, exist_ok=True)
        bak_path = bak_dir / f"SKILL-{datetime.now():%Y%m%d-%H%M%S-%f}.md"
        bak_path.write_text(skill_file.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
        prev_backup = str(bak_path.relative_to(workspace.resolve()))
    skill_file.parent.mkdir(parents=True, exist_ok=True)
    md = (
        f"---\ntitle: {d['title']}\n"
        f"description: {d['description'] or d['title']}\n"
        f"updated_at: {datetime.now():%Y-%m-%d %H:%M}\n"
        f"eval_score: {score}\n---\n\n{d['content'].strip()}\n"
    )
    skill_file.write_text(md, encoding="utf-8")
    store._exec(
        "UPDATE skill_drafts SET status='approved', prev_backup=?, had_previous=?, eval_score=?, eval_note=?, resolved_at=? WHERE id=?",
        (prev_backup, had_prev, score, note, _now(), d["id"]))
    return {"ok": True, "slug": d["slug"], "eval_score": score, "backup": prev_backup}


def reject_draft(store, draft_id: int) -> bool:
    init_schema(store)
    return store._exec(
        "UPDATE skill_drafts SET status='rejected', resolved_at=? WHERE id=? AND status='pending'",
        (_now(), int(draft_id))).rowcount > 0


def rollback_draft(store, workspace: Path, draft_id: int) -> dict:
    init_schema(store)
    d = store._one("SELECT * FROM skill_drafts WHERE id=?", (int(draft_id),))
    if not d or d["status"] != "approved":
        return {"ok": False, "error": "只能回滚已批准上线的草案"}
    skill_file, _ = _safe_skill_paths(workspace, d["slug"])
    if d["had_previous"] and d["prev_backup"]:
        bak_file = (workspace.resolve() / d["prev_backup"]).resolve()
        if workspace.resolve() not in bak_file.parents or not bak_file.is_file():
            return {"ok": False, "error": "找不到对应的历史备份文件"}
        skill_file.parent.mkdir(parents=True, exist_ok=True)
        skill_file.write_text(bak_file.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
    else:
        if skill_file.is_file():
            skill_file.unlink()
    store._exec("UPDATE skill_drafts SET status='rolled_back', resolved_at=? WHERE id=?", (_now(), d["id"]))
    return {"ok": True, "slug": d["slug"]}


def reflect_and_propose(store, workspace: Path) -> list[dict]:
    """Derive honest, zero-hallucination Skill drafts strictly from real DB lessons & completed bot tasks."""
    init_schema(store)
    created = []
    # 1) Consolidate unpromoted lessons by domain
    lessons = list_lessons(store, limit=50)
    by_domain: dict[str, list[dict]] = {}
    for ls in lessons:
        by_domain.setdefault(ls["domain"] or "general", []).append(ls)
    for domain, items in by_domain.items():
        slug = _clean_slug(f"lessons-{domain}")
        exists = store._one("SELECT id FROM skill_drafts WHERE slug=? AND status='pending'", (slug,))
        if exists:
            continue
        lines = [f"{i+1}. 避免：{it['mistake']} → 正确做法：{it['fix']}" for i, it in enumerate(items[:15])]
        d = propose_skill_draft(
            store, slug, f"{domain} 避坑与经验规范",
            f"根据 {len(items)} 条真实纠正/踩坑教训自动提炼",
            "\n".join(lines),
            reason=f"来自 {len(items)} 条历史教训自动归纳",
        )
        created.append(d)

    # 2) Consolidate repeated successful bot workflows
    tasks = [t for t in store.list_bot_tasks(limit=40) if t["status"] == "done"]
    by_bot: dict[str, list[dict]] = {}
    for t in tasks:
        by_bot.setdefault(t["bot_name"], []).append(t)
    for bname, items in by_bot.items():
        if len(items) < 2:
            continue
        slug = _clean_slug(f"playbook-{bname}")
        exists = store._one("SELECT id FROM skill_drafts WHERE slug=? AND status='pending'", (slug,))
        if exists:
            continue
        lines = [f"{i+1}. 参考任务「{it['task'][:60]}」的完成口径并核实原始数据。" for i, it in enumerate(items[:8])]
        d = propose_skill_draft(
            store, slug, f"{bname} 常用工作流",
            f"根据 {len(items)} 次成功派单自动提炼",
            "\n".join(lines),
            reason=f"来自员工 Bot「{bname}」的 {len(items)} 次成功交付",
        )
        created.append(d)
    return created


def growth_report(store) -> dict:
    init_schema(store)
    lessons = list_lessons(store, limit=100)
    drafts = list_drafts(store, limit=100)
    return {
        "lesson_count": len(lessons),
        "pending_drafts": sum(1 for d in drafts if d["status"] == "pending"),
        "approved_drafts": sum(1 for d in drafts if d["status"] == "approved"),
        "rolled_back_drafts": sum(1 for d in drafts if d["status"] == "rolled_back"),
    }
