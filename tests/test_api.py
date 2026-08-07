"""Tests for the FastAPI backend: every router against a real (temp) SQLite
database, through :class:`fastapi.testclient.TestClient`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from api.state import AppState
from core.config_service import ConfigService
from core.dispatcher import ExecutionContext
from core.history import SqliteCommandHistory
from core.memory import MemoryService
from core.models import AssistantState
from core.reminders import SqliteReminderStore


@pytest.fixture
def yaml_config_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "config"
    directory.mkdir()
    (directory / "settings.yaml").write_text(
        """
speech:
  engine: console
tts:
  engine: console
  rate: 185
assistant:
  display_name: Friday
  wake_words: [friday]
logging:
  directory: "{logs}"
security:
  allowed_commands: [npm]
  allowed_path_roots: ["{root}"]
""".format(logs=(tmp_path / "logs").as_posix(), root=tmp_path.as_posix()),
        encoding="utf-8",
    )
    (directory / "commands.yaml").write_text(
        """
applications:
  vscode:
    exe: code.cmd
    aliases: ["code"]
websites:
  youtube:
    url: https://youtube.com
intents:
  - name: open_terminal
    patterns: ["open terminal"]
""",
        encoding="utf-8",
    )
    return directory


@pytest.fixture
def client(tmp_path: Path, yaml_config_dir: Path) -> TestClient:
    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=yaml_config_dir, root_dir=tmp_path
    )
    state = AppState(
        config_service=service,
        history=SqliteCommandHistory(service.connection),
        reminders=SqliteReminderStore(service.connection),
    )
    return TestClient(create_app(state))


def test_health(client: TestClient) -> None:
    assert client.get("/api/health").json() == {"ok": True}


# ---------------------------------------------------------------------------
# Catalog (applications used as the representative kind)
# ---------------------------------------------------------------------------


def test_catalog_list_reflects_migrated_yaml(client: TestClient) -> None:
    keys = [e["key"] for e in client.get("/api/applications").json()]
    assert "vscode" in keys


def test_catalog_crud(client: TestClient) -> None:
    put = client.put(
        "/api/applications/notepad",
        json={"data": {"exe": "notepad.exe"}, "aliases": ["np"]},
    )
    assert put.status_code == 200
    assert put.json() == {
        "key": "notepad",
        "data": {"exe": "notepad.exe"},
        "aliases": ["np"],
        "enabled": True,
    }

    assert client.get("/api/applications/notepad").json()["data"]["exe"] == "notepad.exe"

    disabled = client.patch("/api/applications/notepad/enabled", json={"enabled": False})
    assert disabled.json()["enabled"] is False

    assert client.delete("/api/applications/notepad").json() == {"deleted": True}
    assert client.get("/api/applications/notepad").status_code == 404
    assert client.delete("/api/applications/notepad").status_code == 404


def test_catalog_entity_types_are_isolated(client: TestClient) -> None:
    client.put("/api/applications/shared", json={"data": {"exe": "a.exe"}})
    client.put("/api/folders/shared", json={"data": {"path": "C:\\x"}})
    assert client.get("/api/applications/shared").json()["data"] == {"exe": "a.exe"}
    assert client.get("/api/folders/shared").json()["data"] == {"path": "C:\\x"}


def test_catalog_rejects_invalid_data(client: TestClient) -> None:
    # A folder with no 'path' fails AppConfig validation on reload.
    resp = client.put("/api/folders/bad", json={"data": {"not_a_path_key": "x"}})
    assert resp.status_code == 400


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def test_commands_crud(client: TestClient) -> None:
    put = client.put(
        "/api/commands/lock_screen",
        json={"patterns": ["lock the screen"], "description": "Lock it"},
    )
    assert put.status_code == 200
    names = [c["name"] for c in client.get("/api/commands").json()]
    assert "lock_screen" in names and "open_terminal" in names

    assert client.delete("/api/commands/lock_screen").json() == {"deleted": True}
    assert client.delete("/api/commands/lock_screen").status_code == 404


# ---------------------------------------------------------------------------
# Settings / assistant
# ---------------------------------------------------------------------------


def test_settings_get_and_set(client: TestClient) -> None:
    assert client.get("/api/settings/tts").json()["data"]["rate"] == 185
    put = client.put("/api/settings/tts", json={"data": {"engine": "console", "rate": 220}})
    assert put.json()["data"]["rate"] == 220
    assert client.get("/api/settings/unknown_section").status_code == 404


def test_assistant_identity_get_and_set(client: TestClient) -> None:
    assert client.get("/api/assistant").json()["data"]["display_name"] == "Friday"
    put = client.put("/api/assistant", json={"data": {"display_name": "Athena"}})
    assert put.json()["data"]["display_name"] == "Athena"
    assert client.get("/api/assistant/running").json() == {"running": False}


# ---------------------------------------------------------------------------
# Reminders
# ---------------------------------------------------------------------------


def test_reminders_lifecycle(client: TestClient) -> None:
    created = client.post(
        "/api/reminders", json={"message": "drink water", "interval_seconds": 3600}
    ).json()
    assert created["message"] == "drink water"
    assert created["retry_seconds"] == 900.0  # default from settings

    listed = client.get("/api/reminders").json()
    assert len(listed) == 1

    ack = client.post(f"/api/reminders/{created['id']}/acknowledge")
    assert ack.status_code == 200

    assert client.delete(f"/api/reminders/{created['id']}").json() == {"deleted": True}
    assert client.delete(f"/api/reminders/{created['id']}").status_code == 404


def test_reminder_creation_rejects_non_positive_interval(client: TestClient) -> None:
    resp = client.post("/api/reminders", json={"message": "x", "interval_seconds": 0})
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------


def test_history_starts_empty(client: TestClient) -> None:
    assert client.get("/api/history").json() == []


def test_history_reflects_recorded_commands(tmp_path: Path, yaml_config_dir: Path) -> None:
    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=yaml_config_dir, root_dir=tmp_path
    )
    history = SqliteCommandHistory(service.connection)
    from core.history import HistoryEntry

    history.record(HistoryEntry.create("open vscode", success=True, intent="open_target"))
    history.record(HistoryEntry.create("git status", success=False, intent="git_status"))

    state = AppState(config_service=service, history=history)
    client = TestClient(create_app(state))

    recent = client.get("/api/history").json()
    assert [e["command"] for e in recent] == ["git status", "open vscode"]

    found = client.get("/api/history/search", params={"q": "git"}).json()
    assert [e["command"] for e in found] == ["git status"]


# ---------------------------------------------------------------------------
# Diagnostics / home
# ---------------------------------------------------------------------------


def test_diagnostics_includes_database_and_reminder_checks(client: TestClient) -> None:
    report = client.get("/api/diagnostics").json()
    names = [c["name"] for c in report["checks"]]
    assert "Database" in names
    assert "Reminder engine" in names
    assert "healthy" in report


def test_home_status(client: TestClient) -> None:
    status = client.get("/api/home").json()
    assert status["assistant_name"] == "Friday"
    assert status["running"] is False
    assert "cpu_percent" in status and "ram_percent" in status
    assert status["recent_commands"] == []
    assert status["upcoming_reminders"] == []


def test_home_state_is_offline_with_no_assistant_running(client: TestClient) -> None:
    assert client.get("/api/home").json()["state"] == "offline"


def _bare_assistant(config, *, transcripts=None, voice_input=True):
    """An assistant wired just enough to be read through the API.

    ``listener=None`` is safe because these tests never run a turn - they
    inspect the properties ``/api/home`` reports.
    """
    from core.assistant import Assistant
    from core.dispatcher import Dispatcher
    from core.executor import AutoApproveConfirmation, ExecutionEngine
    from core.parser import create_parser
    from core.planner import RuleBasedPlanner
    from speech.speak import ConsoleSpeaker
    from speech.wakeword import TextWakeWordDetector

    speaker = ConsoleSpeaker()
    context = ExecutionContext(config=config, speaker=speaker)
    return Assistant(
        config,
        listener=None,  # type: ignore[arg-type]  # never called in these tests
        wake_word=TextWakeWordDetector(config.wake_word),
        parser=create_parser(config),
        planner=RuleBasedPlanner(config),
        engine=ExecutionEngine(
            Dispatcher(), context, confirmations=AutoApproveConfirmation()
        ),
        speaker=speaker,
        transcripts=transcripts,
        voice_input=voice_input,
    )


def test_home_reports_the_live_assistant_state(
    tmp_path: Path, yaml_config_dir: Path
) -> None:
    from core.models import AssistantState

    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=yaml_config_dir, root_dir=tmp_path
    )
    assistant = _bare_assistant(service.config)
    assistant._state = AssistantState.THINKING  # simulate mid-turn, no listener I/O

    state = AppState(config_service=service)
    state.assistant = assistant
    api_client = TestClient(create_app(state))

    assert api_client.get("/api/home").json()["state"] == "thinking"


def test_home_exposes_every_field_the_dashboard_reads(client: TestClient) -> None:
    """Pydantic silently drops kwargs for fields the model does not declare,
    so a field added to the router but not the schema vanishes without error."""
    body = client.get("/api/home").json()
    for field in (
        "assistant_name",
        "running",
        "state",
        "conversation",
        "transcript",
        "partial",
        "response",
        "voice_input",
        "voice_engine",
        "speech_engine",
        "planner",
        "cpu_percent",
        "ram_percent",
        "recent_commands",
        "upcoming_reminders",
    ):
        assert field in body, f"/api/home stopped reporting {field!r}"


def test_home_reports_text_only_as_running_not_offline(
    tmp_path: Path, yaml_config_dir: Path
) -> None:
    """The whole point of text-only mode: a machine with no microphone must
    not look broken. `offline` means "there is nothing there to talk to"."""
    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=yaml_config_dir, root_dir=tmp_path
    )
    assistant = _bare_assistant(service.config, voice_input=False)
    assistant._state = AssistantState.IDLE

    state = AppState(config_service=service)
    state.assistant = assistant
    state.assistant_running = True

    body = TestClient(create_app(state)).get("/api/home").json()

    assert body["state"] == "idle"
    assert body["running"] is True
    assert body["voice_input"] is False


def test_home_reports_voice_input_when_there_is_a_microphone(
    tmp_path: Path, yaml_config_dir: Path
) -> None:
    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=yaml_config_dir, root_dir=tmp_path
    )
    state = AppState(config_service=service)
    state.assistant = _bare_assistant(service.config)

    assert TestClient(create_app(state)).get("/api/home").json()["voice_input"] is True


# ---------------------------------------------------------------------------
# Typed commands
# ---------------------------------------------------------------------------


class _StubAssistant:
    """Records how `handle_command` was called and returns a canned turn."""

    def __init__(self, turn: Any) -> None:
        self._turn = turn
        self.calls: list[tuple[str, bool, bool]] = []
        self.voice_input = False
        self.last_transcript = ""
        self.last_response = ""
        self.partial_transcript = ""
        self.in_conversation = False
        self.state = AssistantState.IDLE

    def handle_command(
        self, command: str, *, learn: bool = True, speak: bool = True
    ) -> Any:
        self.calls.append((command, learn, speak))
        return self._turn


def _turn(**overrides: Any) -> Any:
    """A Turn as `Assistant._finish` would build one."""
    from core.assistant import Turn
    from core.models import ExecutionReport, Intent, Plan

    fields: dict[str, Any] = {
        "transcript": "open youtube",
        "intent": Intent(name="open_website"),
        "plan": Plan.empty("open_website"),
        "report": ExecutionReport(),
        "response": "YouTube has been opened.",
    }
    return Turn(**{**fields, **overrides})


def test_typed_command_needs_a_running_assistant(client: TestClient) -> None:
    response = client.post("/api/assistant/command", json={"text": "open youtube"})

    assert response.status_code == 503
    assert "not running" in response.json()["detail"]


def test_typed_command_rejects_blank_text(client: TestClient) -> None:
    assert client.post("/api/assistant/command", json={"text": ""}).status_code == 422
    assert client.post("/api/assistant/command", json={"text": "   "}).status_code == 422


def test_typed_command_runs_the_pipeline_and_reports_the_turn(
    tmp_path: Path, yaml_config_dir: Path
) -> None:
    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=yaml_config_dir, root_dir=tmp_path
    )
    stub = _StubAssistant(_turn())
    state = AppState(config_service=service)
    state.assistant = stub  # type: ignore[assignment]

    body = (
        TestClient(create_app(state))
        .post("/api/assistant/command", json={"text": "  open youtube  "})
        .json()
    )

    # Trimmed before it reaches the pipeline, and never spoken or learned from.
    assert stub.calls == [("open youtube", False, False)]
    assert body["transcript"] == "open youtube"
    assert body["intent"] == "open_website"
    assert body["response"] == "YouTube has been opened."


def test_a_failed_typed_command_is_a_result_not_an_error(
    tmp_path: Path, yaml_config_dir: Path
) -> None:
    """A command that ran and failed is data. Only a missing assistant or a
    structural failure is an HTTP error."""
    from core.models import Intent, Plan

    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=yaml_config_dir, root_dir=tmp_path
    )
    stub = _StubAssistant(
        _turn(
            intent=Intent(name="unknown"),
            plan=Plan.empty("unknown"),
            response="Sorry, I don't know how to do that yet.",
        )
    )
    state = AppState(config_service=service)
    state.assistant = stub  # type: ignore[assignment]

    response = TestClient(create_app(state)).post(
        "/api/assistant/command", json={"text": "do a barrel roll"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["understood"] is False
    assert body["success"] is False


def test_home_exposes_the_interim_transcript(tmp_path: Path, yaml_config_dir: Path) -> None:
    """A streaming recogniser publishes to the relay; the dashboard reads it
    from here. Cleared once the final transcript lands."""
    from core.transcript import TranscriptRelay

    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=yaml_config_dir, root_dir=tmp_path
    )
    relay = TranscriptRelay()
    assistant = _bare_assistant(service.config, transcripts=relay)

    state = AppState(config_service=service)
    state.assistant = assistant
    client = TestClient(create_app(state))

    assert client.get("/api/home").json()["partial"] == ""

    relay.publish("what is lara")
    assert client.get("/api/home").json()["partial"] == "what is lara"

    relay.clear()
    assert client.get("/api/home").json()["partial"] == ""


def test_home_reports_the_resolved_speech_engine(
    tmp_path: Path, yaml_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The dashboard must show the engine actually running (v1.0): a
    machine with no faster-whisper reports "Google", not "whisper"."""
    (yaml_config_dir / "settings.yaml").write_text(
        (yaml_config_dir / "settings.yaml").read_text(encoding="utf-8")
        + "\nspeech:\n  engine: whisper\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("core.engines._whisper_available", lambda: False)
    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=yaml_config_dir, root_dir=tmp_path
    )
    api_client = TestClient(create_app(AppState(config_service=service)))

    status = api_client.get("/api/home").json()
    assert status["speech_engine"] == "Google"


