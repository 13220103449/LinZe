"""Harness²: Recursive Agent Harnessing integrated into LinZe (pure stdlib).

Core architecture adapted from `google-research/harness2` (Apache-2.0, Google LLC):
  - Editable component tree (always-on persona/guardrails/tool_guidance, skills, scripts, sub_agents)
  - Task-level recursion: Propose (invariant + domain edits) -> Probe -> Compose
    supporting both `parallel` (`agg`: explore wider) and `sequential` (`seq`: refine deeper)
  - Exact budget ledger: R = 4k rollouts, P = 3k improvement stages, duplicate-label guard
  - Blind anonymized selection (`A`, `B`, ...) using deterministic seeded shuffle
  - Harnessing-level recursion: persistent per-domain Experience Library (`INDEX.md` +
    full adopted component tree + `EXPERIENCE.md` with cue/lesson/evidence gate)
  - Safe one-click promote into LinZe's live workspace skills (backed up) & `evolve.lessons`
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from .redact import redact_secrets

Tree = dict[str, str]
ALWAYS_ON_FILES = ("persona.md", "guardrails.md", "tool_guidance.md")
ALWAYS_ON_MAX_CHARS = 24_000
_NAME_RE = r"[a-z0-9][a-z0-9_\-]*"
_SKILL_RE = re.compile(rf"^skills/({_NAME_RE})/SKILL\.md$")
_SCRIPT_RE = re.compile(r"^scripts/[a-z0-9_][a-z0-9_]*\.py$")
_SUBAGENT_RE = re.compile(rf"^sub_agents/({_NAME_RE})/AGENT\.md$")
_SECRET_RE = re.compile(r"(ghp_[A-Za-z0-9]{12,}|sk-[A-Za-z0-9]{12,}|BEGIN [A-Z ]*PRIVATE KEY)")
_FORBIDDEN_LEAK_RE = re.compile(r"(?:grader_verdict|ground_truth_answer|rubric_score_override)", re.I)

SCHEMA = """
CREATE TABLE IF NOT EXISTS harness2_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task TEXT NOT NULL,
    domain TEXT NOT NULL DEFAULT 'general',
    mode TEXT NOT NULL DEFAULT 'parallel',   -- parallel | sequential
    k INTEGER NOT NULL DEFAULT 1,
    chosen_id TEXT DEFAULT '',
    chosen_label TEXT DEFAULT '',
    why TEXT DEFAULT '',
    experience_json TEXT DEFAULT '{}',
    ledger_json TEXT DEFAULT '{}',
    diff_json TEXT DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'completed', -- completed | promoted | failed
    created_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def init_schema(store) -> None:
    with store._lock:
        store.db.executescript(SCHEMA)
        store.db.commit()


# ------------------------------------------------------------ surface / tree
def normalize_rel(rel: str) -> str:
    r = str(rel).strip().replace("\\", "/")
    if r.startswith("/") or ".." in r.split("/"):
        raise ValueError(f"路径越界：{rel!r}")
    while r.startswith("./"):
        r = r[2:]
    return r.strip("/")


def is_allowed(rel: str) -> bool:
    try:
        r = normalize_rel(rel)
    except ValueError:
        return False
    return (
        r in ALWAYS_ON_FILES
        or bool(_SKILL_RE.fullmatch(r))
        or bool(_SCRIPT_RE.fullmatch(r))
        or bool(_SUBAGENT_RE.fullmatch(r))
    )


def domain_slug(domain: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff_-]+", "-", (domain or "general").strip()).strip("-_")
    return (s or "general")[:48]


def task_slug(task: str) -> str:
    h = hashlib.sha1((task or "task").encode("utf-8")).hexdigest()[:8]
    head = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "_", (task or "task").strip())[:18].strip("_")
    return f"{head or 'task'}_{h}"


def skill_names(tree: Tree) -> list[str]:
    return sorted({m.group(1) for rel in tree if (m := _SKILL_RE.fullmatch(rel))})


def subagent_names(tree: Tree) -> list[str]:
    return sorted({m.group(1) for rel in tree if (m := _SUBAGENT_RE.fullmatch(rel))})


