"""Repositories: parameterized SQL only, no validation, no domain logic.

Each repository reads and writes plain ``dict``/``str``/``float`` values.
Turning those into (or out of) typed domain objects - a ``Reminder``, an
``AppConfig`` - is the job of the callers in :mod:`core`, never of this
module.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _loads(text: str | None, default: Any) -> Any:
    if not text:
        return default
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return default


class SettingsRepository:
    """One JSON blob per top-level ``settings.yaml`` section."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def get(self, section: str) -> dict[str, Any]:
        row = self._conn.execute(
            "SELECT data FROM settings WHERE section = ?", (section,)
        ).fetchone()
        return _loads(row["data"], {}) if row else {}

    def set(self, section: str, data: dict[str, Any]) -> None:
        self._conn.execute(
            "INSERT INTO settings (section, data) VALUES (?, ?) "
            "ON CONFLICT(section) DO UPDATE SET data = excluded.data",
            (section, _dumps(data)),
        )
        self._conn.commit()

    def all_sections(self) -> dict[str, dict[str, Any]]:
        rows = self._conn.execute("SELECT section, data FROM settings").fetchall()
        return {row["section"]: _loads(row["data"], {}) for row in rows}


class AssistantRepository:
    """The single-row assistant identity."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def get(self) -> dict[str, Any]:
        row = self._conn.execute("SELECT data FROM assistant WHERE id = 1").fetchone()
        return _loads(row["data"], {}) if row else {}

    def set(self, data: dict[str, Any]) -> None:
        self._conn.execute(
            "INSERT INTO assistant (id, data) VALUES (1, ?) "
            "ON CONFLICT(id) DO UPDATE SET data = excluded.data",
            (_dumps(data),),
        )
        self._conn.commit()


class CatalogRepository:
    """Applications, folders, projects, websites, workspaces, drives.

    One table (``entity_type`` discriminates the kind) because the operations
    - list, get, upsert, delete, enable/disable, alias lookup - are identical
    across every kind; only the JSON payload shape differs, and that is the
    caller's concern, not this repository's.
    """

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def list(self, entity_type: str) -> dict[str, dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT key, data, enabled FROM catalog_entries WHERE entity_type = ?",
            (entity_type,),
        ).fetchall()
        return {
            row["key"]: {
                **_loads(row["data"], {}),
                "aliases": self.get_aliases(entity_type, row["key"]),
                "enabled": bool(row["enabled"]),
            }
            for row in rows
        }

    def get(self, entity_type: str, key: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT data, enabled FROM catalog_entries WHERE entity_type = ? AND key = ?",
            (entity_type, key),
        ).fetchone()
        if row is None:
            return None
        return {
            **_loads(row["data"], {}),
            "aliases": self.get_aliases(entity_type, key),
            "enabled": bool(row["enabled"]),
        }

    def upsert(
        self,
        entity_type: str,
        key: str,
        data: dict[str, Any],
        *,
        aliases: tuple[str, ...] = (),
        enabled: bool = True,
    ) -> None:
        self._conn.execute(
            "INSERT INTO catalog_entries (entity_type, key, data, enabled) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(entity_type, key) DO UPDATE SET data = excluded.data, "
            "enabled = excluded.enabled",
            (entity_type, key, _dumps(data), int(enabled)),
        )
        self.set_aliases(entity_type, key, aliases)
        self._conn.commit()

    def delete(self, entity_type: str, key: str) -> bool:
        cursor = self._conn.execute(
            "DELETE FROM catalog_entries WHERE entity_type = ? AND key = ?",
            (entity_type, key),
        )
        self._conn.execute(
            "DELETE FROM aliases WHERE entity_type = ? AND entity_key = ?",
            (entity_type, key),
        )
        self._conn.commit()
        return cursor.rowcount > 0

    def set_enabled(self, entity_type: str, key: str, enabled: bool) -> bool:
        cursor = self._conn.execute(
            "UPDATE catalog_entries SET enabled = ? WHERE entity_type = ? AND key = ?",
            (int(enabled), entity_type, key),
        )
        self._conn.commit()
        return cursor.rowcount > 0

    def get_aliases(self, entity_type: str, key: str) -> tuple[str, ...]:
        rows = self._conn.execute(
            "SELECT alias FROM aliases WHERE entity_type = ? AND entity_key = ? "
            "ORDER BY id",
            (entity_type, key),
        ).fetchall()
        return tuple(row["alias"] for row in rows)

    def set_aliases(self, entity_type: str, key: str, aliases: tuple[str, ...]) -> None:
        self._conn.execute(
            "DELETE FROM aliases WHERE entity_type = ? AND entity_key = ?",
            (entity_type, key),
        )
        self._conn.executemany(
            "INSERT OR IGNORE INTO aliases (entity_type, entity_key, alias) "
            "VALUES (?, ?, ?)",
            [(entity_type, key, alias) for alias in aliases],
        )
        self._conn.commit()


class CommandsRepository:
    """Custom intent definitions - the ``intents:`` catalogue."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def list(self) -> dict[str, dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT name, patterns, description, defaults, type, enabled FROM commands"
        ).fetchall()
        return {row["name"]: self._row_to_dict(row) for row in rows}

    def upsert(
        self,
        name: str,
        *,
        patterns: tuple[str, ...],
        description: str = "",
        defaults: dict[str, str] | None = None,
        type: str | None = None,
        enabled: bool = True,
    ) -> None:
        self._conn.execute(
            "INSERT INTO commands (name, patterns, description, defaults, type, enabled) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET patterns = excluded.patterns, "
            "description = excluded.description, defaults = excluded.defaults, "
            "type = excluded.type, enabled = excluded.enabled",
            (
                name,
                _dumps(patterns),
                description,
                _dumps(defaults or {}),
                type,
                int(enabled),
            ),
        )
        self._conn.commit()

    def delete(self, name: str) -> bool:
        cursor = self._conn.execute("DELETE FROM commands WHERE name = ?", (name,))
        self._conn.commit()
        return cursor.rowcount > 0

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "patterns": tuple(_loads(row["patterns"], [])),
            "description": row["description"],
            "defaults": _loads(row["defaults"], {}),
            "type": row["type"],
            "enabled": bool(row["enabled"]),
        }