# ---------------------------------------------------------------------------
# Export / import
# ---------------------------------------------------------------------------


def test_export_and_import(client: TestClient, tmp_path: Path) -> None:
    client.put("/api/applications/notepad", json={"data": {"exe": "notepad.exe"}})
    export_dir = tmp_path / "backup"
    resp = client.post("/api/settings/export", json={"target_dir": str(export_dir)})
    assert resp.status_code == 200
    assert (export_dir / "settings.yaml").is_file()

    resp = client.post("/api/settings/import", json={"source_dir": str(export_dir)})
    assert resp.status_code == 200
    assert "notepad" in [e["key"] for e in client.get("/api/applications").json()]


# ---------------------------------------------------------------------------
# Memory (Phase 5)
# ---------------------------------------------------------------------------


def test_notes_crud(client: TestClient) -> None:
    created = client.post("/api/memory/notes", json={"text": "my VPS IP is 1.2.3.4"}).json()
    assert created["text"] == "my VPS IP is 1.2.3.4"

    assert [n["id"] for n in client.get("/api/memory/notes").json()] == [created["id"]]
    assert client.get("/api/memory/notes", params={"q": "vps"}).json()
    assert client.get("/api/memory/notes", params={"q": "nonexistent"}).json() == []

    updated = client.put(
        f"/api/memory/notes/{created['id']}", json={"text": "updated"}
    ).json()
    assert updated["text"] == "updated"

    assert client.delete(f"/api/memory/notes/{created['id']}").json() == {"deleted": True}
    assert client.delete(f"/api/memory/notes/{created['id']}").status_code == 404
    assert (
        client.put(f"/api/memory/notes/{created['id']}", json={"text": "x"}).status_code
        == 404
    )


