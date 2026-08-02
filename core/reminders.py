"""Recurring reminders.

A reminder is created by voice ("remind me to drink water every hour"),
persisted, and fires on its own schedule from inside the assistant loop -
*not* through the Parser/Planner, since nobody spoke when it goes off.  Once
it fires it nags at a fixed interval until acknowledged ("yes"), then
reschedules itself from the acknowledgement time::

    create (voice, via Planner/Executor)
        |
        v
    due_at reached  ---(Assistant polls each loop tick)---> spoken, awaiting_ack=True
        |                                                          |
        | acknowledged ("yes", via Planner/Executor)                | unacknowledged
        v                                                          v
    due_at = now + interval                              spoken again after retry_seconds

Interval parsing ("every hour", "every 30 minutes", "every half an hour") is a
small deterministic table lookup - no AI, no guessing beyond simple synonyms
already established elsewhere in the parser (``best_match``-style tolerance is
deliberately *not* used here: an interval is either recognised or it is not).
"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import uuid
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from core.logger import get_logger
from utils.helpers import normalize_text

__all__ = [
    "InMemoryReminderStore",
    "JsonReminderStore",
    "NullReminderStore",
    "Reminder",
    "ReminderReader",
    "ReminderStore",
    "SqliteReminderStore",
    "create_reminder_store",
    "format_interval",
    "parse_interval",
]

_LOGGER = get_logger(__name__)

REMINDERS_FILENAME = "reminders.json"

#: Singular unit name -> seconds.  Plurals are handled by stripping a
#: trailing "s" before the lookup, so both "hour" and "hours" resolve here.
_UNIT_SECONDS: dict[str, float] = {
    "second": 1.0,
    "sec": 1.0,
    "minute": 60.0,
    "min": 60.0,
    "hour": 3_600.0,
    "hr": 3_600.0,
    "day": 86_400.0,
    "week": 604_800.0,
}

#: Word numbers small enough to plausibly be spoken ("every three hours").
_WORD_NUMBERS: dict[str, float] = {
    "a": 1.0,
    "an": 1.0,
    "one": 1.0,
    "two": 2.0,
    "three": 3.0,
    "four": 4.0,
    "five": 5.0,
    "six": 6.0,
    "seven": 7.0,
    "eight": 8.0,
    "nine": 9.0,
    "ten": 10.0,
    "twelve": 12.0,
}

#: Ordered largest-first so ``format_interval`` picks the coarsest unit that
#: divides evenly, e.g. 3600s reads as "1 hour" rather than "60 minutes".
_UNITS_LARGEST_FIRST: tuple[tuple[str, float], ...] = (
    ("week", 604_800.0),
    ("day", 86_400.0),
    ("hour", 3_600.0),
    ("minute", 60.0),
    ("second", 1.0),
)


def parse_interval(text: str) -> float | None:
    """Parse a spoken interval into seconds, or ``None`` if unrecognised.

    Deterministic and table driven.  Recognises a bare unit ("hour"), a
    counted unit ("2 hours", "ten minutes"), and "half an hour" / "half a
    day".  Nothing here guesses beyond that - an interval either matches one
    of these shapes or the command is rejected with a friendly error, exactly
    like every other planner validation.

    >>> parse_interval("hour")
    3600.0
    >>> parse_interval("30 minutes")
    1800.0
    >>> parse_interval("half an hour")
    1800.0
    >>> parse_interval("two hours")
    7200.0
    >>> parse_interval("a potato") is None
    True
    """
    words = normalize_text(text).split()
    if not words:
        return None

    multiplier = 1.0
    if words[0] == "half" and len(words) >= 2:
        multiplier = 0.5
        words = words[1:]
        if words[0] in ("a", "an"):
            words = words[1:]

    if not words:
        return None

    amount = 1.0
    if words[0] in _WORD_NUMBERS:
        amount = _WORD_NUMBERS[words[0]]
        words = words[1:]
    elif words[0].replace(".", "", 1).isdigit():
        amount = float(words[0])
        words = words[1:]

    if len(words) != 1:
        return None

    unit = words[0][:-1] if words[0].endswith("s") and len(words[0]) > 1 else words[0]
    seconds_per_unit = _UNIT_SECONDS.get(unit)
    if seconds_per_unit is None:
        return None

    seconds = amount * seconds_per_unit * multiplier
    return seconds if seconds > 0 else None


def format_interval(seconds: float) -> str:
    """The inverse of :func:`parse_interval`, for reading a reminder back.

    Picks the coarsest unit that divides the duration evenly, falling back to
    a decimal count of the coarsest unit that fits: 5400s -> "1.5 hours".
    """
    seconds = max(seconds, 0.0)
    smallest_unit_seconds = _UNITS_LARGEST_FIRST[-1][1]
    for name, unit_seconds in _UNITS_LARGEST_FIRST:
        if seconds < unit_seconds and unit_seconds != smallest_unit_seconds:
            continue  # too small for this unit; try the next smaller one
        count = seconds / unit_seconds
        rounded = round(count, 2)
        if rounded == int(rounded):
            rounded = int(rounded)
        noun = name if rounded == 1 else f"{name}s"
        return f"{rounded} {noun}"
    return "0 seconds"  # pragma: no cover - unreachable; the last unit always matches


def _now() -> datetime:
    return datetime.now(UTC)


def _isoformat(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _parse_iso(text: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class Reminder:
    """One recurring reminder.

    Attributes:
        id: Short opaque identifier.
        message: What to say, e.g. "drink water" -> "Time to drink water."
        interval_seconds: How often it recurs once acknowledged.
        retry_seconds: How soon it nags again if not acknowledged.
        due_at: When it should next fire (ISO 8601, UTC).
        awaiting_ack: Whether it has fired and is waiting for "yes".
        fire_count: How many times it has nagged for the current occurrence -
            purely informational, never used to stop nagging.
    """

    id: str
    message: str
    interval_seconds: float
    retry_seconds: float
    created_at: str
    due_at: str
    awaiting_ack: bool = False
    fire_count: int = 0

    @classmethod
    def create(
        cls,
        message: str,
        *,
        interval_seconds: float,
        retry_seconds: float,
        now: datetime | None = None,
    ) -> Reminder:
        moment = now or _now()
        return cls(
            id=uuid.uuid4().hex[:8],
            message=message,
            interval_seconds=interval_seconds,
            retry_seconds=retry_seconds,
            created_at=_isoformat(moment),
            due_at=_isoformat(moment + timedelta(seconds=interval_seconds)),
        )

    @property
    def due_at_time(self) -> datetime | None:
        return _parse_iso(self.due_at)

    def is_due(self, now: datetime) -> bool:
        due = self.due_at_time
        return due is not None and now >= due

    def fired(self, *, now: datetime) -> Reminder:
        """Return the reminder as it looks right after speaking it."""
        return replace(
            self,
            awaiting_ack=True,
            due_at=_isoformat(now + timedelta(seconds=self.retry_seconds)),
            fire_count=self.fire_count + 1,
        )

    def acknowledged(self, *, now: datetime) -> Reminder:
        """Return the reminder rescheduled for its normal interval from *now*."""
        return replace(
            self,
            awaiting_ack=False,
            due_at=_isoformat(now + timedelta(seconds=self.interval_seconds)),
            fire_count=0,
        )

    def spoken_prompt(self) -> str:
        return f"Time to {self.message}."

    def spoken_description(self, *, now: datetime | None = None) -> str:
        """ "drink water every hour, next in 45 minutes"."""
        interval = format_interval(self.interval_seconds)
        description = f"{self.message} every {interval}"
        due = self.due_at_time
        if due is None:
            return description
        remaining = (due - (now or _now())).total_seconds()
        if self.awaiting_ack:
            return f"{description}, waiting for you to say yes"
        if remaining <= 0:
            return f"{description}, due now"
        return f"{description}, next in {format_interval(remaining)}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "message": self.message,
            "interval_seconds": self.interval_seconds,
            "retry_seconds": self.retry_seconds,
            "created_at": self.created_at,
            "due_at": self.due_at,
            "awaiting_ack": self.awaiting_ack,
            "fire_count": self.fire_count,
        }

    @classmethod
    def from_dict(cls, payload: Any) -> Reminder | None:
        """Parse one stored reminder, returning ``None`` for anything malformed.

        A corrupt entry must never stop the assistant from starting, so bad
        records are skipped rather than raised - the same rule ``HistoryEntry``
        follows.
        """
        if not isinstance(payload, dict):
            return None
        message = payload.get("message")
        reminder_id = payload.get("id")
        if not isinstance(message, str) or not message.strip():
            return None
        if not isinstance(reminder_id, str) or not reminder_id:
            return None
        try:
            return cls(
                id=reminder_id,
                message=message,
                interval_seconds=float(payload.get("interval_seconds", 0.0)),
                retry_seconds=float(payload.get("retry_seconds", 900.0)),
                created_at=str(payload.get("created_at", "")),
                due_at=str(payload.get("due_at", "")),
                awaiting_ack=bool(payload.get("awaiting_ack", False)),
                fire_count=int(payload.get("fire_count", 0)),
            )
        except (TypeError, ValueError):
            return None


@runtime_checkable
class ReminderReader(Protocol):
    """Read-only view - what the assistant's polling loop needs."""

    def all(self) -> tuple[Reminder, ...]:
        """Every active reminder, in creation order."""

    def due(self, *, now: datetime | None = None) -> tuple[Reminder, ...]:
        """Reminders whose ``due_at`` has arrived and should fire now."""

    def pending_acknowledgement(self) -> tuple[Reminder, ...]:
        """Reminders currently waiting for "yes"."""

    def find_by_message(self, spoken: str) -> Reminder | None:
        """Find a reminder by (fuzzy, substring) match on its message."""


