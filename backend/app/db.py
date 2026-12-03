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


def init_db() -> None:
    conn = connect()
    try:
        conn.executescript(SCHEMA)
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
