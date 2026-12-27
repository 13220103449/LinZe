CREATE TABLE IF NOT EXISTS health_checks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  checked_at TEXT NOT NULL,
  ok INTEGER NOT NULL,
  http_status INTEGER DEFAULT 0,
  latency_ms INTEGER DEFAULT 0,
  version TEXT DEFAULT '',
  note TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_health_checked_at ON health_checks(checked_at DESC);
