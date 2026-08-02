"""The memory layer (Phase 5): conversations, notes, facts, preferences and
recency - everything read and written through :class:`MemoryService`, never
raw SQL from a handler or the planner.

Local only, by design: everything lives in the same SQLite database as the
rest of the assistant's state, nothing here ever makes a network call, and
:class:`ContextService` exists specifically to keep what reaches the Ollama
prompt small and bounded rather than a database dump - see
``build_context_summary``.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol, runtime_checkable

from core.history import HistoryReader
from core.logger import get_logger
from core.reminders import ReminderReader
from utils.helpers import normalize_text

__all__ = [
    "ContextService",
    "MemoryRecorder",
    "MemoryService",
    "NullMemoryRecorder",
]

_LOGGER = get_logger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


def _isoformat(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


@runtime_checkable
class MemoryRecorder(Protocol):
    """The narrow slice of memory the assistant loop writes to on every turn.

    Split out from :class:`MemoryService` the same way ``HistoryReader`` is
    split from ``CommandHistory`` - the loop only ever needs to *record*, so
    that is all it is given.
    """

    def record_conversation(
        self,
        transcript: str,
        response: str,
        *,
        intent: str = "",
        now: datetime | None = None,
    ) -> None:
        """Log one voice turn.  Must never raise."""

    def record_context(self, kind: str, key: str, *, now: datetime | None = None) -> None:
        """Note that *key* (a project or application) was just accessed."""


class NullMemoryRecorder:
    """Records nothing.  The default, so the assistant works with no memory
    layer configured at all (matches ``NullCommandHistory``)."""

    def record_conversation(
        self,
        transcript: str,
        response: str,
        *,
        intent: str = "",
        now: datetime | None = None,
    ) -> None:
        return None

    def record_context(self, kind: str, key: str, *, now: datetime | None = None) -> None:
        return None


@dataclass(frozen=True, slots=True)
class Note:
    id: int
    text: str
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class Fact:
    key: str
    value: str
    category: str
    created_at: str
    updated_at: str


class MemoryService:
    """The one thing everything else touches for memory.

    Wraps the shared SQLite connection the same way ``ConfigService`` does;
    ``enabled=False`` (set for ``--dry-run``) makes the write half a no-op
    without needing a second, parallel implementation - reads still work, so
    ``--dry-run`` can still list notes and preferences.
    """

    def __init__(self, conn: sqlite3.Connection, *, enabled: bool = True) -> None:
        self._conn = conn
        self._enabled = enabled

    # -- conversations ----------------------------------------------------

    def record_conversation(
        self,
        transcript: str,
        response: str,
        *,
        intent: str = "",
        now: datetime | None = None,
    ) -> None:
        if not self._enabled or not transcript.strip():
            return
        from db.repositories import ConversationRepository

        try:
            ConversationRepository(self._conn).append(
                {
                    "time": _isoformat(now or _now()),
                    "transcript": transcript,
                    "response": response,
                    "intent": intent,
                }
            )
        except sqlite3.Error:
            _LOGGER.warning("Could not record conversation", exc_info=True)

    def recent_conversations(self, limit: int = 10) -> list[dict[str, Any]]:
        from db.repositories import ConversationRepository

        return ConversationRepository(self._conn).recent(limit)

    def conversations_on(self, day: datetime) -> list[dict[str, Any]]:
        """Every conversation on *day*'s calendar date, UTC - "what did I do today"."""
        from db.repositories import ConversationRepository

        start = day.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
        return ConversationRepository(self._conn).between(
            _isoformat(start), _isoformat(end)
        )

    def search_conversations(self, query: str, *, limit: int = 50) -> list[dict[str, Any]]:
        from db.repositories import ConversationRepository

        return ConversationRepository(self._conn).search(query, limit=limit)

    # -- notes --------------------------------------------------------------

    def remember(self, text: str, *, now: datetime | None = None) -> Note:
        from db.repositories import NoteRepository

        stamp = _isoformat(now or _now())
        note_id = NoteRepository(self._conn).create(text, now=stamp)
        return Note(id=note_id, text=text, created_at=stamp, updated_at=stamp)

    def forget(self, query: str) -> Note | None:
        """Delete the note matching *query* (substring, most recent first).

        Mirrors ``core.reminders._find_by_message``: with nothing specific
        said and exactly one note, that one is assumed.
        """
        from db.repositories import NoteRepository

        repo = NoteRepository(self._conn)
        notes = [Note(**row) for row in repo.list()]
        match = _find_note(notes, query)
        if match is None:
            return None
        repo.delete(match.id)
        return match

    def list_notes(self, *, query: str | None = None, limit: int = 100) -> list[Note]:
        from db.repositories import NoteRepository

        return [
            Note(**row) for row in NoteRepository(self._conn).list(query=query, limit=limit)
        ]

    def update_note(self, note_id: int, text: str, *, now: datetime | None = None) -> bool:
        from db.repositories import NoteRepository

        return NoteRepository(self._conn).update(
            note_id, text, now=_isoformat(now or _now())
        )

    def delete_note(self, note_id: int) -> bool:
        from db.repositories import NoteRepository

        return NoteRepository(self._conn).delete(note_id)

    # -- facts (structured memories) ----------------------------------------

    def remember_fact(
        self,
        key: str,
        value: str,
        *,
        category: str = "general",
        now: datetime | None = None,
    ) -> Fact:
        from db.repositories import MemoryRepository

        stamp = _isoformat(now or _now())
        MemoryRepository(self._conn).set(key, value, category=category, now=stamp)
        return Fact(
            key=key, value=value, category=category, created_at=stamp, updated_at=stamp
        )

    def recall_fact(self, key: str) -> Fact | None:
        from db.repositories import MemoryRepository

        row = MemoryRepository(self._conn).get(key)
        return _fact_from_row(row) if row else None

    def list_facts(self, *, category: str | None = None, limit: int = 100) -> list[Fact]:
        from db.repositories import MemoryRepository

        rows = MemoryRepository(self._conn).list(category=category, limit=limit)
        return [_fact_from_row(row) for row in rows]

    def forget_fact(self, key: str) -> bool:
        from db.repositories import MemoryRepository

        return MemoryRepository(self._conn).delete(key)

    # -- preferences ----------------------------------------------------------

    def get_preference(self, key: str, default: str | None = None) -> str | None:
        from db.repositories import PreferenceRepository

        value = PreferenceRepository(self._conn).get(key)
        return value if value is not None else default

    def set_preference(self, key: str, value: str, *, now: datetime | None = None) -> None:
        from db.repositories import PreferenceRepository

        PreferenceRepository(self._conn).set(key, value, now=_isoformat(now or _now()))

    def delete_preference(self, key: str) -> bool:
        from db.repositories import PreferenceRepository

        return PreferenceRepository(self._conn).delete(key)

    def list_preferences(self) -> dict[str, str]:
        from db.repositories import PreferenceRepository

        return PreferenceRepository(self._conn).all()

    # -- recency --------------------------------------------------------------

    def record_context(self, kind: str, key: str, *, now: datetime | None = None) -> None:
        if not self._enabled or not key.strip():
            return
        from db.repositories import RecentContextRepository

        try:
            RecentContextRepository(self._conn).touch(
                kind, key, now=_isoformat(now or _now())
            )
        except sqlite3.Error:
            _LOGGER.warning("Could not record recent %s", kind, exc_info=True)

    def recent_by_kind(self, kind: str, *, limit: int = 5) -> list[dict[str, Any]]:
        from db.repositories import RecentContextRepository

        return RecentContextRepository(self._conn).recent(kind, limit=limit)

    def context_on(self, kind: str, day: datetime) -> list[str]:
        """Distinct *kind* (project/application) keys accessed on *day*'s
        calendar date, UTC - "what project did I open yesterday"."""
        from db.repositories import RecentContextRepository

        start = day.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
        rows = RecentContextRepository(self._conn).between(
            kind, _isoformat(start), _isoformat(end)
        )
        return [row["key"] for row in rows]

    # -- diagnostics ------------------------------------------------------------

    def diagnostics_summary(self) -> dict[str, Any]:
        """Counts, storage size and index presence - see ``actions.diagnostics``.

        Size comes from SQLite's own page accounting (``PRAGMA page_count`` /
        ``page_size``) rather than a filesystem path - it works the same way
        for a real file or an in-memory test database.
        """
        from db.repositories import ConversationRepository, MemoryRepository, NoteRepository

        indexes = {
            row["name"]
            for row in self._conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            ).fetchall()
        }
        required_indexes = {
            "idx_conversations_time",
            "idx_notes_text",
            "idx_memories_key",
            "idx_memories_category",
            "idx_recent_context_kind_time",
        }
        page_count = self._conn.execute("PRAGMA page_count").fetchone()[0]
        page_size = self._conn.execute("PRAGMA page_size").fetchone()[0]
        return {
            "conversation_count": ConversationRepository(self._conn).count(),
            "note_count": NoteRepository(self._conn).count(),
            "memory_count": MemoryRepository(self._conn).count(),
            "storage_bytes": int(page_count) * int(page_size),
            "indexes_ok": required_indexes.issubset(indexes),
        }