def always_on_text(tree: Tree) -> str:
    return "\n\n".join(tree.get(a, "") for a in ALWAYS_ON_FILES)


def autotrigger(tree: Tree) -> list[str]:
    """Ensure every SKILL.md has a trigger line in tool_guidance.md (within cap)."""
    body = always_on_text(tree)
    fixed: list[str] = []
    for name in skill_names(tree):
        if name in body:
            continue
        fm = tree.get(f"skills/{name}/SKILL.md", "")[:600]
        m = re.search(r"^description:\s*(.+)$", fm, re.M)
        desc = m.group(1).strip().rstrip(".") if m else f"遇到 {name} 相关任务时复用"
        line = f"- skill `{name}`：{desc}"
        cur = tree.get("tool_guidance.md", "")
        if len(always_on_text(tree)) + len(line) + 2 > ALWAYS_ON_MAX_CHARS:
            continue
        tree["tool_guidance.md"] = (cur.rstrip() + "\n" + line) if cur.strip() else line
        body = always_on_text(tree)
        fixed.append(name)
    return fixed


def diff_summary(before: Tree, after: Tree) -> dict:
    bkeys, akeys = set(before), set(after)
    return {
        "added": sorted(akeys - bkeys),
        "removed": sorted(bkeys - akeys),
        "modified": sorted(k for k in (bkeys & akeys) if before[k] != after[k]),
    }


def validate_tree(tree: Tree) -> None:
    errs: list[str] = []
    if not tree:
        raise ValueError("Harness 树不能为空")
    for rel, content in tree.items():
        if not is_allowed(rel):
            errs.append(f"非法组件路径：{rel}")
            continue
        if _SECRET_RE.search(content or ""):
            errs.append(f"{rel} 包含疑似密钥/私钥，已拦截")
        if _FORBIDDEN_LEAK_RE.search(content or ""):
            errs.append(f"{rel} 包含禁止的评测答案泄漏标记")
        if rel.endswith(".py"):
            try:
                compile(content or "", rel, "exec")
            except SyntaxError as exc:
                errs.append(f"{rel} Python 语法错误: {exc.msg} (line {exc.lineno})")
    ao_len = len(always_on_text(tree))
    if ao_len > ALWAYS_ON_MAX_CHARS:
        errs.append(f"常驻上下文超限：{ao_len} > {ALWAYS_ON_MAX_CHARS} 字符")
    if errs:
        raise ValueError("；".join(errs))


def snapshot_workspace_tree(workspace: Path, persona_text: str = "") -> Tree:
    """Build the initial baseline c1..c8 tree from LinZe's live workspace."""
    tree: Tree = {
        "persona.md": (persona_text or "你是林泽，用户的私人 AI 总指挥。")[:6000],
        "guardrails.md": "- 严禁伪造未查到的数据。\n- 高危删除/发布/密钥操作必须经过审批。",
        "tool_guidance.md": "- 优先复用已有 SKILL.md。\n- 耗时任务异步入队，不阻塞主对话。",
    }
    sdir = workspace / "skills"
    if sdir.is_dir():
        for d in sorted(sdir.iterdir()):
            f = d / "SKILL.md"
            if d.is_dir() and f.is_file():
                slug = re.sub(r"[^a-z0-9_\-]+", "_", d.name.lower()).strip("_-") or "skill"
                tree[f"skills/{slug}/SKILL.md"] = f.read_text(encoding="utf-8", errors="replace")[:8000]
    return tree


def inventory(tree: Tree) -> dict:
    return {
        "always_on_chars": len(always_on_text(tree)),
        "skills": skill_names(tree),
        "scripts": sorted(r for r in tree if _SCRIPT_RE.fullmatch(r)),
        "sub_agents": subagent_names(tree),
        "total_files": len(tree),
    }


# ------------------------------------------------------------ budget ledger
def expected_rollouts(k: int) -> int:
    return 4 * int(k)


def expected_sessions(k: int) -> int:
    return 3 * int(k)