def test_preferences_crud(client: TestClient) -> None:
    assert client.get("/api/memory/preferences").json() == []

    put = client.put("/api/memory/preferences/theme", json={"value": "dark"})
    assert put.json() == {"key": "theme", "value": "dark"}
    assert client.get("/api/memory/preferences").json() == [
        {"key": "theme", "value": "dark"}
    ]

    assert client.delete("/api/memory/preferences/theme").json() == {"deleted": True}
    assert client.delete("/api/memory/preferences/theme").status_code == 404


def test_facts_crud(client: TestClient) -> None:
    put = client.put(
        "/api/memory/facts/preferred_editor",
        json={"value": "VS Code", "category": "preference"},
    )
    assert put.json()["value"] == "VS Code"

    facts = client.get("/api/memory/facts").json()
    assert facts[0]["key"] == "preferred_editor"
    assert (
        client.get("/api/memory/facts", params={"category": "preference"}).json() == facts
    )
    assert client.get("/api/memory/facts", params={"category": "nonexistent"}).json() == []

    assert client.delete("/api/memory/facts/preferred_editor").json() == {"deleted": True}
    assert client.delete("/api/memory/facts/preferred_editor").status_code == 404


def test_conversations_empty_by_default(client: TestClient) -> None:
    assert client.get("/api/memory/conversations").json() == []


