"""Data-only plugin adapters. No extraction, import hooks or child processes."""

import base64
import hashlib
import io
import json
import re
import stat
import zipfile
from pathlib import PurePosixPath

from .memory import now
from .skills import configure, triggers

MANIFESTS = {
    "linze.json": "LinZe",
    ".workbuddy-plugin/plugin.json": "WorkBuddy",
    ".codebuddy-plugin/plugin.json": "CodeBuddy",
    ".claude-plugin/plugin.json": "Claude-compatible",
    "plugin.json": "豆包工作 / 通用",
}
LIMIT = 2_000_000


def unpack(data):
    blob = base64.b64decode(data, validate=True)
    if len(blob) > LIMIT:
        raise ValueError("archive too large")
    digest = hashlib.sha256(blob).hexdigest()
    if not blob.startswith(b"PK"):
        return {"SKILL.md": blob.decode("utf-8-sig")}, digest
    paths = {}
    seen = set()
    with zipfile.ZipFile(io.BytesIO(blob)) as arc:
        files = arc.infolist()
        if len(files) > 256 or sum(f.file_size for f in files) > 6_000_000:
            raise ValueError("package limits")
        for f in files:
            raw = f.filename.rstrip("/")
            if (
                not raw
                or len(raw) > 320
                or any(p in (".", "..", "") for p in raw.split("/"))
                or any(ch in raw for ch in ("\\", ":"))
                or raw.casefold() in seen
                or stat.S_ISLNK(f.external_attr >> 16)
                or f.flag_bits & 1
            ):
                raise ValueError("unsafe path")
            seen.add(raw.casefold())
            if f.is_dir():
                continue
            if raw.startswith("__MACOSX/"):
                continue
            paths[raw] = None
            if raw.endswith((".md", "plugin.json", "package.json", "linze.json")):
                if f.file_size > 300000:
                    raise ValueError("text too large")
                paths[raw] = arc.read(f).decode("utf-8-sig")
    if not paths:
        raise ValueError("empty")
    roots = {k.split("/")[0] for k in paths}
    if (
        len(roots) == 1
        and all("/" in k for k in paths)
        and not roots
        & {
            "skills",
            "commands",
            ".dsh",
            ".agents",
            ".workbuddy-plugin",
            ".codebuddy-plugin",
            ".claude-plugin",
            "com.doubao",
        }
    ):
        paths = {k.split("/", 1)[1]: v for k, v in paths.items()}
    return paths, digest


def markdown(path, text):
    text = text.replace("\r\n", "\n").strip()
    meta = {}
    if text.startswith("---\n"):
        parts = re.split(r"(?m)^---[ \t]*$", text, maxsplit=2)
        if len(parts) != 3:
            raise ValueError("invalid header")
        for line in parts[1].splitlines():
            k, sep, v = line.partition(":")
            if sep:
                meta[k.strip().lower()] = v.strip().strip("'" + chr(34))
        text = parts[2].strip()
    if any(
        k in meta
        for k in (
            "allowed-tools",
            "hooks",
            "context",
            "agent",
            "invocation",
            "requires",
            "disable-model-invocation",
            "user-invocable",
            "model-invocable",
            "modelinvocable",
            "userinvocable",
        )
    ):
        raise ValueError("constraints require host")
    file = PurePosixPath(path)
    name = (
        meta.get("name")
        or (file.parent.name if file.name == "SKILL.md" else file.stem)
        or "skill"
    )
    if not text or len(text) > 12000:
        raise ValueError("skill size")
    return dict(
        path=path,
        name=name[:90],
        description=meta.get("description", "")[:240],
        body=text,
    )


def inspect_package(data):
    files, digest = unpack(data)
    manifests = [k for k in MANIFESTS if k in files]
    if len(manifests) > 1:
        raise ValueError("ambiguous manifests")
    fmt = MANIFESTS[manifests[0]] if manifests else "通用 Skill"
    meta = json.loads(files[manifests[0]]) if manifests else {}
    if not manifests and any(k.startswith(".dsh/") or k == "cordis.yml" for k in files):
        fmt = "DSH"
    if not manifests and "package.json" in files:
        pkg = json.loads(files["package.json"])
        if "dsh" in str(pkg.get("name")) or "@deepseek-ai/" in files["package.json"]:
            fmt = "DSH"
            meta = pkg
    if fmt.startswith("豆包") and any(k.startswith("com.doubao/") for k in files):
        fmt = "豆包工作"
    skills = []
    omitted = []
    for path, body in files.items():
        if path in manifests:
            continue
        if path == "SKILL.md" or re.fullmatch(
            r"(?:(?:\.dsh|\.agents)/)?skills/(?:[^/]+/SKILL\.md|[^/]+\.md)|commands/[^/]+\.md",
            path,
        ):
            try:
                skills.append(markdown(path, body))
            except ValueError:
                omitted.append(path + " · 受限或不支持的技能")
        elif path not in ("README.md", "LICENSE", "NOTICE"):
            omitted.append(path)
    for k in (
        "mcpServers",
        "hooks",
        "agents",
        "scripts",
        "permissions",
        "dependencies",
    ):
        if k in meta:
            omitted.append("manifest: " + k)
    if len(skills) > 48:
        raise ValueError("too many skills")
    if fmt == "LinZe":
        notes = meta.get("opportunityHints", {})
        for skill in skills:
            hint = notes.get(skill["path"])
            if isinstance(hint, str) and 0 < len(hint) <= 300:
                skill["hint"] = hint
    return dict(
        format=fmt,
        name=str(meta.get("name") or (skills[0]["name"] if skills else fmt))[:100],
        version=str(meta.get("version", "未声明"))[:50],
        digest=digest,
        skills=skills,
        skipped=omitted,
    )