@dataclass
class LedgerEntry:
    kind: str  # rollout | session
    label: str
    detail: str = ""


@dataclass
class Ledger:
    mode: str
    k: int
    entries: list[LedgerEntry] = field(default_factory=list)

    def rollout(self, label: str, detail: str = "") -> None:
        self.entries.append(LedgerEntry("rollout", label, detail))

    def session(self, label: str, detail: str = "") -> None:
        self.entries.append(LedgerEntry("session", label, detail))

    @property
    def R(self) -> int:
        return sum(1 for e in self.entries if e.kind == "rollout")

    @property
    def P(self) -> int:
        return sum(1 for e in self.entries if e.kind == "session")

    def assert_identity(self) -> None:
        rl = [e.label for e in self.entries if e.kind == "rollout"]
        sl = [e.label for e in self.entries if e.kind == "session"]
        dupes = sorted({x for x in rl if rl.count(x) > 1} | {x for x in sl if sl.count(x) > 1})
        if dupes or self.R != expected_rollouts(self.k) or self.P != expected_sessions(self.k):
            raise AssertionError(
                f"Harness² budget mismatch ({self.mode}-{self.k}): R={self.R}/{expected_rollouts(self.k)}, "
                f"P={self.P}/{expected_sessions(self.k)}, dupes={dupes}"
            )

    def to_dict(self) -> dict:
        return {
            "mode": self.mode,
            "k": self.k,
            "R": self.R,
            "expected_R": expected_rollouts(self.k),
            "P": self.P,
            "expected_P": expected_sessions(self.k),
            "rollouts": [e.label for e in self.entries if e.kind == "rollout"],
            "sessions": [e.label for e in self.entries if e.kind == "session"],
        }


# ------------------------------------------------------------ library (R)
def has_experience(exp: dict | None) -> bool:
    return isinstance(exp, dict) and all(
        isinstance(exp.get(k), str) and exp[k].strip()
        for k in ("cue", "lesson", "evidence")
    )


class Library:
    """Persistent per-domain Experience Library storing full adopted harness trees."""

    def __init__(self, root: Path, domain: str):
        self.root = Path(root)
        self.domain = (domain or "general").strip() or "general"
        self.dir = self.root / domain_slug(self.domain)
        self.index = self.dir / "INDEX.md"

    def entry_dir(self, tid: str) -> Path:
        return self.dir / "harnesses" / tid

    def entries(self) -> list[str]:
        hd = self.dir / "harnesses"
        return sorted(p.name for p in hd.iterdir() if p.is_dir()) if hd.is_dir() else []

    def add(self, tid: str, tree: Tree, *, task: str, why: str, label: str,
            experience: dict, run_id: int | None = None) -> Path | None:
        if not has_experience(experience):
            return None
        validate_tree(tree)
        ed = self.entry_dir(tid)
        hdir = ed / "harness"
        shutil.rmtree(hdir, ignore_errors=True)
        hdir.mkdir(parents=True, exist_ok=True)
        for rel, body in tree.items():
            target = (hdir / normalize_rel(rel)).resolve()
            if hdir.resolve() not in target.parents:
                raise PermissionError("路径越界")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(redact_secrets(body), encoding="utf-8")
        inv = inventory(tree)
        lines = [
            f"# {task}",
            "",
            f"- run_id: {run_id or 'local'}",
            f"- adopted: `{label}`",
            f"- domain: {self.domain}",
            f"- skills: {', '.join(inv['skills']) or '(none)'}",
            f"- always_on_chars: {inv['always_on_chars']}",
            "",
            "## Why chosen",
            redact_secrets(why.strip()),
            "",
            "## Transferable lesson",
            f"- **cue**: {redact_secrets(experience['cue'].strip())}",
            f"- **lesson**: {redact_secrets(experience['lesson'].strip())}",
            f"- **evidence**: {redact_secrets(experience['evidence'].strip())}",
            f"- **confidence**: {experience.get('confidence', 'medium')}",
            "",
        ]
        (ed / "EXPERIENCE.md").write_text("\n".join(lines), encoding="utf-8")
        self.rebuild_index()
        return ed

    def read_tree(self, tid: str) -> Tree:
        hdir = self.entry_dir(tid) / "harness"
        out: Tree = {}
        if not hdir.is_dir():
            return out
        for p in sorted(hdir.rglob("*")):
            if p.is_file():
                rel = str(p.relative_to(hdir)).replace("\\", "/")
                if is_allowed(rel):
                    out[rel] = p.read_text(encoding="utf-8", errors="replace")
        return out

    def forget(self, tid: str) -> bool:
        ed = self.entry_dir(tid)
        if not ed.is_dir():
            return False
        shutil.rmtree(ed, ignore_errors=True)
        self.rebuild_index()
        return True

    def rebuild_index(self) -> Path:
        rows = [
            f"# Harness² Experience Library — {self.domain}",
            "",
            "每条记录保存经 Propose–Probe–Compose 对比选出的完整组件树与证据支撑经验。",
            "",
        ]
        names = self.entries()
        if not names:
            rows.append("_(empty)_")
        for nm in names:
            ed = self.dir / "harnesses" / nm
            exp_path = ed / "EXPERIENCE.md"
            cue = ""
            if exp_path.is_file():
                for ln in exp_path.read_text(encoding="utf-8", errors="replace").splitlines():
                    if ln.startswith("- **cue**:"):
                        cue = ln.split(":", 1)[1].strip()
                        break
            rows += [f"## `harnesses/{nm}/`", f"- cue: {cue or '(none)'}", ""]
        self.dir.mkdir(parents=True, exist_ok=True)
        self.index.write_text("\n".join(rows), encoding="utf-8")
        return self.index


