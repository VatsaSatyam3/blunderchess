"""Connection helpers and schema bootstrap for the BlunderChess position store."""

from __future__ import annotations

import sqlite3
from pathlib import Path

# src/blunderchess/db.py -> repo root
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = ROOT / "data" / "blunderchess.db"
SCHEMA = ROOT / "schema.sql"


def connect(db_path: Path | str = DEFAULT_DB) -> sqlite3.Connection:
    """Open a connection with row access by name and foreign keys enforced.

    `check_same_thread=False` is required for the web app: FastAPI may enter and
    exit a sync dependency on two different threadpool threads, and closing a
    SQLite connection is thread-checked. Each request still gets its own
    connection, so nothing is shared across threads.
    """
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: Path | str = DEFAULT_DB) -> sqlite3.Connection:
    """Create any missing tables and return an open connection."""
    conn = connect(db_path)
    conn.executescript(SCHEMA.read_text())
    conn.commit()
    return conn