class ReminderRepository:
    """Row-level CRUD for reminders.  Lifecycle rules live in ``core.reminders``."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def all(self) -> list[dict[str, Any]]:
        rows = self._conn.execute("SELECT * FROM reminders").fetchall()
        return [dict(row) for row in rows]

    def get(self, reminder_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM reminders WHERE id = ?", (reminder_id,)
        ).fetchone()
        return dict(row) if row else None

    def upsert(self, reminder: dict[str, Any]) -> None:
        self._conn.execute(
            "INSERT INTO reminders "
            "(id, message, interval_seconds, retry_seconds, created_at, due_at, "
            " awaiting_ack, fire_count) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET message = excluded.message, "
            "interval_seconds = excluded.interval_seconds, "
            "retry_seconds = excluded.retry_seconds, due_at = excluded.due_at, "
            "awaiting_ack = excluded.awaiting_ack, fire_count = excluded.fire_count",
            (
                reminder["id"],
                reminder["message"],
                reminder["interval_seconds"],
                reminder["retry_seconds"],
                reminder["created_at"],
                reminder["due_at"],
                int(reminder["awaiting_ack"]),
                reminder["fire_count"],
            ),
        )
        self._conn.commit()

    def delete(self, reminder_id: str) -> bool:
        cursor = self._conn.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
        self._conn.commit()
        return cursor.rowcount > 0


class HistoryRepository:
    """Append-only(-ish) command history."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def append(self, entry: dict[str, Any]) -> None:
        self._conn.execute(
            "INSERT INTO history (time, command, success, intent, duration, detail) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                entry["time"],
                entry["command"],
                int(entry["success"]),
                entry.get("intent", ""),
                entry.get("duration", 0.0),
                entry.get("detail", ""),
            ),
        )
        self._conn.commit()

    def recent(self, limit: int = 5) -> list[dict[str, Any]]:
        if limit <= 0:
            return []
        rows = self._conn.execute(
            "SELECT time, command, success, intent, duration, detail "
            "FROM history ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]

    def last(self) -> dict[str, Any] | None:
        entries = self.recent(1)
        return entries[0] if entries else None

    def search(self, query: str, *, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT time, command, success, intent, duration, detail FROM history "
            "WHERE command LIKE ? ORDER BY id DESC LIMIT ?",
            (f"%{query}%", limit),
        ).fetchall()
        return [dict(row) for row in rows]


class ConversationRepository:
    """One row per voice turn: what was heard, what was said back."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def append(self, entry: dict[str, Any]) -> None:
        self._conn.execute(
            "INSERT INTO conversations (time, transcript, response, intent) "
            "VALUES (?, ?, ?, ?)",
            (
                entry["time"],
                entry["transcript"],
                entry.get("response", ""),
                entry.get("intent", ""),
            ),
        )
        self._conn.commit()

    def recent(self, limit: int = 10) -> list[dict[str, Any]]:
        if limit <= 0:
            return []
        rows = self._conn.execute(
            "SELECT time, transcript, response, intent FROM conversations "
            "ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]

    def between(self, start: str, end: str, *, limit: int = 200) -> list[dict[str, Any]]:
        """Every turn with ``time`` in ``[start, end)`` - ISO 8601, so plain
        string comparison sorts correctly. Used for "what did I do today"."""
        rows = self._conn.execute(
            "SELECT time, transcript, response, intent FROM conversations "
            "WHERE time >= ? AND time < ? ORDER BY id DESC LIMIT ?",
            (start, end, limit),
        ).fetchall()
        return [dict(row) for row in rows]

    def search(self, query: str, *, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT time, transcript, response, intent FROM conversations "
            "WHERE transcript LIKE ? OR response LIKE ? ORDER BY id DESC LIMIT ?",
            (f"%{query}%", f"%{query}%", limit),
        ).fetchall()
        return [dict(row) for row in rows]

    def count(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) AS n FROM conversations").fetchone()
        return int(row["n"])


class NoteRepository:
    """Free-text "remember ..." notes."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def create(self, text: str, *, now: str) -> int:
        cursor = self._conn.execute(
            "INSERT INTO notes (text, created_at, updated_at) VALUES (?, ?, ?)",
            (text, now, now),
        )
        self._conn.commit()
        return int(cursor.lastrowid)

    def list(self, *, query: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if query:
            rows = self._conn.execute(
                "SELECT id, text, created_at, updated_at FROM notes "
                "WHERE text LIKE ? ORDER BY id DESC LIMIT ?",
                (f"%{query}%", limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT id, text, created_at, updated_at FROM notes "
                "ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get(self, note_id: int) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT id, text, created_at, updated_at FROM notes WHERE id = ?", (note_id,)
        ).fetchone()
        return dict(row) if row else None

    def update(self, note_id: int, text: str, *, now: str) -> bool:
        cursor = self._conn.execute(
            "UPDATE notes SET text = ?, updated_at = ? WHERE id = ?", (text, now, note_id)
        )
        self._conn.commit()
        return cursor.rowcount > 0

    def delete(self, note_id: int) -> bool:
        cursor = self._conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
        self._conn.commit()
        return cursor.rowcount > 0

    def count(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) AS n FROM notes").fetchone()
        return int(row["n"])


class PreferenceRepository:
    """Freeform key/value preferences - dashboard state and the like."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def get(self, key: str) -> str | None:
        row = self._conn.execute(
            "SELECT value FROM preferences WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else None

    def set(self, key: str, value: str, *, now: str) -> None:
        self._conn.execute(
            "INSERT INTO preferences (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
            "updated_at = excluded.updated_at",
            (key, value, now),
        )
        self._conn.commit()

    def delete(self, key: str) -> bool:
        cursor = self._conn.execute("DELETE FROM preferences WHERE key = ?", (key,))
        self._conn.commit()
        return cursor.rowcount > 0

    def all(self) -> dict[str, str]:
        rows = self._conn.execute("SELECT key, value FROM preferences").fetchall()
        return {row["key"]: row["value"] for row in rows}


class MemoryRepository:
    """Structured key/value facts ("my VPS IP is ..."), distinct from notes."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def set(self, key: str, value: str, *, category: str = "general", now: str) -> None:
        self._conn.execute(
            "INSERT INTO memories (key, value, category, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
            "category = excluded.category, updated_at = excluded.updated_at",
            (key, value, category, now, now),
        )
        self._conn.commit()

    def get(self, key: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT id, key, value, category, created_at, updated_at "
            "FROM memories WHERE key = ?",
            (key,),
        ).fetchone()
        return dict(row) if row else None

    def list(
        self, *, category: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        if category:
            rows = self._conn.execute(
                "SELECT id, key, value, category, created_at, updated_at FROM memories "
                "WHERE category = ? ORDER BY id DESC LIMIT ?",
                (category, limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT id, key, value, category, created_at, updated_at FROM memories "
                "ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def delete(self, key: str) -> bool:
        cursor = self._conn.execute("DELETE FROM memories WHERE key = ?", (key,))
        self._conn.commit()
        return cursor.rowcount > 0

    def count(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) AS n FROM memories").fetchone()
        return int(row["n"])


class RecentContextRepository:
    """Recently accessed projects/applications - append-only, read as "most
    recent per key" so opening the same project twice does not create noise."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def touch(self, kind: str, key: str, *, now: str) -> None:
        self._conn.execute(
            "INSERT INTO recent_context (kind, key, accessed_at) VALUES (?, ?, ?)",
            (kind, key, now),
        )
        self._conn.commit()

    def recent(self, kind: str, *, limit: int = 5) -> list[dict[str, Any]]:
        """Most recent access per distinct key, newest first."""
        rows = self._conn.execute(
            "SELECT kind, key, MAX(accessed_at) AS accessed_at FROM recent_context "
            "WHERE kind = ? GROUP BY key ORDER BY accessed_at DESC LIMIT ?",
            (kind, limit),
        ).fetchall()
        return [dict(row) for row in rows]

    def between(self, kind: str, start: str, end: str) -> list[dict[str, Any]]:
        """Distinct keys of *kind* accessed in ``[start, end)``, newest
        first - "what project did I open yesterday"."""
        rows = self._conn.execute(
            "SELECT kind, key, MAX(accessed_at) AS accessed_at FROM recent_context "
            "WHERE kind = ? AND accessed_at >= ? AND accessed_at < ? "
            "GROUP BY key ORDER BY accessed_at DESC",
            (kind, start, end),
        ).fetchall()
        return [dict(row) for row in rows]