def list_library_entries(data_dir: Path) -> list[dict]:
    root = Path(data_dir) / "harness2_library"
    if not root.is_dir():
        return []
    out: list[dict] = []
    for ddir in sorted(root.iterdir()):
        hroot = ddir / "harnesses"
        if not ddir.is_dir() or not hroot.is_dir():
            continue
        for ed in sorted(hroot.iterdir()):
            exp_p = ed / "EXPERIENCE.md"
            if not ed.is_dir() or not exp_p.is_file():
                continue
            txt = exp_p.read_text(encoding="utf-8", errors="replace")
            meta = {"domain": ddir.name, "entry_id": ed.name, "cue": "", "lesson": "", "evidence": "", "adopted": "", "title": ed.name}
            for ln in txt.splitlines():
                if ln.startswith("# "):
                    meta["title"] = ln[2:].strip()
                elif ln.startswith("- adopted:"):
                    meta["adopted"] = ln.split(":", 1)[1].strip().strip("`")
                elif ln.startswith("- **cue**:"):
                    meta["cue"] = ln.split(":", 1)[1].strip()
                elif ln.startswith("- **lesson**:"):
                    meta["lesson"] = ln.split(":", 1)[1].strip()
                elif ln.startswith("- **evidence**:"):
                    meta["evidence"] = ln.split(":", 1)[1].strip()
            out.append(meta)
    return out


# ------------------------------------------------------------ selection
def _anon_id(idx: int) -> str:
    out = ""
    n = idx + 1
    while n:
        n, rem = divmod(n - 1, 26)
        out = chr(ord("A") + rem) + out
    return out


def assign_anon_ids(labels: list[str], *, task: str, k: int, mode: str) -> dict[str, str]:
    seed = int(hashlib.sha1(f"{task}|{k}|{mode}".encode("utf-8")).hexdigest()[:12], 16)
    ordered = sorted(labels)
    random.Random(seed).shuffle(ordered)
    return {_anon_id(i): lbl for i, lbl in enumerate(ordered)}