@runtime_checkable
class ReminderStore(ReminderReader, Protocol):
    """A reader that can also be written to."""

    def create(
        self,
        message: str,
        *,
        interval_seconds: float,
        retry_seconds: float,
        now: datetime | None = None,
    ) -> Reminder:
        """Create and persist a new reminder."""

    def cancel(self, reminder_id: str) -> bool:
        """Remove a reminder.  Returns whether one was actually removed."""

    def mark_fired(
        self, reminder_id: str, *, now: datetime | None = None
    ) -> Reminder | None:
        """Record that a reminder just spoke; returns it as rescheduled to nag."""

    def acknowledge(
        self, reminder_id: str, *, now: datetime | None = None
    ) -> Reminder | None:
        """Record "yes"; returns the reminder rescheduled for its next interval."""


class NullReminderStore:
    """No reminders, ever.  The default, so the feature has no side effects."""

    def all(self) -> tuple[Reminder, ...]:
        return ()

    def due(self, *, now: datetime | None = None) -> tuple[Reminder, ...]:
        return ()

    def pending_acknowledgement(self) -> tuple[Reminder, ...]:
        return ()

    def find_by_message(self, spoken: str) -> Reminder | None:
        return None

    def create(
        self,
        message: str,
        *,
        interval_seconds: float,
        retry_seconds: float,
        now: datetime | None = None,
    ) -> Reminder:
        # Still returns a real (unpersisted) Reminder, so callers - and the
        # spoken confirmation - behave the same whether or not persistence is
        # enabled (``--dry-run`` uses this store).
        return Reminder.create(
            message,
            interval_seconds=interval_seconds,
            retry_seconds=retry_seconds,
            now=now,
        )

    def cancel(self, reminder_id: str) -> bool:
        return False

    def mark_fired(
        self, reminder_id: str, *, now: datetime | None = None
    ) -> Reminder | None:
        return None

    def acknowledge(
        self, reminder_id: str, *, now: datetime | None = None
    ) -> Reminder | None:
        return None