class Plugins:
    def __init__(self, db, router):
        self.router = router
        self.db = db
        with db.db() as c:
            c.executescript("""CREATE TABLE IF NOT EXISTS plugins(
            id INTEGER PRIMARY KEY,scope TEXT,name TEXT,version TEXT,format TEXT,digest TEXT,enabled INTEGER,
            UNIQUE(scope,name));
            CREATE TABLE IF NOT EXISTS bindings(skill INTEGER PRIMARY KEY,plugin INTEGER,path TEXT);
            CREATE TABLE IF NOT EXISTS hints(skill INTEGER PRIMARY KEY, hint TEXT);
            CREATE INDEX IF NOT EXISTS by_plugin ON bindings(plugin);""")

    def list(self, scope):
        with self.db.db() as c:
            return [
                dict(
                    row,
                    entries=[
                        dict(e)
                        for e in c.execute(
                            "SELECT skill,path FROM bindings WHERE plugin=?",
                            (row["id"],),
                        )
                    ],
                )
                for row in c.execute(
                    "SELECT * FROM plugins WHERE scope=? ORDER BY id DESC", (scope,)
                )
            ]

    def install(self, scope, data, digest, chosen):
        pkg = inspect_package(data)
        if pkg["digest"] != digest or not chosen or not isinstance(chosen, dict):
            raise ValueError()
        lookup = {s["path"]: s for s in pkg["skills"]}
        with self.db.db() as c:
            pid = c.execute(
                "INSERT INTO plugins VALUES(NULL,?,?,?,?,?,1)",
                (scope, pkg["name"], pkg["version"], pkg["format"], digest),
            ).lastrowid
            for path, phrases in chosen.items():
                if not isinstance(phrases, list) or not triggers(phrases):
                    raise ValueError()
                source = f"plugin:{pid}:{digest}:{path}"
                sid = c.execute(
                    "INSERT INTO skills VALUES(NULL,?,?,?,'approved')",
                    (scope, lookup[path]["body"], source),
                ).lastrowid
                configure(c, scope, sid, phrases)
                c.execute("INSERT INTO bindings VALUES(?,?,?)", (sid, pid, path))
                if "hint" in lookup[path]:
                    c.execute(
                        "INSERT INTO hints VALUES(?,?)", (sid, lookup[path]["hint"])
                    )
            self.audit(c, scope, pid, "install")
        return pid

    def audit(self, c, scope, pid, action):
        c.execute(
            "INSERT INTO log VALUES(NULL,?,?,?,?)",
            (now(), scope, "policy", json.dumps(dict(plugin=pid, action=action))),
        )

    def change(self, scope, ident, action):
        if action not in ("enable", "disable", "remove"):
            raise ValueError()
        with self.db.db() as c:
            c.execute("BEGIN IMMEDIATE")
            if not c.execute(
                "SELECT 1 FROM plugins WHERE scope=? AND id=?", (scope, ident)
            ).fetchone():
                raise ValueError()
            if action == "remove":
                c.execute(
                    "DELETE FROM hints WHERE skill IN (SELECT skill FROM bindings WHERE plugin=?)",
                    (ident,),
                )
                for table, key in [("routes", "skill"), ("skills", "id")]:
                    c.execute(
                        f"DELETE FROM {table} WHERE scope=? AND {key} IN (SELECT skill FROM bindings WHERE plugin=?)",
                        (scope, ident),
                    )
                c.execute("DELETE FROM bindings WHERE plugin=?", (ident,))
                c.execute("DELETE FROM plugins WHERE id=?", (ident,))
            else:
                c.execute(
                    "UPDATE plugins SET enabled=? WHERE id=?",
                    (int(action == "enable"), ident),
                )
                c.execute(
                    "UPDATE skills SET state=? WHERE scope=? AND id IN (SELECT skill FROM bindings WHERE plugin=?)",
                    ("approved" if action == "enable" else "disabled", scope, ident),
                )
            self.audit(c, scope, ident, action)

    def hint(self, scope, item):
        text = item["title"] + " " + " ".join(item["why"])
        match, _ = self.router.route(scope, text)
        if not match.get("id"):
            return None
        with self.db.db() as c:
            row = c.execute(
                "SELECT h.hint FROM hints h JOIN bindings b ON b.skill=h.skill JOIN plugins p ON p.id=b.plugin WHERE h.skill=? AND p.scope=? AND p.enabled=1",
                (match["id"], scope),
            ).fetchone()
        return row[0] if row else None