# ------------------------------------------------------ propose/probe/compose
def _default_propose(base_tree: Tree, dim: str, task: str, domain: str, step: int,
                     prior_lessons: list[str], llm_fn: Callable[[str], str] | None = None) -> Tree:
    """Propose an invariant (`INV`) or domain (`DOM`) harness edit using LLM or deterministic template."""
    cand = dict(base_tree)
    s_slug = domain_slug(domain).lower()
    s_slug = re.sub(r"[^a-z0-9_\-]+", "_", s_slug).strip("_-") or "task"
    if llm_fn is not None:
        prompt = (
            f"你是 Harness² 的编辑者，任务领域：{domain}，维度：{dim}（INV=通用流程优化，DOM=领域专精优化）。\n"
            f"任务：{task}\n"
            f"已有经验：\n" + ("\n".join(f"- {x}" for x in prior_lessons[-4:]) or "（无）") + "\n\n"
            "请只输出一个 JSON 对象，键为允许的文件路径（如 guardrails.md、tool_guidance.md、"
            f"skills/{s_slug}/SKILL.md），值为精简可执行的 Markdown 规则（不超过 600 字，勿含密钥）。"
        )
        try:
            raw = llm_fn(prompt)
            m = re.search(r"\{[\s\S]*\}", raw or "")
            if m:
                patch = json.loads(m.group(0))
                if isinstance(patch, dict):
                    for rel, body in patch.items():
                        if is_allowed(str(rel)) and isinstance(body, str) and body.strip():
                            cand[normalize_rel(str(rel))] = redact_secrets(body.strip())[:4000]
                    autotrigger(cand)
                    validate_tree(cand)
                    return cand
        except Exception:  # noqa: BLE001
            pass

    # Deterministic structured refinement (works offline & in unit tests like harness2-demo)
    if dim == "INV":
        rule = f"- [INV#{step}] 处理「{task[:40]}」前先核对关键事实与约束，完成后列出已验证项与缺口。"
        cur = cand.get("guardrails.md", "").rstrip()
        if rule not in cur:
            cand["guardrails.md"] = (cur + "\n" + rule).strip()
    elif dim == "DOM":
        skill_path = f"skills/{s_slug}/SKILL.md"
        lesson_hint = f"\n- 复用经验：{prior_lessons[-1][:120]}" if prior_lessons else ""
        cand[skill_path] = (
            f"---\ntitle: {domain} 专项流程 (v{step})\n"
            f"description: 处理 {domain} 类任务（如 {task[:36]}）时的可执行检查清单\n---\n\n"
            f"1. 明确「{task[:60]}」的输入来源、核心指标与交付格式。\n"
            "2. 优先检索已有记忆与技能，不凭空编造未核实数据。\n"
            "3. 输出前完成异常项、截止时间与一致性自检。" + lesson_hint + "\n"
        )
        autotrigger(cand)
    else:  # COMPOSE
        cur = cand.get("tool_guidance.md", "").rstrip()
        note = f"- [COMPOSE#{step}] 已融合通用护栏与 {domain} 专项检查清单。"
        if note not in cur:
            cand["tool_guidance.md"] = (cur + "\n" + note).strip()
    validate_tree(cand)
    return cand


def _merge_trees(base: Tree, *edits: Tree) -> Tree:
    out = dict(base)
    for tr in edits:
        for rel, body in tr.items():
            if rel in base and base[rel] == body:
                continue
            if rel in ALWAYS_ON_FILES and rel in out and out[rel] != body:
                # Union non-duplicate lines so parallel INV + DOM insights compose cleanly
                seen = set(out[rel].splitlines())
                extra = [ln for ln in body.splitlines() if ln.strip() and ln not in seen]
                if extra:
                    out[rel] = (out[rel].rstrip() + "\n" + "\n".join(extra)).strip()
            else:
                out[rel] = body
    autotrigger(out)
    validate_tree(out)
    return out


def _score_candidate_heuristically(base_tree: Tree, cand_tree: Tree, task: str) -> tuple[float, str]:
    """Deterministic contrast score used when blind judging without external benchmark ground truth."""
    diff = diff_summary(base_tree, cand_tree)
    n_changed = len(diff["added"]) + len(diff["modified"])
    n_skills = len(skill_names(cand_tree))
    ao_len = len(always_on_text(cand_tree))
    # Favor concise edits that add reusable structure (skills/guardrails) without bloating always-on text
    bloat_penalty = max(0.0, (ao_len - 4000) / 10_000.0)
    score = n_changed * 2.0 + n_skills * 1.5 - bloat_penalty
    why = f"变更 {n_changed} 项组件（新增 {len(diff['added'])}，优化 {len(diff['modified'])}），技能总数 {n_skills}，常驻文本 {ao_len} 字符。"
    return round(score, 3), why