def _find_by_message(reminders: tuple[Reminder, ...], spoken: str) -> Reminder | None:
    """Substring match on message text - deliberately simpler than
    ``best_match``, which is built for matching against a fixed alias table,
    not free text someone just spoke about their own reminder.

    "cancel my water reminder" (spoken="water") matches a reminder for
    "drink water" because one contains the other.  With nothing said and
    exactly one active reminder, that one is assumed.
    """
    spoken_normalized = normalize_text(spoken)
    if not spoken_normalized:
        return reminders[0] if len(reminders) == 1 else None
    for reminder in reminders:
        normalized_message = normalize_text(reminder.message)
        if (
            spoken_normalized in normalized_message
            or normalized_message in spoken_normalized
        ):
            return reminder
    return None


@dataclass(slots=True)
class InMemoryReminderStore:
    """Keeps reminders in a dict.  Used by tests and by ``--dry-run``."""

    _reminders: dict[str, Reminder] = field(default_factory=dict)

    def all(self) -> tuple[Reminder, ...]:
        return tuple(self._reminders.values())

    def due(self, *, now: datetime | None = None) -> tuple[Reminder, ...]:
        moment = now or _now()
        return tuple(r for r in self._reminders.values() if r.is_due(moment))

    def pending_acknowledgement(self) -> tuple[Reminder, ...]:
        return tuple(r for r in self._reminders.values() if r.awaiting_ack)

    def find_by_message(self, spoken: str) -> Reminder | None:
        return _find_by_message(self.all(), spoken)

    def create(
        self,
        message: str,
        *,
        interval_seconds: float,
        retry_seconds: float,
        now: datetime | None = None,
    ) -> Reminder:
        reminder = Reminder.create(
            message,
            interval_seconds=interval_seconds,
            retry_seconds=retry_seconds,
            now=now,
        )
        self._reminders[reminder.id] = reminder
        return reminder

    def cancel(self, reminder_id: str) -> bool:
        return self._reminders.pop(reminder_id, None) is not None

    def mark_fired(
        self, reminder_id: str, *, now: datetime | None = None
    ) -> Reminder | None:
        current = self._reminders.get(reminder_id)
        if current is None:
            return None
        updated = current.fired(now=now or _now())
        self._reminders[reminder_id] = updated
        return updated

    def acknowledge(
        self, reminder_id: str, *, now: datetime | None = None
    ) -> Reminder | None:
        current = self._reminders.get(reminder_id)
        if current is None:
            return None
        updated = current.acknowledged(now=now or _now())
        self._reminders[reminder_id] = updated
        return updated