def test_conversations_list_and_search(tmp_path: Path, yaml_config_dir: Path) -> None:
    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=yaml_config_dir, root_dir=tmp_path
    )
    memory = MemoryService(service.connection)
    memory.record_conversation(
        "open vscode", "VS Code has been opened.", intent="open_target"
    )
    memory.record_conversation("git status", "3 files changed.", intent="git_status")

    state = AppState(config_service=service, memory=memory)
    api_client = TestClient(create_app(state))

    recent = api_client.get("/api/memory/conversations").json()
    assert [c["transcript"] for c in recent] == ["git status", "open vscode"]

    found = api_client.get("/api/memory/conversations", params={"q": "vscode"}).json()
    assert [c["transcript"] for c in found] == ["open vscode"]


def test_memory_diagnostics_endpoint(client: TestClient) -> None:
    client.post("/api/memory/notes", json={"text": "a note"})
    summary = client.get("/api/memory/diagnostics").json()
    assert summary["note_count"] == 1
    assert summary["indexes_ok"] is True
    assert summary["storage_bytes"] > 0


# ---------------------------------------------------------------------------
# Learning (Phase 6)
# ---------------------------------------------------------------------------


def test_learning_events_empty_by_default(client: TestClient) -> None:
    assert client.get("/api/learning/events").json() == []
    summary = client.get("/api/learning/diagnostics").json()
    assert summary == {
        "enabled": True,
        "counts": {"application": 0, "project": 0, "folder": 0, "website": 0, "command": 0},
        "total": 0,
    }