def run_recursion(
    store,
    workspace: Path,
    task: str,
    domain: str = "general",
    mode: str = "parallel",
    k: int = 1,
    *,
    persona_text: str = "",
    llm_fn: Callable[[str], str] | None = None,
) -> dict:
    """Execute one Harness² task-level + harnessing-level recursion cycle."""
    init_schema(store)
    task = (task or "").strip()
    if not task:
        return {"ok": False, "error": "任务描述不能为空"}
    domain = (domain or "general").strip() or "general"
    norm_mode = "sequential" if str(mode).lower().startswith("seq") else "parallel"
    k = max(1, min(3, int(k or 1)))
    token_mode = "seq" if norm_mode == "sequential" else "agg"

    base_tree = snapshot_workspace_tree(workspace, persona_text)
    lib = Library(Path(store.data_dir) / "harness2_library", domain)
    prior_lessons = [
        e["lesson"] for e in list_library_entries(Path(store.data_dir))
        if e["domain"] == domain_slug(domain) and e["lesson"]
    ]

    ledger = Ledger(mode=token_mode, k=k)
    trees: dict[str, Tree] = {}
    outputs: dict[str, tuple[float, str]] = {}
    finals: list[str] = []

    if norm_mode == "parallel":
        # Shared k base probes
        for i in range(1, k + 1):
            ledger.rollout(f"base{i}")
        inv_trees, dom_trees = [], []
        for i in range(1, k + 1):
            ledger.session(f"inv{i}")
            tr_i = _default_propose(base_tree, "INV", task, domain, i, prior_lessons, llm_fn)
            inv_trees.append(tr_i)
            trees[f"inv{i}"] = tr_i
            ledger.rollout(f"inv{i}")

            ledger.session(f"dom{i}")
            tr_d = _default_propose(base_tree, "DOM", task, domain, i, prior_lessons, llm_fn)
            dom_trees.append(tr_d)
            trees[f"dom{i}"] = tr_d
            ledger.rollout(f"dom{i}")
        for i in range(1, k + 1):
            ledger.session(f"agg{i}")
            merged = _merge_trees(base_tree, inv_trees[i - 1], dom_trees[i - 1])
            merged = _default_propose(merged, "COMPOSE", task, domain, i, prior_lessons, None)
            lbl = f"agg{i}"
            trees[lbl] = merged
            finals.append(lbl)
            ledger.rollout(lbl)
            outputs[lbl] = _score_candidate_heuristically(base_tree, merged, task)
    else:
        cur_tree = dict(base_tree)
        for t in range(1, k + 1):
            ledger.rollout(f"base{t}")
            ledger.session(f"inv{t}")
            tr_i = _default_propose(cur_tree, "INV", task, domain, t, prior_lessons, llm_fn)
            trees[f"inv{t}"] = tr_i
            ledger.rollout(f"inv{t}")

            ledger.session(f"dom{t}")
            tr_d = _default_propose(cur_tree, "DOM", task, domain, t, prior_lessons, llm_fn)
            trees[f"dom{t}"] = tr_d
            ledger.rollout(f"dom{t}")

            ledger.session(f"c{t}")
            cur_tree = _merge_trees(cur_tree, tr_i, tr_d)
            cur_tree = _default_propose(cur_tree, "COMPOSE", task, domain, t, prior_lessons, None)
            lbl = f"c{t}"
            trees[lbl] = cur_tree
            finals.append(lbl)
            ledger.rollout(lbl)
            outputs[lbl] = _score_candidate_heuristically(base_tree, cur_tree, task)

    ledger.assert_identity()

    # Blind anonymized selection across finals
    id_map = assign_anon_ids(finals, task=task, k=k, mode=token_mode)
    best_anon = max(id_map.keys(), key=lambda aid: (outputs[id_map[aid]][0], aid))
    chosen_label = id_map[best_anon]
    chosen_tree = trees[chosen_label]
    why = outputs[chosen_label][1]
    diff = diff_summary(base_tree, chosen_tree)

    experience = {
        "cue": f"遇到「{domain}」领域类似「{task[:40]}」的任务",
        "lesson": f"采用 {norm_mode} (k={k}) 递归组合：{why}",
        "evidence": f"预算 R={ledger.R}/{expected_rollouts(k)}, P={ledger.P}/{expected_sessions(k)}；匿名盲选选中 {best_anon}（{chosen_label}）",
        "confidence": "medium" if llm_fn is not None else "low-deterministic",
    }

    cur = store._exec(
        """INSERT INTO harness2_runs(task, domain, mode, k, chosen_id, chosen_label, why, experience_json, ledger_json, diff_json, status, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,'completed',?)""",
        (task, domain, norm_mode, k, best_anon, chosen_label, why,
         json.dumps(experience, ensure_ascii=False),
         json.dumps(ledger.to_dict(), ensure_ascii=False),
         json.dumps(diff, ensure_ascii=False), _now()),
    )
    run_id = cur.lastrowid
    entry_id = task_slug(task)
    lib.add(entry_id, chosen_tree, task=task, why=why, label=chosen_label, experience=experience, run_id=run_id)
    return {
        "ok": True,
        "run_id": run_id,
        "entry_id": entry_id,
        "domain": domain,
        "mode": norm_mode,
        "k": k,
        "chosen_id": best_anon,
        "chosen_label": chosen_label,
        "id_map": id_map,
        "why": why,
        "experience": experience,
        "ledger": ledger.to_dict(),
        "diff": diff,
        "inventory": inventory(chosen_tree),
    }


