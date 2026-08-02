"""SQLite connection handling: one file, WAL mode, foreign keys, dict rows."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from db.schema import create_schema

DEFAULT_DB_FILENAME = "friday.db"


def connect(path: Path) -> sqlite3.Connection:
    """Open (creating if needed) the database at *path* and ensure its schema.

    ``check_same_thread=False`` because the assistant loop, the FastAPI
    server and the tray can all hold this connection - callers serialise
    writes themselves (every mutation here is a single statement or an
    explicit transaction), same guarantee SQLite's own locking gives.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    create_schema(conn)
    return conn