def _fact_from_row(row: dict[str, Any]) -> Fact:
    return Fact(
        key=row["key"],
        value=row["value"],
        category=row["category"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _find_note(notes: list[Note], query: str) -> Note | None:
    normalized_query = normalize_text(query)
    if not normalized_query:
        return notes[0] if len(notes) == 1 else None
    for note in notes:  # already newest-first
        if normalized_query in normalize_text(note.text):
            return note
    return None


class ContextService:
    """Bounded, read-only context for the Ollama planner.

    Deliberately small: a handful of recent items per category, not a
    database dump - see ``build_context_summary``. Reuses the existing
    ``HistoryReader``/``ReminderReader`` protocols rather than re-deriving
    "recent commands"/"recent reminders" from scratch.
    """

    #: Hard cap on the rendered summary - keeps the Ollama prompt small
    #: regardless of how much text individual notes/conversations contain.
    MAX_SUMMARY_CHARS = 1200

    def __init__(
        self,
        memory: MemoryService,
        *,
        history: HistoryReader | None = None,
        reminders: ReminderReader | None = None,
    ) -> None:
        self._memory = memory
        self._history = history
        self._reminders = reminders

    def recent_commands(self, limit: int = 5) -> list[str]:
        if self._history is None:
            return []
        return [entry.command for entry in self._history.recent(limit)]

    def recent_projects(self, limit: int = 5) -> list[str]:
        return [row["key"] for row in self._memory.recent_by_kind("project", limit=limit)]

    def recent_applications(self, limit: int = 5) -> list[str]:
        return [
            row["key"] for row in self._memory.recent_by_kind("application", limit=limit)
        ]

    def recent_reminders(self, limit: int = 5) -> list[str]:
        if self._reminders is None:
            return []
        return [r.spoken_description() for r in self._reminders.all()[:limit]]

    def recent_conversations(self, limit: int = 5) -> list[tuple[str, str]]:
        return [
            (row["transcript"], row["response"])
            for row in self._memory.recent_conversations(limit)
        ]

    def build_context_summary(self) -> str:
        """A short text block suitable for embedding in an LLM prompt.

        Every category is capped independently, and the whole thing is
        capped again at :data:`MAX_SUMMARY_CHARS` - a very long note or
        transcript can never blow the prompt budget out on its own.
        """
        parts: list[str] = []

        commands = self.recent_commands(3)
        if commands:
            parts.append("Recent commands: " + "; ".join(commands))

        projects = self.recent_projects(3)
        if projects:
            parts.append("Recently opened projects: " + ", ".join(projects))

        applications = self.recent_applications(3)
        if applications:
            parts.append("Recently opened applications: " + ", ".join(applications))

        reminders = self.recent_reminders(3)
        if reminders:
            parts.append("Active reminders: " + "; ".join(reminders))

        conversations = self.recent_conversations(3)
        if conversations:
            said = "; ".join(f'"{t}" -> "{r}"' for t, r in conversations if t)
            if said:
                parts.append("Recent conversation: " + said)

        summary = "\n".join(parts)
        if len(summary) <= self.MAX_SUMMARY_CHARS:
            return summary
        return summary[: self.MAX_SUMMARY_CHARS - 1] + "…"
