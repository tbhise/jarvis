"""Command history.

Every executed command is appended to ``logs/history.jsonl`` as one JSON
object per line - a format chosen because it is append-only (no rewriting on
every command), survives a crash mid-write, and can be streamed later as
training or memory data for the AI milestone.

Today it powers two commands that need no model at all:

* *"Jarvis repeat last command"*
* *"Jarvis what did I just run?"*

Readers and writers are separate protocols: the planner only ever needs to
*read* history, so that is all it is given.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from core.logger import get_logger

__all__ = [
    "CommandHistory",
    "HistoryEntry",
    "HistoryReader",
    "InMemoryCommandHistory",
    "JsonlCommandHistory",
    "NullCommandHistory",
    "SqliteCommandHistory",
]

_LOGGER = get_logger(__name__)

HISTORY_FILENAME = "history.jsonl"

#: Commands that must never be recorded, or "repeat last command" would repeat
#: itself forever.
NON_REPEATABLE_INTENTS = frozenset({"repeat_last", "last_command"})


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    """One executed command."""

    time: str
    command: str
    success: bool
    intent: str = ""
    duration: float = 0.0
    detail: str = ""

    @classmethod
    def create(
        cls,
        command: str,
        *,
        success: bool,
        intent: str = "",
        duration: float = 0.0,
        detail: str = "",
        now: datetime | None = None,
    ) -> HistoryEntry:
        moment = now or datetime.now(UTC)
        return cls(
            time=moment.isoformat(timespec="seconds"),
            command=command,
            success=success,
            intent=intent,
            duration=round(duration, 3),
            detail=detail,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "time": self.time,
            "command": self.command,
            "success": self.success,
            "intent": self.intent,
            "duration": self.duration,
            "detail": self.detail,
        }

    @classmethod
    def from_dict(cls, payload: Any) -> HistoryEntry | None:
        """Parse one record, returning ``None`` for anything malformed.

        History is diagnostic data: a corrupt line must never stop a command
        from running, so bad records are skipped rather than raised.
        """
        if not isinstance(payload, dict):
            return None
        command = payload.get("command")
        if not isinstance(command, str) or not command.strip():
            return None
        return cls(
            time=str(payload.get("time", "")),
            command=command,
            success=bool(payload.get("success", False)),
            intent=str(payload.get("intent", "")),
            duration=float(payload.get("duration", 0.0) or 0.0),
            detail=str(payload.get("detail", "")),
        )

    @property
    def spoken_time(self) -> str:
        """The timestamp phrased for speech, e.g. ``at 14:32``."""
        try:
            moment = datetime.fromisoformat(self.time)
        except ValueError:
            return ""
        return f"at {moment.strftime('%H:%M')}"


@runtime_checkable
class HistoryReader(Protocol):
    """Read-only view, which is all the planner ever needs."""

    def recent(self, limit: int = 5) -> tuple[HistoryEntry, ...]:
        """Return up to *limit* entries, most recent first."""

    def last(self) -> HistoryEntry | None:
        """Return the most recent entry, or ``None`` when there is none."""


@runtime_checkable
class CommandHistory(HistoryReader, Protocol):
    """A history that can also be written to."""

    def record(self, entry: HistoryEntry) -> None:
        """Append *entry*.  Must never raise."""


class NullCommandHistory:
    """Records nothing.  The default, so the library has no side effects."""

    def record(self, entry: HistoryEntry) -> None:
        return None

    def recent(self, limit: int = 5) -> tuple[HistoryEntry, ...]:
        return ()

    def last(self) -> HistoryEntry | None:
        return None


@dataclass(slots=True)
class InMemoryCommandHistory:
    """Keeps entries in a list.  Used by tests and by ``--dry-run``."""

    entries: list[HistoryEntry] = field(default_factory=list)

    def record(self, entry: HistoryEntry) -> None:
        self.entries.append(entry)

    def recent(self, limit: int = 5) -> tuple[HistoryEntry, ...]:
        if limit <= 0:
            return ()
        return tuple(reversed(self.entries[-limit:]))

    def last(self) -> HistoryEntry | None:
        return self.entries[-1] if self.entries else None


class JsonlCommandHistory:
    """Append-only history backed by ``logs/history.jsonl``.

    Reads are done by tailing the file rather than holding it in memory, so the
    assistant's footprint does not grow with a long history.
    """

    def __init__(self, path: Path, *, max_read_lines: int = 500) -> None:
        self._path = path
        self._max_read_lines = max_read_lines

    @property
    def path(self) -> Path:
        return self._path

    def record(self, entry: HistoryEntry) -> None:
        """Append one line.  Failures are logged, never raised."""
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry.to_dict(), ensure_ascii=False) + "\n")
        except OSError:
            _LOGGER.warning(
                "Could not write command history to %s", self._path, exc_info=True
            )

    def recent(self, limit: int = 5) -> tuple[HistoryEntry, ...]:
        if limit <= 0:
            return ()
        entries = [entry for entry in self._read_entries() if entry is not None]
        return tuple(reversed(entries[-limit:]))

    def last(self) -> HistoryEntry | None:
        entries = self.recent(1)
        return entries[0] if entries else None

    def _read_entries(self) -> list[HistoryEntry]:
        if not self._path.is_file():
            return []
        try:
            with self._path.open("r", encoding="utf-8") as handle:
                lines = handle.readlines()[-self._max_read_lines :]
        except OSError:
            _LOGGER.warning("Could not read command history", exc_info=True)
            return []

        entries: list[HistoryEntry] = []
        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            try:
                payload = json.loads(stripped)
            except json.JSONDecodeError:
                _LOGGER.debug("Skipping malformed history line: %r", stripped[:80])
                continue
            entry = HistoryEntry.from_dict(payload)
            if entry is not None:
                entries.append(entry)
        return entries


class SqliteCommandHistory:
    """History backed by the ``history`` table (see :mod:`db.repositories`).

    The primary implementation since Phase 2A: shares the assistant's SQLite
    connection instead of a second file, so a dashboard reading the same
    database sees history the instant it is recorded.
    """

    def __init__(self, conn: sqlite3.Connection) -> None:
        from db.repositories import HistoryRepository

        self._repo = HistoryRepository(conn)

    def record(self, entry: HistoryEntry) -> None:
        try:
            self._repo.append(entry.to_dict())
        except sqlite3.Error:
            _LOGGER.warning("Could not write command history to SQLite", exc_info=True)

    def recent(self, limit: int = 5) -> tuple[HistoryEntry, ...]:
        entries = (HistoryEntry.from_dict(row) for row in self._repo.recent(limit))
        return tuple(entry for entry in entries if entry is not None)

    def last(self) -> HistoryEntry | None:
        row = self._repo.last()
        return HistoryEntry.from_dict(row) if row else None


def create_history(log_directory: Path, *, enabled: bool = True) -> CommandHistory:
    """Build the JSONL history store that lives beside the log files.

    Kept for ``--dry-run`` and tests; the composition root uses
    :class:`SqliteCommandHistory` against the shared database by default.
    """
    if not enabled:
        return NullCommandHistory()
    return JsonlCommandHistory(log_directory / HISTORY_FILENAME)