def test_learning_events_list_filter_and_forget(
    tmp_path: Path, yaml_config_dir: Path
) -> None:
    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=yaml_config_dir, root_dir=tmp_path
    )
    memory = MemoryService(service.connection)
    service.upsert_catalog_entry(
        "application", "notion", {"exe": "C:/Notion/Notion.exe", "source": "learned"}
    )
    memory.remember_fact(
        "learning:application:notion",
        "C:/Notion/Notion.exe",
        category="learned_application",
    )

    state = AppState(config_service=service, memory=memory)
    api_client = TestClient(create_app(state))

    events = api_client.get("/api/learning/events").json()
    assert [e["key"] for e in events] == ["notion"]
    assert events[0]["kind"] == "application"

    assert api_client.get("/api/learning/events", params={"kind": "website"}).json() == []

    summary = api_client.get("/api/learning/diagnostics").json()
    assert summary["counts"]["application"] == 1
    assert summary["total"] == 1

    assert api_client.delete("/api/learning/events/application/notion").json() == {
        "deleted": True
    }
    assert api_client.get("/api/learning/events").json() == []
    assert "notion" not in service.config.applications
    assert api_client.delete("/api/learning/events/application/notion").status_code == 404


def test_home_reports_conversation_mode(tmp_path: Path, yaml_config_dir: Path) -> None:
    from core.assistant import Assistant
    from core.dispatcher import Dispatcher
    from core.executor import AutoApproveConfirmation, ExecutionEngine
    from core.parser import create_parser
    from core.planner import RuleBasedPlanner
    from speech.speak import ConsoleSpeaker
    from speech.wakeword import TextWakeWordDetector

    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=yaml_config_dir, root_dir=tmp_path
    )
    config = service.config
    speaker = ConsoleSpeaker()
    assistant = Assistant(
        config,
        listener=None,  # type: ignore[arg-type]
        wake_word=TextWakeWordDetector(config.wake_word),
        parser=create_parser(config),
        planner=RuleBasedPlanner(config),
        engine=ExecutionEngine(
            Dispatcher(),
            ExecutionContext(config=config, speaker=speaker),
            confirmations=AutoApproveConfirmation(),
        ),
        speaker=speaker,
    )

    state = AppState(config_service=service)
    state.assistant = assistant
    api_client = TestClient(create_app(state))

    assert api_client.get("/api/home").json()["conversation"] is False

    assistant._open_conversation()
    assert api_client.get("/api/home").json()["conversation"] is True


