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
    {"id": "opencode", "name": "OpenCode", "bins": ["opencode"], "dirs": ["~/.config/opencode", "~/.opencode"]},
    {"id": "claude", "name": "Claude Code", "bins": ["claude"], "dirs": ["~/.claude"]},
    {"id": "codex", "name": "OpenAI Codex", "bins": ["codex"], "dirs": ["~/.codex"]},
    {"id": "gemini", "name": "Gemini CLI", "bins": ["gemini"], "dirs": ["~/.gemini"]},
    {"id": "openmaus", "name": "OpenMausBot", "bins": ["openmausbot", "maus"], "dirs": ["~/.openmausbot"]},
]

# Strictly skip sensitive files/folders during handover inspection
SKIP_NAMES = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "Cache", "cache",
    "IndexedDB", "Local Storage", "Session Storage", "Cookies",
}
SKIP_SECRET_PAT = re.compile(
    r"(token|secret|password|passwd|apikey|api_key|credential|auth|key\.pem|id_rsa|id_ed25519|hosts\.yml|\.env$|\.keystore$)",
    re.I,
)
INTERESTING_DOCS = {"readme.md", "soul.md", "agents.md", "memory.md", "skill.md", "persona.md", "heartbeat.md", "tools.md"}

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


def safe_scan_dirs(dirs: list[str], max_files: int = 120) -> dict:
    """Read-only scan collecting structure, SKILL/MEMORY/SOUL docs count & safe titles. Zero secrets read."""
    doc_files: list[str] = []
    skill_files: list[str] = []
    top_entries: list[str] = []
    total_seen = 0
    skipped_sensitive = 0
    for d in dirs:
        root = Path(d).expanduser()
        if not root.is_dir():
            continue
        try:
            for item in sorted(root.iterdir(), key=lambda x: x.name)[:30]:
                if item.name not in SKIP_NAMES:
                    top_entries.append(f"{root.name}/{item.name}" + ("/" if item.is_dir() else ""))
        except PermissionError:
            continue
        try:
            for p in root.rglob("*"):
                if total_seen >= max_files:
                    break
                if any(part in SKIP_NAMES for part in p.parts):
                    continue
                if not p.is_file():
                    continue
                if SKIP_SECRET_PAT.search(p.name):
                    skipped_sensitive += 1
                    continue
                total_seen += 1
                low = p.name.lower()
                if low == "skill.md":
                    skill_files.append(str(p.relative_to(root)))
                elif low in INTERESTING_DOCS:
                    doc_files.append(str(p.relative_to(root)))
        except PermissionError:
            continue
    return {
        "top_entries": top_entries[:25],
        "doc_files": doc_files[:30],
        "skill_files": skill_files[:30],
        "files_scanned": total_seen,
        "sensitive_skipped": skipped_sensitive,
        "scanned_at": _now(),
    }


def scan_and_register(store) -> list[dict]:
    """Detect agents on this machine, perform read-only scan, and save/update handover records."""
    init_schema(store)
    found = detect_existing_agents()
    for f in found:
        report = safe_scan_dirs(f["found_dirs"])
        msg = (
            f"检测到本机装有「{f['agent_name']}」（{len(f['found_dirs'])} 个目录，"
            f"发现 {len(report['skill_files'])} 份 SKILL.md，{len(report['doc_files'])} 份人设/记忆文档，"
            f"已自动跳过 {report['sensitive_skipped']} 个敏感凭证文件）。"
            "建议先进入「潜伏期」观察并核对交接项，确认后再正式接管。"
        )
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
