"""SQLite access: WAL, one serialised writer (BEGIN IMMEDIATE) with jittered retry."""
import random
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from app.config import get_settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  mime_type TEXT NOT NULL,
  source_format TEXT NOT NULL,
  detected_family TEXT NOT NULL,
  families TEXT NOT NULL,
  flags TEXT NOT NULL,
  title TEXT,
  language TEXT,
  page_count INTEGER,
  original_key TEXT NOT NULL,
  current_version INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'ready',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS document_versions (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL REFERENCES documents(id),
  version_number INTEGER NOT NULL,
  storage_key TEXT NOT NULL,
  checksum TEXT NOT NULL,
  note TEXT,
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(document_id, version_number)
);
CREATE INDEX IF NOT EXISTS idx_versions_doc ON document_versions(document_id);

CREATE TABLE IF NOT EXISTS proposals (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL REFERENCES documents(id),
  base_version INTEGER NOT NULL,
  task_id TEXT,
  operation TEXT NOT NULL,
  target TEXT NOT NULL,
  original TEXT,
  rationale TEXT NOT NULL DEFAULT '',
  evidence TEXT NOT NULL DEFAULT '[]',
  validation TEXT NOT NULL,
  status TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT 'agent',
  recommended_alternative TEXT,
  error TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_proposals_doc ON proposals(document_id, status);
CREATE TABLE IF NOT EXISTS proposal_alternatives (
  proposal_id TEXT NOT NULL REFERENCES proposals(id),
  id TEXT NOT NULL,
  content TEXT NOT NULL,
  original TEXT,
  explanation TEXT NOT NULL DEFAULT '',
  validation TEXT NOT NULL,
  PRIMARY KEY (proposal_id, id)
);
CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY,
  proposal_id TEXT NOT NULL REFERENCES proposals(id),
  decision TEXT NOT NULL,
  selected_alternative_id TEXT,
  user_id TEXT NOT NULL,
  token TEXT NOT NULL,
  reason TEXT,
  consumed_at TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_approvals_prop ON approvals(proposal_id);
CREATE TABLE IF NOT EXISTS applied_changes (
  id TEXT PRIMARY KEY,
  proposal_id TEXT NOT NULL REFERENCES proposals(id),
  document_id TEXT NOT NULL,
  document_version INTEGER NOT NULL,
  operation_result TEXT NOT NULL,
  applied_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS exports (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL REFERENCES documents(id),
  source_version INTEGER NOT NULL,
  format TEXT NOT NULL,
  storage_key TEXT NOT NULL,
  filename TEXT NOT NULL,
  status TEXT NOT NULL,
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attachments (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  filename TEXT NOT NULL,
  mime TEXT NOT NULL,
  storage_key TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS idempotency (
  scope TEXT NOT NULL,
  key TEXT NOT NULL,
  fingerprint TEXT NOT NULL,
  response TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (scope, key)
);
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  actor_type TEXT NOT NULL,
  actor_id TEXT NOT NULL,
  action TEXT NOT NULL,
  resource_type TEXT NOT NULL,
  resource_id TEXT NOT NULL,
  document_id TEXT,
  metadata TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_audit_doc ON audit_log(document_id, id);
CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,              -- chat | agent
  parent_task_id TEXT REFERENCES tasks(id),
  session_id TEXT NOT NULL,        -- = document id for chat sessions
  document_ids TEXT NOT NULL,
  agent TEXT,
  input TEXT NOT NULL,
  status TEXT NOT NULL,            -- created|queued|running|completed|failed|cancelled
  plan TEXT,
  output TEXT,
  error TEXT,
  exit_reason TEXT,
  tokens INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  started_at TEXT,
  completed_at TEXT,
  attachments TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_session ON tasks(session_id, status);
CREATE INDEX IF NOT EXISTS idx_tasks_parent ON tasks(parent_task_id);
CREATE TABLE IF NOT EXISTS task_events (
  task_id TEXT NOT NULL REFERENCES tasks(id),
  seq INTEGER NOT NULL,
  event TEXT NOT NULL,
  payload TEXT NOT NULL,
  ts TEXT NOT NULL,
  PRIMARY KEY (task_id, seq)
);
CREATE TABLE IF NOT EXISTS findings (
  id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL REFERENCES documents(id),
  task_id TEXT,
  agent TEXT,
  finding_type TEXT NOT NULL,
  severity TEXT NOT NULL,
  description TEXT NOT NULL,
  evidence TEXT NOT NULL,
  confidence REAL,
  status TEXT NOT NULL DEFAULT 'open',
  dimension TEXT,
  review TEXT,
  documents TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_findings_doc ON findings(document_id, status);
CREATE TABLE IF NOT EXISTS document_facts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  document_id TEXT NOT NULL REFERENCES documents(id),
  version INTEGER NOT NULL,
  fact_type TEXT NOT NULL,
  normalized_value TEXT NOT NULL,
  label TEXT NOT NULL,
  source_element_id TEXT NOT NULL,
  context TEXT,
  metadata TEXT NOT NULL DEFAULT '{}',
  UNIQUE(document_id, version, source_element_id, label, normalized_value)
);
CREATE TABLE IF NOT EXISTS chat_messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL,
  role TEXT NOT NULL,
  content TEXT NOT NULL,
  task_id TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_session ON chat_messages(session_id, id);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
"""

_write_lock = threading.Lock()


def db_path() -> Path:
    return get_settings().data_dir / "docagent.sqlite"


def connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=1000")
    return conn


MIGRATIONS = [  # (table, column, ddl) - additive columns for databases created by older stages
    ("findings", "dimension", "TEXT"),
    ("findings", "review", "TEXT"),
    ("tasks", "attachments", "TEXT"),
    ("findings", "documents", "TEXT"),
]


def init_db() -> None:
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        for table, column, ddl in MIGRATIONS:
            cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
            if column not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
    finally:
        conn.close()


@contextmanager
def read():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def write(patience_s: float = 20.0):
    """Serialised write transaction; retries on SQLITE_BUSY with jitter (time-based patience)."""
    conn = connect()
    deadline = time.monotonic() + patience_s
    try:
        with _write_lock:
            while True:
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    break
                except sqlite3.OperationalError as exc:
                    if "locked" not in str(exc) or time.monotonic() > deadline:
                        raise
                    time.sleep(random.uniform(0.02, 0.15))
            try:
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
    finally:
        conn.close()


def audit(conn, actor_type: str, actor_id: str, action: str, resource_type: str,
          resource_id: str, document_id: str | None = None, metadata: dict | None = None) -> None:
    """Append an audit row inside the caller's transaction."""
    import json
    from datetime import UTC, datetime

    conn.execute(
        "INSERT INTO audit_log (ts, actor_type, actor_id, action, resource_type, resource_id,"
        " document_id, metadata) VALUES (?,?,?,?,?,?,?,?)",
        (datetime.now(UTC).isoformat(), actor_type, actor_id, action, resource_type,
         resource_id, document_id, json.dumps(metadata or {})),
    )