# ---------------------------------------------------------------------------
# Voice log: what was heard, and what was decided about it
# ---------------------------------------------------------------------------


def test_home_reports_what_was_heard_and_ignored(
    tmp_path: Path, yaml_config_dir: Path
) -> None:
    """A windowed app has no console, so `ignored` reaches the user through no
    other path - and "heard you, but no wake word" is exactly the thing that
    looks like "never heard you" when it is not shown."""
    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=yaml_config_dir, root_dir=tmp_path
    )
    state = AppState(config_service=service)
    state.voice_log.heard("open you tube")
    state.voice_log.ignored("open you tube")

    body = TestClient(create_app(state)).get("/api/home").json()

    assert [(e["kind"], e["text"]) for e in body["voice_log"]] == [
        ("heard", "open you tube"),
        ("ignored", "open you tube"),
    ]


def test_the_voice_log_is_bounded(tmp_path: Path, yaml_config_dir: Path) -> None:
    """It is polled every 700ms and lives forever; it must not grow forever."""
    from core.status import RecordingStatusReporter

    reporter = RecordingStatusReporter(limit=3)
    for index in range(10):
        reporter.heard(f"utterance {index}")

    events = reporter.recent()

    assert len(events) == 3
    assert events[-1].text == "utterance 9", "newest last"
