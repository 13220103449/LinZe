"""Read-only PostgreSQL query helper for Starbucks `sbuxcn` database (pure stdlib host).

Credentials stay strictly inside the subprocess reading
`~/.openclaw/private/pg-sbuxcn/connection.json` — passwords NEVER enter chat
history, LLM context, logs, or error strings.

Enforces read-only access at two independent layers:
  1. SQL validator: single statement only; must start with SELECT / WITH / EXPLAIN;
     rejects mutating DDL/DML and dangerous server functions.
  2. Engine level: executes `SET default_transaction_read_only = on`,
     `SET statement_timeout = '15000'`, and `BEGIN READ ONLY` before running SQL.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

from .redact import redact_secrets
from .shell_env import sanitize_subprocess_env

_DEFAULT_CONN_PATH = Path.home() / ".openclaw" / "private" / "pg-sbuxcn" / "connection.json"
_DEFAULT_VENV_PY = Path.home() / ".openclaw" / "pg_venv" / "bin" / "python3"

_BLOCKED_SQL_RE = re.compile(
    r"\b("
    r"INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|GRANT|REVOKE|COPY|CALL|DO|"
    r"SET|RESET|LOCK|VACUUM|REINDEX|CLUSTER|ANALYZE|PREPARE|EXECUTE|DEALLOCATE|"
    r"LISTEN|NOTIFY|UNLISTEN|DISCARD|SECURITY|MERGE|"
    r"PG_READ_FILE|PG_READ_BINARY_FILE|PG_WRITE_FILE|PG_LS_DIR|PG_EXECUTE_SERVER_PROGRAM|"
    r"LO_IMPORT|LO_EXPORT|DBLINK|PG_TERMINATE_BACKEND|PG_CANCEL_BACKEND"
    r")\b",
    re.IGNORECASE,
)

_HELPER_SCRIPT = r"""
import json, sys, datetime, decimal
from pathlib import Path
import pg8000

req = json.loads(sys.stdin.read())
conn_path = Path(req["conn_path"]).expanduser()
sql = req["sql"]
max_rows = int(req["max_rows"])

cfg = json.loads(conn_path.read_text(encoding="utf-8"))
conn = pg8000.connect(
    host=cfg["host"],
    port=int(cfg.get("port") or 5432),
    user=cfg["user"],
    password=cfg["password"],
    database=cfg["database"],
    timeout=12,
)
try:
    cur = conn.cursor()
    cur.execute("SET default_transaction_read_only = on")
    cur.execute("SET statement_timeout = '15000'")
    cur.execute("BEGIN READ ONLY")
    try:
        cur.execute(sql)
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        print(json.dumps({
            "ok": False,
            "error_code": "SQL_ERROR",
            "error": f"{type(exc).__name__}: {str(exc)[:300]}",
            "hint": "先用 load_skill('sbux-pg-schema') 核对准确表名与字段名（业务表 store_id='49962'；sbux_scrap.transaction_date 用斜杠 'YYYY/MM/DD'；sbux_daily_sales 列为 orders/net_revenue_tax_included_cents/discounts_cents）。",
        }, ensure_ascii=False))
        raise SystemExit(0)
    cols = [d[0] for d in (cur.description or [])]
    fetched = cur.fetchmany(max_rows + 1)
    truncated = len(fetched) > max_rows
    rows = fetched[:max_rows]
    def _ser(v):
        if v is None or isinstance(v, (bool, int, float, str)):
            return v
        if isinstance(v, (datetime.datetime, datetime.date, datetime.time)):
            return v.isoformat()
        if isinstance(v, decimal.Decimal):
            return float(v)
        return str(v)
    out_rows = [[_ser(x) for x in r] for r in rows]
    conn.rollback()
    print(json.dumps({
        "ok": True,
        "columns": cols,
        "rows": out_rows,
        "row_count": len(out_rows),
        "truncated": truncated,
    }, ensure_ascii=False))
finally:
    try:
        conn.close()
    except Exception:
        pass
"""


def _strip_sql_comments_and_strings(sql: str) -> str:
    """Remove string literals and SQL comments so keyword checks ignore literal text."""
    out: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        # Line comment
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            nl = sql.find("\n", i + 2)
            i = n if nl < 0 else nl + 1
            out.append(" ")
            continue
        # Block comment
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            end = sql.find("*/", i + 2)
            if end < 0:
                return ""
            i = end + 2
            out.append(" ")
            continue
        # Single-quoted literal
        if ch == "'":
            i += 1
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            out.append(" '' ")
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def validate_readonly_sql(sql: str) -> tuple[bool, str, str]:
    """Validate that `sql` is a single strictly read-only SELECT/WITH/EXPLAIN query."""
    raw = (sql or "").strip()
    if not raw:
        return False, "", "SQL 不能为空"
    # Strip trailing single semicolon
    cleaned = raw.rstrip(";").strip()
    if not cleaned:
        return False, "", "SQL 不能为空"
    stripped = _strip_sql_comments_and_strings(cleaned)
    if not stripped.strip():
        return False, "", "SQL 无法解析或注释未闭合"
    if ";" in stripped:
        return False, "", "仅允许单条只读 SQL 语句（禁止分号多语句）"
    first_match = re.match(r"^\s*([a-zA-Z]+)", stripped)
    if not first_match or first_match.group(1).upper() not in ("SELECT", "WITH", "EXPLAIN"):
        return False, "", "仅允许 SELECT / WITH / EXPLAIN 只读查询"
    bad = _BLOCKED_SQL_RE.search(stripped)
    if bad:
        return False, "", f"禁止在只读查询中使用关键字：{bad.group(1).upper()}"
    return True, cleaned, ""


def sbux_pg_query(
    sql: str,
    *,
    max_rows: int = 100,
    conn_path: str | Path | None = None,
    venv_py: str | Path | None = None,
    timeout: int = 25,
) -> dict[str, Any]:
    """Execute one strictly read-only query against `sbuxcn` PostgreSQL."""
    ok, clean_sql, err = validate_readonly_sql(sql)
    if not ok:
        return {"ok": False, "error_code": "SQL_BLOCKED", "error": err}
    cp = Path(conn_path) if conn_path else _DEFAULT_CONN_PATH
    py = Path(venv_py) if venv_py else _DEFAULT_VENV_PY
    if not cp.is_file():
        return {"ok": False, "error_code": "CONN_MISSING", "error": "未找到 sbuxcn 数据库连接配置"}
    if not py.is_file():
        return {"ok": False, "error_code": "VENV_MISSING", "error": "未找到 pg_venv Python 环境"}

    cap = max(1, min(500, int(max_rows or 100)))
    env, _ = sanitize_subprocess_env(mode="scrub")
    payload = json.dumps({"conn_path": str(cp), "sql": clean_sql, "max_rows": cap}, ensure_ascii=False)
    try:
        proc = subprocess.run(
            [str(py), "-c", _HELPER_SCRIPT],
            input=payload,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error_code": "PG_TIMEOUT", "error": redact_secrets(str(exc))[:300]}

    raw = (proc.stdout or "").strip()
    if proc.returncode != 0 or not raw:
        detail = redact_secrets((proc.stderr or raw or f"exit {proc.returncode}").strip())[-400:]
        return {"ok": False, "error_code": "PG_ERROR", "error": detail}
    try:
        data = json.loads(raw[raw.find("{"):])
        return data if isinstance(data, dict) else {"ok": False, "error": "返回格式异常"}
    except json.JSONDecodeError:
        return {"ok": False, "error": redact_secrets(raw)[:400]}
