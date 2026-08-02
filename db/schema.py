"""The SQLite schema.  Pure DDL - no business logic, no queries.

``catalog_entries`` is one table for every named, spoken-of collection
(applications, folders, projects, websites, workspaces, drives) rather than
one table per kind: the columns each kind needs are almost entirely
type-specific (a project's ``port``, a website's ``search_url``), so they live
in ``data`` as JSON and ``entity_type`` tells them apart.  Aliases are
genuinely relational - many rows, one column, looked up independently of the
entity - so they get their own table instead of a JSON array.
"""

from __future__ import annotations

import sqlite3

SCHEMA_VERSION = 2

_DDL = """
CREATE TABLE IF NOT EXISTS db_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    section TEXT PRIMARY KEY,
    data    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS assistant (
    id   INTEGER PRIMARY KEY CHECK (id = 1),
    data TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS catalog_entries (
    entity_type TEXT NOT NULL,
    key         TEXT NOT NULL,
    data        TEXT NOT NULL,
    enabled     INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (entity_type, key)
);

CREATE TABLE IF NOT EXISTS aliases (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type TEXT NOT NULL,
    entity_key  TEXT NOT NULL,
    alias       TEXT NOT NULL,
    UNIQUE (entity_type, alias)
);
CREATE INDEX IF NOT EXISTS idx_aliases_entity
    ON aliases (entity_type, entity_key);

CREATE TABLE IF NOT EXISTS commands (
    name        TEXT PRIMARY KEY,
    patterns    TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    defaults    TEXT NOT NULL DEFAULT '{}',
    type        TEXT,
    enabled     INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS reminders (
    id               TEXT PRIMARY KEY,
    message          TEXT NOT NULL,
    interval_seconds REAL NOT NULL,
    retry_seconds    REAL NOT NULL,
    created_at       TEXT NOT NULL,
    due_at           TEXT NOT NULL,
    awaiting_ack     INTEGER NOT NULL DEFAULT 0,
    fire_count       INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS history (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    time     TEXT NOT NULL,
    command  TEXT NOT NULL,
    success  INTEGER NOT NULL,
    intent   TEXT NOT NULL DEFAULT '',
    duration REAL NOT NULL DEFAULT 0,
    detail   TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_history_time ON history (time);

-- Phase 5 memory layer. `history` already answers "what did I run" (per
-- action); these answer "what was said" and "what does Friday remember" -
-- genuinely new data, not a duplicate of history or the catalog tables.

-- One row per voice turn: the transcript and what was spoken back. `history`
-- stays the action-execution log (command/success/duration); this is the
-- conversational log (including turns with no action at all, e.g. "hello").
CREATE TABLE IF NOT EXISTS conversations (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    time       TEXT NOT NULL,
    transcript TEXT NOT NULL,
    response   TEXT NOT NULL DEFAULT '',
    intent     TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_conversations_time ON conversations (time);

-- Free-text "remember ..." / "forget ..." notes.
CREATE TABLE IF NOT EXISTS notes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    text       TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notes_text ON notes (text);

-- Freeform key/value preferences that do not already have a settings.yaml
-- section of their own (dashboard UI state, and anything future features add
-- without needing a schema change). Assistant name, wake words, voice/speech
-- engines and AI settings already live in `settings`/`assistant` - never
-- duplicated here.
CREATE TABLE IF NOT EXISTS preferences (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Structured facts ("my VPS IP is ...") distinct from free-text notes -
-- looked up by key. This *is* the table originally reserved as
-- `learned_items`; Phase 5 is what it was reserved for.
CREATE TABLE IF NOT EXISTS memories (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    key        TEXT NOT NULL,
    value      TEXT NOT NULL,
    category   TEXT NOT NULL DEFAULT 'general',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_memories_key ON memories (key);
CREATE INDEX IF NOT EXISTS idx_memories_category ON memories (category);

-- Recently accessed projects/applications - structured recency the catalog
-- and history tables cannot answer on their own (history has the raw
-- command text, not "this counts as project X"). Recent *commands* are
-- read straight from `history` - not duplicated here.
CREATE TABLE IF NOT EXISTS recent_context (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,
    key         TEXT NOT NULL,
    accessed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recent_context_kind_time
    ON recent_context (kind, accessed_at);
"""


def create_schema(conn: sqlite3.Connection) -> None:
    """Create every table if it does not already exist.  Idempotent."""
    conn.executescript(_DDL)
    conn.execute(
        "INSERT INTO db_meta (key, value) VALUES ('schema_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (str(SCHEMA_VERSION),),
    )
    conn.commit()
