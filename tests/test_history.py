"""Tests for command history and the commands that read it."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from core.history import (
    CommandHistory,
    HistoryEntry,
    HistoryReader,
    InMemoryCommandHistory,
    JsonlCommandHistory,
    NullCommandHistory,
    create_history,
)
from core.models import ActionType, Intent
from core.planner import RuleBasedPlanner
from utils.config import AppConfig


@pytest.fixture
def history(tmp_path: Path) -> JsonlCommandHistory:
    return JsonlCommandHistory(tmp_path / "logs" / "history.jsonl")


def entry(
    command: str, *, success: bool = True, intent: str = "open_target"
) -> HistoryEntry:
    return HistoryEntry.create(command, success=success, intent=intent)


# ---------------------------------------------------------------------------
# Protocol conformance
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "store",
    [NullCommandHistory(), InMemoryCommandHistory(), JsonlCommandHistory(Path("x"))],
)
def test_every_store_satisfies_the_protocols(store: object) -> None:
    assert isinstance(store, CommandHistory)
    assert isinstance(store, HistoryReader)


# ---------------------------------------------------------------------------
# The JSONL file
# ---------------------------------------------------------------------------


def test_writes_one_json_object_per_line(history: JsonlCommandHistory) -> None:
    history.record(entry("open vscode"))
    history.record(entry("git status", intent="git_status"))

    lines = history.path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2

    first = json.loads(lines[0])
    assert first["command"] == "open vscode"
    assert first["success"] is True
    assert first["intent"] == "open_target"
    assert first["time"]


def test_creates_the_log_directory(tmp_path: Path) -> None:
    store = JsonlCommandHistory(tmp_path / "deep" / "nested" / "history.jsonl")
    store.record(entry("open downloads"))
    assert store.path.is_file()


def test_records_failures_with_detail(history: JsonlCommandHistory) -> None:
    history.record(
        HistoryEntry.create(
            "start backend workspace", success=False, detail="port never opened"
        )
    )
    record = json.loads(history.path.read_text(encoding="utf-8").strip())
    assert record["success"] is False
    assert record["detail"] == "port never opened"


def test_last_returns_the_most_recent(history: JsonlCommandHistory) -> None:
    history.record(entry("open vscode"))
    history.record(entry("git status"))

    last = history.last()
    assert last is not None and last.command == "git status"


def test_recent_is_newest_first(history: JsonlCommandHistory) -> None:
    for command in ("one", "two", "three"):
        history.record(entry(command))

    assert [item.command for item in history.recent(2)] == ["three", "two"]


def test_recent_on_an_empty_history(history: JsonlCommandHistory) -> None:
    assert history.recent() == ()
    assert history.last() is None


def test_zero_limit_returns_nothing(history: JsonlCommandHistory) -> None:
    history.record(entry("open vscode"))
    assert history.recent(0) == ()


def test_malformed_lines_are_skipped(history: JsonlCommandHistory) -> None:
    """A corrupt history must never stop a command from running."""
    history.record(entry("good one"))
    with history.path.open("a", encoding="utf-8") as handle:
        handle.write("this is not json\n")
        handle.write('{"no_command": true}\n')
        handle.write("\n")
    history.record(entry("good two"))

    assert [item.command for item in history.recent(5)] == ["good two", "good one"]


def test_unwritable_path_is_not_fatal(tmp_path: Path) -> None:
    blocker = tmp_path / "blocked"
    blocker.write_text("I am a file, not a directory", encoding="utf-8")

    JsonlCommandHistory(blocker / "history.jsonl").record(entry("open vscode"))


def test_missing_file_reads_as_empty(tmp_path: Path) -> None:
    assert JsonlCommandHistory(tmp_path / "absent.jsonl").recent() == ()


def test_only_the_tail_is_read(tmp_path: Path) -> None:
    store = JsonlCommandHistory(tmp_path / "history.jsonl", max_read_lines=10)
    for index in range(50):
        store.record(entry(f"command {index}"))

    recent = store.recent(3)
    assert [item.command for item in recent] == ["command 49", "command 48", "command 47"]


# ---------------------------------------------------------------------------
# Entries
# ---------------------------------------------------------------------------


def test_entry_round_trips_through_json() -> None:
    original = HistoryEntry.create(
        "run tests", success=False, intent="run_tests", duration=1.5
    )
    restored = HistoryEntry.from_dict(json.loads(json.dumps(original.to_dict())))
    assert restored == original


def test_entry_rejects_records_without_a_command() -> None:
    assert HistoryEntry.from_dict({"time": "now"}) is None
    assert HistoryEntry.from_dict({"command": "   "}) is None
    assert HistoryEntry.from_dict("not a dict") is None


def test_timestamp_is_iso_utc() -> None:
    moment = datetime(2026, 7, 31, 14, 32, tzinfo=UTC)
    assert (
        HistoryEntry.create("x", success=True, now=moment).time
        == "2026-07-31T14:32:00+00:00"
    )


def test_spoken_time_is_readable() -> None:
    moment = datetime(2026, 7, 31, 14, 32, tzinfo=UTC)
    assert HistoryEntry.create("x", success=True, now=moment).spoken_time == "at 14:32"


def test_spoken_time_tolerates_a_bad_timestamp() -> None:
    assert HistoryEntry(time="whenever", command="x", success=True).spoken_time == ""


# ---------------------------------------------------------------------------
# In-memory and null stores
# ---------------------------------------------------------------------------


def test_in_memory_store() -> None:
    store = InMemoryCommandHistory()
    store.record(entry("one"))
    store.record(entry("two"))

    assert store.last().command == "two"  # type: ignore[union-attr]
    assert [item.command for item in store.recent(5)] == ["two", "one"]


def test_null_store_records_nothing() -> None:
    store = NullCommandHistory()
    store.record(entry("open vscode"))
    assert store.last() is None and store.recent() == ()


def test_factory(tmp_path: Path) -> None:
    assert isinstance(create_history(tmp_path), JsonlCommandHistory)
    assert isinstance(create_history(tmp_path, enabled=False), NullCommandHistory)


# ---------------------------------------------------------------------------
# Commands that read history
# ---------------------------------------------------------------------------


def test_last_command_is_answered_from_history(config: AppConfig) -> None:
    store = InMemoryCommandHistory()
    store.record(entry("open downloads"))
    planner = RuleBasedPlanner(config, history=store)

    plan = planner.plan(Intent(name="last_command"))

    assert plan.actions[0].action_type is ActionType.SPEAK
    assert "open downloads" in plan.actions[0].parameters["text"]


def test_last_command_reports_failure(config: AppConfig) -> None:
    store = InMemoryCommandHistory()
    store.record(entry("start backend workspace", success=False))

    plan = RuleBasedPlanner(config, history=store).plan(Intent(name="last_command"))

    assert "failed" in plan.actions[0].parameters["text"]


def test_last_command_with_no_history(config: AppConfig) -> None:
    plan = RuleBasedPlanner(config).plan(Intent(name="last_command"))
    assert "not run anything yet" in plan.actions[0].parameters["text"]


def test_recent_commands_lists_several(config: AppConfig) -> None:
    store = InMemoryCommandHistory()
    for command in ("open vscode", "git status", "run tests"):
        store.record(entry(command))

    plan = RuleBasedPlanner(config, history=store).plan(Intent(name="recent_commands"))

    spoken = plan.actions[0].parameters["text"]
    assert "open vscode" in spoken and "run tests" in spoken


def test_recent_commands_with_no_history(config: AppConfig) -> None:
    plan = RuleBasedPlanner(config).plan(Intent(name="recent_commands"))
    assert "not run anything yet" in plan.actions[0].parameters["text"]
