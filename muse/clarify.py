"""Structured `clarify` question cards (adapted from NousResearch/hermes-agent `tools/clarify_tool.py`).

Lets LinZe ask 1-5 structured single-select, multi-select, or open-ended questions in one
interactive card (inline on Web and native Android) instead of dumping plain-text bullet lists.
"""
from __future__ import annotations

import json
from datetime import datetime

from .redact import redact_secrets

MAX_QUESTIONS = 5
MAX_CHOICES = 4
MAX_CHOICE_CHARS = 800
RECOMMENDED_SUFFIX = "（推荐）"

SCHEMA = """
CREATE TABLE IF NOT EXISTS clarifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL DEFAULT 1,
    questions_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending', -- pending | submitted | cancelled
    answers_json TEXT NOT NULL DEFAULT '{}',
    summary_text TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    resolved_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_clarifications_status_cid ON clarifications(status, conversation_id, id);
"""


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def init_schema(store) -> None:
    with store._lock:
        store.db.executescript(SCHEMA)
        store.db.commit()


def strip_recommended(text: str) -> str:
    s = str(text or "").strip()
    for suf in (RECOMMENDED_SUFFIX, "(Recommended)", "（Recommended）"):
        if s.casefold().endswith(suf.casefold()):
            return s[: -len(suf)].strip()
    return s


def mark_recommended(choices: list[str]) -> list[str]:
    if len(choices) < 2:
        return list(choices)
    first = strip_recommended(choices[0])
    return [f"{first} {RECOMMENDED_SUFFIX}"] + list(choices[1:])


def normalize_questions(questions) -> tuple[list[dict] | None, str | None]:
    """Validate and normalize 1..5 questions for interactive card rendering."""
    if not isinstance(questions, list) or not questions:
        return None, "questions 必须是非空数组，例如 [{\"question\": \"...\", \"choices\": [\"A\", \"B\"]}]"
    if len(questions) > MAX_QUESTIONS:
        return None, f"一次最多提出 {MAX_QUESTIONS} 个问题"
    out: list[dict] = []
    for idx, item in enumerate(questions):
        if not isinstance(item, dict):
            return None, f"questions[{idx}] 必须是对象"
        q_text = redact_secrets(str(item.get("question") or "").strip())
        if not q_text:
            return None, f"questions[{idx}].question 不能为空"
        raw_choices = item.get("choices")
        choices: list[str] | None = None
        if raw_choices is not None:
            if not isinstance(raw_choices, list) or not all(isinstance(c, str) for c in raw_choices):
                return None, f"questions[{idx}].choices 必须是字符串数组"
            cleaned: list[str] = []
            for pos, c in enumerate(raw_choices):
                cs = redact_secrets(c.strip())
                if len(cs) > MAX_CHOICE_CHARS:
                    return None, f"questions[{idx}].choices[{pos}] 过长（上限 {MAX_CHOICE_CHARS} 字）"
                if cs:
                    cleaned.append(cs)
            cleaned = cleaned[:MAX_CHOICES]
            if raw_choices and not cleaned:
                return None, f"questions[{idx}].choices 全为空白，请填写有效选项或省略 choices 改为自由输入"
            choices = cleaned or None
        decorated = mark_recommended(choices) if choices else None
        out.append({
            "qid": f"q{idx}",
            "question": q_text,
            "choices": decorated,
            "choices_offered": list(choices) if choices else None,
            "multi_select": bool(item.get("multi_select")) and bool(choices),
        })
    return out, None


def _hydrate(row: dict | None) -> dict | None:
    if not row:
        return None
    d = dict(row)
    try:
        d["questions"] = json.loads(d.get("questions_json") or "[]")
    except (TypeError, json.JSONDecodeError):
        d["questions"] = []
    try:
        d["answers"] = json.loads(d.get("answers_json") or "{}")
    except (TypeError, json.JSONDecodeError):
        d["answers"] = {}
    return d


def create_clarification(store, questions, conversation_id: int = 1) -> tuple[dict | None, str | None]:
    init_schema(store)
    norm, err = normalize_questions(questions)
    if err:
        return None, err
    cur = store._exec(
        "INSERT INTO clarifications(conversation_id, questions_json, status, answers_json, created_at) "
        "VALUES (?,?,'pending','{}',?)",
        (int(conversation_id or 1), json.dumps(norm, ensure_ascii=False), _now()),
    )
    return _hydrate(store._one("SELECT * FROM clarifications WHERE id=?", (cur.lastrowid,))), None


def get_clarification(store, cid: int) -> dict | None:
    init_schema(store)
    return _hydrate(store._one("SELECT * FROM clarifications WHERE id=?", (int(cid),)))


def list_pending_clarifications(store, conversation_id: int | None = None, limit: int = 20) -> list[dict]:
    init_schema(store)
    if conversation_id is not None:
        rows = store._all(
            "SELECT * FROM clarifications WHERE status='pending' AND conversation_id=? ORDER BY id ASC LIMIT ?",
            (int(conversation_id), int(limit)),
        )
    else:
        rows = store._all(
            "SELECT * FROM clarifications WHERE status='pending' ORDER BY id ASC LIMIT ?",
            (int(limit),),
        )
    return [_hydrate(r) for r in rows]


def _clean_answer(raw, multi: bool):
    if raw is None or raw == "":
        return None
    if not multi:
        s = strip_recommended(raw)
        return s or None
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            vals = parsed if isinstance(parsed, list) else [raw]
        except (ValueError, TypeError):
            vals = [raw]
    elif isinstance(raw, (list, tuple)):
        vals = list(raw)
    else:
        vals = [str(raw)]
    cleaned = [strip_recommended(v) for v in vals if strip_recommended(v)]
    return cleaned or None


def resolve_clarification(store, clar_id: int, answers: dict | None = None,
                          cancelled: bool = False) -> dict:
    init_schema(store)
    rec = get_clarification(store, int(clar_id))
    if not rec or rec["status"] != "pending":
        return {"ok": False, "error": "该提问卡片不存在或已处理"}
    if cancelled:
        summary = "用户跳过/取消了本次选择。"
        store._exec(
            "UPDATE clarifications SET status='cancelled', answers_json='{}', summary_text=?, resolved_at=? WHERE id=?",
            (summary, _now(), int(clar_id)),
        )
        return {"ok": True, "status": "cancelled", "summary": summary, "clarification": get_clarification(store, clar_id)}

    raw_map = answers if isinstance(answers, dict) else {}
    cleaned_map: dict[str, object] = {}
    lines: list[str] = []
    for q in rec["questions"]:
        qid = q["qid"]
        val = _clean_answer(raw_map.get(qid), bool(q.get("multi_select")))
        if val is not None:
            cleaned_map[qid] = val
            disp = "、".join(val) if isinstance(val, list) else str(val)
            lines.append(f"- {q['question']} → {disp}")
        else:
            lines.append(f"- {q['question']} → （未填写/跳过）")
    summary = "\n".join(lines)
    store._exec(
        "UPDATE clarifications SET status='submitted', answers_json=?, summary_text=?, resolved_at=? WHERE id=?",
        (json.dumps(cleaned_map, ensure_ascii=False), summary, _now(), int(clar_id)),
    )
    return {
        "ok": True,
        "status": "submitted",
        "answers": cleaned_map,
        "summary": summary,
        "clarification": get_clarification(store, clar_id),
    }