def list_runs(store, limit: int = 20) -> list[dict]:
    init_schema(store)
    rows = store._all("SELECT * FROM harness2_runs ORDER BY id DESC LIMIT ?", (int(limit),))
    out = []
    for r in rows:
        d = dict(r)
        for jf, key in (("experience_json", "experience"), ("ledger_json", "ledger"), ("diff_json", "diff")):
            try:
                d[key] = json.loads(d.get(jf) or "{}")
            except json.JSONDecodeError:
                d[key] = {}
        out.append(d)
    return out


def promote_library_entry(store, workspace: Path, domain: str, entry_id: str) -> dict:
    """Safely promote an adopted Harness² entry's skills & lesson into LinZe live workspace + evolve."""
    from .evolve import record_lesson

    lib = Library(Path(store.data_dir) / "harness2_library", domain)
    tree = lib.read_tree(entry_id)
    if not tree:
        return {"ok": False, "error": "经验库中未找到该条目"}
    validate_tree(tree)
    promoted_skills: list[str] = []
    for rel, body in tree.items():
        m = _SKILL_RE.fullmatch(rel)
        if not m:
            continue
        slug = m.group(1)
        dest = (workspace / "skills" / slug / "SKILL.md").resolve()
        if workspace.resolve() not in dest.parents:
            continue
        if dest.is_file():
            bdir = workspace / ".skill_backups" / slug
            bdir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dest, bdir / f"SKILL-{datetime.now():%Y%m%d-%H%M%S}.md")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(body, encoding="utf-8")
        promoted_skills.append(slug)

    entries = [e for e in list_library_entries(Path(store.data_dir)) if e["domain"] == domain_slug(domain) and e["entry_id"] == entry_id]
    lesson_id = None
    if entries and entries[0].get("lesson"):
        lesson_id = record_lesson(
            store, domain=domain,
            mistake=f"仅用单次默认提示处理 {entries[0]['cue']}",
            fix=entries[0]["lesson"],
            source="harness2",
        )
    return {"ok": True, "promoted_skills": promoted_skills, "lesson_id": lesson_id}


def delete_library_entry(store, domain: str, entry_id: str) -> dict:
    lib = Library(Path(store.data_dir) / "harness2_library", domain)
    return {"ok": lib.forget(entry_id)}
