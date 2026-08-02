"""Tests for the SQLite persistence layer: schema, repositories, migration,
ConfigService, and the Sqlite-backed history/reminder stores.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from core.config_service import ConfigService
from core.history import HistoryEntry, SqliteCommandHistory
from core.models import ConfigurationError
from core.reminders import Reminder, SqliteReminderStore
from db.connection import connect
from db.migration import already_migrated, mark_migrated, migrate_from_yaml
from db.repositories import (
    AssistantRepository,
    CatalogRepository,
    CommandsRepository,
    HistoryRepository,
    ReminderRepository,
    SettingsRepository,
)
from db.schema import create_schema
from utils.config import load_config

MOMENT = datetime(2026, 8, 1, 9, 0, tzinfo=UTC)


@pytest.fixture
def conn(tmp_path: Path) -> sqlite3.Connection:
    return connect(tmp_path / "test.db")


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------


def test_schema_creation_is_idempotent(conn: sqlite3.Connection) -> None:
    create_schema(conn)
    create_schema(conn)
    tables = {
        row["name"]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    for expected in (
        "db_meta",
        "settings",
        "assistant",
        "catalog_entries",
        "aliases",
        "commands",
        "reminders",
        "history",
        "conversations",
        "notes",
        "preferences",
        "memories",
        "recent_context",
    ):
        assert expected in tables


# ---------------------------------------------------------------------------
# Repositories
# ---------------------------------------------------------------------------


def test_settings_repository_round_trips(conn: sqlite3.Connection) -> None:
    repo = SettingsRepository(conn)
    repo.set("speech", {"engine": "console"})
    assert repo.get("speech") == {"engine": "console"}
    assert repo.get("missing") == {}
    repo.set("speech", {"engine": "whisper"})
    assert repo.get("speech") == {"engine": "whisper"}
    assert "speech" in repo.all_sections()


def test_assistant_repository_round_trips(conn: sqlite3.Connection) -> None:
    repo = AssistantRepository(conn)
    assert repo.get() == {}
    repo.set({"display_name": "Friday"})
    assert repo.get() == {"display_name": "Friday"}
    repo.set({"display_name": "Athena"})
    assert repo.get() == {"display_name": "Athena"}


def test_catalog_repository_crud_and_aliases(conn: sqlite3.Connection) -> None:
    repo = CatalogRepository(conn)
    repo.upsert("application", "vscode", {"exe": "code.cmd"}, aliases=("code", "vs code"))

    entry = repo.get("application", "vscode")
    assert entry is not None
    assert entry["exe"] == "code.cmd"
    assert entry["aliases"] == ("code", "vs code")
    assert entry["enabled"] is True

    assert list(repo.list("application")) == ["vscode"]
    assert repo.list("folder") == {}

    assert repo.set_enabled("application", "vscode", False) is True
    assert repo.get("application", "vscode")["enabled"] is False
    assert repo.set_enabled("application", "missing", False) is False

    assert repo.delete("application", "vscode") is True
    assert repo.get("application", "vscode") is None
    assert repo.get_aliases("application", "vscode") == ()
    assert repo.delete("application", "vscode") is False


def test_catalog_repository_isolates_entity_types(conn: sqlite3.Connection) -> None:
    repo = CatalogRepository(conn)
    repo.upsert("application", "shared", {"exe": "a.exe"})
    repo.upsert("folder", "shared", {"path": "C:\\x"})
    assert repo.get("application", "shared")["exe"] == "a.exe"
    assert repo.get("folder", "shared")["path"] == "C:\\x"


def test_commands_repository_crud(conn: sqlite3.Connection) -> None:
    repo = CommandsRepository(conn)
    repo.upsert("lock_screen", patterns=("lock the screen",), description="Lock it")
    listed = repo.list()
    assert listed["lock_screen"]["patterns"] == ("lock the screen",)
    assert listed["lock_screen"]["enabled"] is True
    assert repo.delete("lock_screen") is True
    assert repo.list() == {}


def test_reminder_repository_crud(conn: sqlite3.Connection) -> None:
    repo = ReminderRepository(conn)
    reminder = Reminder.create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0, now=MOMENT
    )
    repo.upsert(reminder.to_dict())
    assert repo.get(reminder.id)["message"] == "drink water"
    assert len(repo.all()) == 1

    fired = reminder.fired(now=MOMENT)
    repo.upsert(fired.to_dict())
    assert repo.get(reminder.id)["awaiting_ack"] == 1

    assert repo.delete(reminder.id) is True
    assert repo.get(reminder.id) is None


def test_history_repository_recent_and_search(conn: sqlite3.Connection) -> None:
    repo = HistoryRepository(conn)
    for command in ("open vscode", "git status", "run tests"):
        repo.append(HistoryEntry.create(command, success=True).to_dict())

    assert [e["command"] for e in repo.recent(2)] == ["run tests", "git status"]
    assert repo.last()["command"] == "run tests"
    assert [e["command"] for e in repo.search("git")] == ["git status"]
    assert repo.recent(0) == []


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------


def test_migration_is_tracked(conn: sqlite3.Connection) -> None:
    assert not already_migrated(conn)
    mark_migrated(conn)
    assert already_migrated(conn)


def test_migrate_from_yaml_populates_every_kind(conn: sqlite3.Connection) -> None:
    settings_raw = {
        "speech": {"engine": "console"},
        "assistant": {"display_name": "Friday"},
    }
    commands_raw = {
        "applications": {"vscode": {"exe": "code.cmd", "aliases": ["code"]}},
        "folders": {"downloads": "C:\\Downloads"},  # shorthand form
        "websites": {"youtube": {"url": "https://youtube.com"}},
        "projects": {"backend": {"path": "C:\\backend", "port": 8000}},
        "workspaces": {"work": ["backend"]},  # shorthand list form
        "intents": [{"name": "open_terminal", "patterns": ["open terminal"]}],
        "defaults": {"project": "backend"},
    }
    migrate_from_yaml(conn, settings_raw, commands_raw)

    assert SettingsRepository(conn).get("speech") == {"engine": "console"}
    assert AssistantRepository(conn).get() == {"display_name": "Friday"}

    catalog = CatalogRepository(conn)
    assert catalog.get("application", "vscode")["aliases"] == ("code",)
    assert catalog.get("folder", "downloads")["path"] == "C:\\Downloads"
    assert catalog.get("project", "backend")["port"] == 8000
    assert catalog.get("workspace", "work")["projects"] == ["backend"]

    assert CommandsRepository(conn).list()["open_terminal"]["patterns"] == (
        "open terminal",
    )
    assert SettingsRepository(conn).get("defaults") == {"project": "backend"}
    assert already_migrated(conn)


# ---------------------------------------------------------------------------
# ConfigService
# ---------------------------------------------------------------------------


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


def test_config_service_migrates_on_first_use(
    tmp_path: Path, yaml_config_dir: Path
) -> None:
    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=yaml_config_dir, root_dir=tmp_path
    )
    config = service.config
    assert config.assistant.display_name == "Friday"
    assert "vscode" in config.applications
    assert "youtube" in config.websites
    assert any(i.name == "open_terminal" for i in config.intents)


def test_config_service_reopen_does_not_remigrate(
    tmp_path: Path, yaml_config_dir: Path
) -> None:
    db_path = tmp_path / "friday.db"
    ConfigService(db_path=db_path, config_dir=yaml_config_dir, root_dir=tmp_path)

    # Mutate directly, then reopen: a re-migration would wipe this out.
    conn = connect(db_path)
    CatalogRepository(conn).upsert("application", "extra", {"exe": "extra.exe"})
    conn.close()

    reopened = ConfigService(db_path=db_path, config_dir=yaml_config_dir, root_dir=tmp_path)
    assert "extra" in reopened.config.applications
    assert "vscode" in reopened.config.applications  # original data intact


def test_config_service_matches_load_config(tmp_path: Path, yaml_config_dir: Path) -> None:
    """Migrating and reading back must produce the same AppConfig load_config() would."""
    from_yaml = load_config(yaml_config_dir, root_dir=tmp_path)
    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=yaml_config_dir, root_dir=tmp_path
    )
    from_db = service.config

    assert from_db.assistant.display_name == from_yaml.assistant.display_name
    assert set(from_db.applications) == set(from_yaml.applications)
    assert from_db.applications["vscode"].executable == "code.cmd"
    assert set(from_db.websites) == set(from_yaml.websites)
    assert [i.name for i in from_db.intents] == [i.name for i in from_yaml.intents]


def test_config_service_mutations_reload_automatically(
    tmp_path: Path, yaml_config_dir: Path
) -> None:
    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=yaml_config_dir, root_dir=tmp_path
    )
    assert "notepad" not in service.config.applications

    service.upsert_catalog_entry("application", "notepad", {"exe": "notepad.exe"})
    assert "notepad" in service.config.applications

    service.set_catalog_enabled("application", "notepad", False)
    assert "notepad" not in service.config.applications  # disabled = invisible to AppConfig

    service.set_catalog_enabled("application", "notepad", True)
    assert "notepad" in service.config.applications

    assert service.delete_catalog_entry("application", "notepad") is True
    assert "notepad" not in service.config.applications


def test_config_service_command_mutations(tmp_path: Path, yaml_config_dir: Path) -> None:
    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=yaml_config_dir, root_dir=tmp_path
    )
    service.upsert_command("lock_screen", patterns=("lock the screen",))
    assert any(i.name == "lock_screen" for i in service.config.intents)
    assert service.delete_command("lock_screen") is True
    assert not any(i.name == "lock_screen" for i in service.config.intents)


def test_config_service_settings_and_assistant_mutations(
    tmp_path: Path, yaml_config_dir: Path
) -> None:
    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=yaml_config_dir, root_dir=tmp_path
    )
    service.set_assistant_identity({"display_name": "Athena", "wake_words": ["athena"]})
    assert service.config.assistant.display_name == "Athena"

    service.set_settings_section("tts", {"engine": "console", "rate": 220})
    assert service.config.tts.rate == 220


def test_config_service_export_and_import_round_trip(
    tmp_path: Path, yaml_config_dir: Path
) -> None:
    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=yaml_config_dir, root_dir=tmp_path
    )
    service.upsert_catalog_entry("application", "notepad", {"exe": "notepad.exe"})

    export_dir = tmp_path / "backup"
    service.export_to_yaml(export_dir)
    assert (export_dir / "settings.yaml").is_file()
    assert (export_dir / "commands.yaml").is_file()

    fresh_db = tmp_path / "fresh.db"
    fresh = ConfigService(db_path=fresh_db, config_dir=export_dir, root_dir=tmp_path)
    assert "notepad" in fresh.config.applications
    assert "vscode" in fresh.config.applications


def test_config_service_import_replaces_existing_data(
    tmp_path: Path, yaml_config_dir: Path
) -> None:
    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=yaml_config_dir, root_dir=tmp_path
    )
    service.upsert_catalog_entry("application", "temporary", {"exe": "temp.exe"})
    assert "temporary" in service.config.applications

    service.import_from_yaml(yaml_config_dir)  # re-import the original YAML
    assert "temporary" not in service.config.applications
    assert "vscode" in service.config.applications


def test_config_service_rejects_malformed_yaml(tmp_path: Path) -> None:
    directory = tmp_path / "config"
    directory.mkdir()
    (directory / "settings.yaml").write_text("not: a: valid: mapping: -", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        ConfigService(db_path=tmp_path / "x.db", config_dir=directory, root_dir=tmp_path)


def test_config_service_defaults_to_data_directory(
    tmp_path: Path, yaml_config_dir: Path
) -> None:
    service = ConfigService(config_dir=yaml_config_dir, root_dir=tmp_path)
    assert service.db_path == tmp_path / "data" / "friday.db"
    assert service.db_path.is_file()


# ---------------------------------------------------------------------------
# Sqlite-backed history and reminders
# ---------------------------------------------------------------------------


def test_sqlite_command_history(conn: sqlite3.Connection) -> None:
    history = SqliteCommandHistory(conn)
    assert history.last() is None
    history.record(HistoryEntry.create("open vscode", success=True))
    history.record(HistoryEntry.create("git status", success=False, intent="git_status"))

    assert history.last().command == "git status"
    assert [e.command for e in history.recent(5)] == ["git status", "open vscode"]


def test_sqlite_reminder_store_lifecycle(conn: sqlite3.Connection) -> None:
    store = SqliteReminderStore(conn)
    reminder = store.create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0, now=MOMENT
    )
    assert store.all() == (reminder,)
    assert store.due(now=MOMENT) == ()

    from datetime import timedelta

    later = MOMENT + timedelta(hours=1)
    fired = store.mark_fired(reminder.id, now=later)
    assert fired is not None and fired.awaiting_ack
    assert store.pending_acknowledgement() == (fired,)

    acked = store.acknowledge(reminder.id, now=later + timedelta(minutes=1))
    assert acked is not None and not acked.awaiting_ack
    assert store.pending_acknowledgement() == ()

    assert store.find_by_message("water") is not None
    assert store.cancel(reminder.id) is True
    assert store.all() == ()


def test_sqlite_reminder_store_missing_id_is_harmless(conn: sqlite3.Connection) -> None:
    store = SqliteReminderStore(conn)
    assert store.mark_fired("nope") is None
    assert store.acknowledge("nope") is None
    assert store.cancel("nope") is False


def test_config_service_close_is_idempotent(tmp_path: Path, yaml_config_dir: Path) -> None:
    """Shutdown must not fail because the connection was already released."""
    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=yaml_config_dir, root_dir=tmp_path
    )
    service.close()
    service.close()  # must not raise