class JsonReminderStore:
    """Reminders persisted as one JSON file, rewritten on every change.

    A single small file (rather than an append-only log like command history)
    because reminders are *mutable* state - each fire and each acknowledgement
    changes an existing record rather than adding a new one.  The whole file
    is replaced atomically (write to a temp file, then ``os.replace``) so a
    crash mid-write can never leave a half-written, corrupt file behind.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._reminders: dict[str, Reminder] = self._load()

    @property
    def path(self) -> Path:
        return self._path

    def _load(self) -> dict[str, Reminder]:
        if not self._path.is_file():
            return {}
        try:
            payload = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            _LOGGER.warning("Could not read %s; starting empty", self._path, exc_info=True)
            return {}

        entries = payload.get("reminders", []) if isinstance(payload, dict) else []
        reminders: dict[str, Reminder] = {}
        for raw in entries:
            reminder = Reminder.from_dict(raw)
            if reminder is not None:
                reminders[reminder.id] = reminder
        return reminders

    def _save(self) -> None:
        """Write the whole store, failing loudly only into the log."""
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"reminders": [r.to_dict() for r in self._reminders.values()]}
            fd, temp_name = tempfile.mkstemp(
                dir=self._path.parent, prefix=".reminders-", suffix=".tmp"
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(payload, handle, indent=2)
                os.replace(temp_name, self._path)
            except BaseException:
                Path(temp_name).unlink(missing_ok=True)
                raise
        except OSError:
            _LOGGER.warning("Could not save reminders to %s", self._path, exc_info=True)

    def all(self) -> tuple[Reminder, ...]:
        return tuple(self._reminders.values())

    def due(self, *, now: datetime | None = None) -> tuple[Reminder, ...]:
        moment = now or _now()
        return tuple(r for r in self._reminders.values() if r.is_due(moment))

    def pending_acknowledgement(self) -> tuple[Reminder, ...]:
        return tuple(r for r in self._reminders.values() if r.awaiting_ack)

    def find_by_message(self, spoken: str) -> Reminder | None:
        return _find_by_message(self.all(), spoken)

    def create(
        self,
        message: str,
        *,
        interval_seconds: float,
        retry_seconds: float,
        now: datetime | None = None,
    ) -> Reminder:
        reminder = Reminder.create(
            message,
            interval_seconds=interval_seconds,
            retry_seconds=retry_seconds,
            now=now,
        )
        self._reminders[reminder.id] = reminder
        self._save()
        return reminder

    def cancel(self, reminder_id: str) -> bool:
        removed = self._reminders.pop(reminder_id, None) is not None
        if removed:
            self._save()
        return removed

    def mark_fired(
        self, reminder_id: str, *, now: datetime | None = None
    ) -> Reminder | None:
        current = self._reminders.get(reminder_id)
        if current is None:
            return None
        updated = current.fired(now=now or _now())
        self._reminders[reminder_id] = updated
        self._save()
        return updated

    def acknowledge(
        self, reminder_id: str, *, now: datetime | None = None
    ) -> Reminder | None:
        current = self._reminders.get(reminder_id)
        if current is None:
            return None
        updated = current.acknowledged(now=now or _now())
        self._reminders[reminder_id] = updated
        self._save()
        return updated


class SqliteReminderStore:
    """Reminders in the ``reminders`` table (see :mod:`db.repositories`).

    The primary implementation since Phase 2A - same lifecycle rules as
    :class:`JsonReminderStore`, just backed by the shared SQLite connection
    instead of a second file, so the dashboard reads the same rows the
    assistant writes.
    """

    def __init__(self, conn: sqlite3.Connection) -> None:
        from db.repositories import ReminderRepository

        self._repo = ReminderRepository(conn)

    def all(self) -> tuple[Reminder, ...]:
        reminders = (Reminder.from_dict(row) for row in self._repo.all())
        return tuple(r for r in reminders if r is not None)

    def due(self, *, now: datetime | None = None) -> tuple[Reminder, ...]:
        moment = now or _now()
        return tuple(r for r in self.all() if r.is_due(moment))

    def pending_acknowledgement(self) -> tuple[Reminder, ...]:
        return tuple(r for r in self.all() if r.awaiting_ack)

    def find_by_message(self, spoken: str) -> Reminder | None:
        return _find_by_message(self.all(), spoken)

    def create(
        self,
        message: str,
        *,
        interval_seconds: float,
        retry_seconds: float,
        now: datetime | None = None,
    ) -> Reminder:
        reminder = Reminder.create(
            message, interval_seconds=interval_seconds, retry_seconds=retry_seconds, now=now
        )
        self._repo.upsert(reminder.to_dict())
        return reminder

    def cancel(self, reminder_id: str) -> bool:
        return self._repo.delete(reminder_id)

    def mark_fired(
        self, reminder_id: str, *, now: datetime | None = None
    ) -> Reminder | None:
        row = self._repo.get(reminder_id)
        current = Reminder.from_dict(row) if row else None
        if current is None:
            return None
        updated = current.fired(now=now or _now())
        self._repo.upsert(updated.to_dict())
        return updated

    def acknowledge(
        self, reminder_id: str, *, now: datetime | None = None
    ) -> Reminder | None:
        row = self._repo.get(reminder_id)
        current = Reminder.from_dict(row) if row else None
        if current is None:
            return None
        updated = current.acknowledged(now=now or _now())
        self._repo.upsert(updated.to_dict())
        return updated


def create_reminder_store(log_directory: Path, *, enabled: bool = True) -> ReminderStore:
    """Build the JSON reminder store that lives beside the log files.

    Kept for ``--dry-run`` and tests; the composition root uses
    :class:`SqliteReminderStore` against the shared database by default.
    """
    if not enabled:
        return NullReminderStore()
    return JsonReminderStore(log_directory / REMINDERS_FILENAME)
