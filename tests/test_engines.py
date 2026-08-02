"""Tests for runtime engine resolution (core/engines.py) and the v1.0
default-engine migration (db/migration.py).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from core.config_service import ConfigService
from core.engines import resolve_engines
from db.connection import connect
from db.migration import engine_defaults_migrated, migrate_engine_defaults_v1
from db.repositories import SettingsRepository
from utils.config import AppConfig, load_config

# ---------------------------------------------------------------------------
# resolve_engines - downgrades only what is actually unavailable
# ---------------------------------------------------------------------------


#: tts/wake_word pinned to engines resolution never touches, so a speech-only
#: test does not also trip over the (also-new-default) piper/openwakeword.
#: wake_word uses "always_on" rather than "text" so it also does not trip the
#: pre-1.0 migration path (db.migration.migrate_engine_defaults_v1), which
#: only upgrades a section still holding the *old* shipped default.
_ISOLATE_SPEECH = (
    "speech:\n  engine: whisper\ntts:\n  engine: console\nwake_word:\n  engine: always_on\n"
)


def test_whisper_falls_back_to_speech_recognition_when_unavailable(
    config_dir: Path, workspace_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (config_dir / "settings.yaml").write_text(_ISOLATE_SPEECH, encoding="utf-8")
    loaded = load_config(config_dir, root_dir=workspace_root)
    monkeypatch.setattr("core.engines._whisper_available", lambda: False)

    resolved, resolutions = resolve_engines(loaded)

    assert resolved.speech.engine == "speech_recognition"
    assert len(resolutions) == 1
    assert resolutions[0].setting == "speech.engine"
    assert resolutions[0].requested == "whisper"


def test_whisper_is_kept_when_available(
    config_dir: Path, workspace_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (config_dir / "settings.yaml").write_text(_ISOLATE_SPEECH, encoding="utf-8")
    loaded = load_config(config_dir, root_dir=workspace_root)
    monkeypatch.setattr("core.engines._whisper_available", lambda: True)

    resolved, resolutions = resolve_engines(loaded)

    assert resolved.speech.engine == "whisper"
    assert resolutions == ()
    assert resolved is loaded  # unchanged config is returned by identity


def test_piper_falls_back_to_pyttsx3_with_no_model_configured(
    config: AppConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataclasses import replace

    piper_config = replace(config, tts=replace(config.tts, engine="piper"))

    resolved, resolutions = resolve_engines(piper_config)

    assert resolved.tts.engine == "pyttsx3"
    assert resolutions[0].setting == "tts.engine"


def test_piper_is_kept_when_the_executable_and_model_exist(
    config: AppConfig, tmp_path: Path
) -> None:
    from dataclasses import replace

    model = tmp_path / "voice.onnx"
    model.write_bytes(b"")
    executable = tmp_path / "piper.exe"
    executable.write_bytes(b"")
    piper_config = replace(
        config,
        tts=replace(
            config.tts,
            engine="piper",
            piper=replace(config.tts.piper, executable=str(executable), model=str(model)),
        ),
    )

    resolved, resolutions = resolve_engines(piper_config)

    assert resolved.tts.engine == "piper"
    assert resolutions == ()


def test_openwakeword_falls_back_to_text_when_unavailable(
    config: AppConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataclasses import replace

    monkeypatch.setattr("core.engines._openwakeword_available", lambda: False)
    ow_config = replace(config, wake_word=replace(config.wake_word, engine="openwakeword"))

    resolved, resolutions = resolve_engines(ow_config)

    assert resolved.wake_word.engine == "text"
    assert resolutions[0].setting == "wake_word.engine"


def test_console_and_text_engines_are_never_touched(config: AppConfig) -> None:
    """The hermetic test config already uses console/text - resolution must
    be a pure no-op for engines it does not know how to downgrade."""
    resolved, resolutions = resolve_engines(config)
    assert resolved is config
    assert resolutions == ()


def test_only_one_speech_engine_is_ever_active(
    config_dir: Path, workspace_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever was configured, resolution always leaves exactly one engine
    name behind - never a partial or ambiguous state."""
    (config_dir / "settings.yaml").write_text(
        "speech:\n  engine: whisper\n", encoding="utf-8"
    )
    loaded = load_config(config_dir, root_dir=workspace_root)
    monkeypatch.setattr("core.engines._whisper_available", lambda: False)

    resolved, _ = resolve_engines(loaded)

    assert resolved.speech.engine in ("whisper", "speech_recognition", "console")
    assert isinstance(resolved.speech.engine, str)


# ---------------------------------------------------------------------------
# ConfigService wires resolution into `.config` automatically
# ---------------------------------------------------------------------------


def test_config_service_config_is_already_resolved(
    tmp_path: Path, config_dir: Path, workspace_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (config_dir / "settings.yaml").write_text(_ISOLATE_SPEECH, encoding="utf-8")
    monkeypatch.setattr("core.engines._whisper_available", lambda: False)

    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=config_dir, root_dir=workspace_root
    )

    # Diagnostics, /api/home and the dashboard all read `.config` - this is
    # what makes them report the engine actually running with no changes of
    # their own.
    assert service.config.speech.engine == "speech_recognition"
    assert len(service.engine_resolutions) == 1


def test_config_service_reload_re_resolves(
    tmp_path: Path, config_dir: Path, workspace_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=config_dir, root_dir=workspace_root
    )
    assert service.config.speech.engine == "console"  # the hermetic default

    SettingsRepository(service.connection).set("speech", {"engine": "whisper"})
    monkeypatch.setattr("core.engines._whisper_available", lambda: False)

    service.reload()

    assert service.config.speech.engine == "speech_recognition"


# ---------------------------------------------------------------------------
# db.migration - moving an untouched pre-1.0 install onto the new defaults
# ---------------------------------------------------------------------------


@pytest.fixture
def conn(tmp_path: Path) -> sqlite3.Connection:
    return connect(tmp_path / "test.db")


def test_untouched_pre_1_0_install_is_upgraded(conn: sqlite3.Connection) -> None:
    repo = SettingsRepository(conn)
    repo.set("speech", {"engine": "speech_recognition", "recognizer": "google"})
    repo.set("tts", {"engine": "pyttsx3", "rate": 185})
    repo.set("wake_word", {"engine": "text"})

    changed = migrate_engine_defaults_v1(conn)

    assert set(changed) == {"tts.engine", "wake_word.engine"}
    # Speech is deliberately left alone: Google is the default recogniser and
    # Whisper is the opt-in alternative, so there is nothing to move onto.
    assert repo.get("speech")["engine"] == "speech_recognition"
    assert repo.get("tts")["engine"] == "piper"
    assert repo.get("tts")["rate"] == 185  # untouched fields survive
    assert repo.get("wake_word")["engine"] == "openwakeword"
    assert engine_defaults_migrated(conn) is True


def test_a_deliberately_chosen_recognizer_is_left_alone(conn: sqlite3.Connection) -> None:
    """speech_recognition + sphinx is a real choice, not the shipped default -
    upgrading past it would silently discard what the user picked."""
    repo = SettingsRepository(conn)
    repo.set("speech", {"engine": "speech_recognition", "recognizer": "sphinx"})

    changed = migrate_engine_defaults_v1(conn)

    assert "speech.engine" not in changed
    assert repo.get("speech")["engine"] == "speech_recognition"


def test_an_already_customized_engine_is_left_alone(conn: sqlite3.Connection) -> None:
    repo = SettingsRepository(conn)
    repo.set("speech", {"engine": "console"})
    repo.set("tts", {"engine": "console"})
    repo.set("wake_word", {"engine": "always_on"})

    changed = migrate_engine_defaults_v1(conn)

    assert changed == ()
    assert repo.get("speech")["engine"] == "console"
    assert repo.get("tts")["engine"] == "console"
    assert repo.get("wake_word")["engine"] == "always_on"


def test_migration_runs_exactly_once(conn: sqlite3.Connection) -> None:
    SettingsRepository(conn).set("speech", {"engine": "speech_recognition"})
    migrate_engine_defaults_v1(conn)

    # Simulate a deliberate downgrade back to the old default afterwards -
    # a second run must not re-upgrade it.
    SettingsRepository(conn).set("speech", {"engine": "speech_recognition"})
    assert engine_defaults_migrated(conn) is True


def test_config_service_applies_the_migration_once_on_an_existing_database(
    tmp_path: Path, config_dir: Path, workspace_root: Path
) -> None:
    db_path = tmp_path / "friday.db"
    first = ConfigService(db_path=db_path, config_dir=config_dir, root_dir=workspace_root)
    # Simulate a pre-1.0 database: migrated from YAML, but never through the
    # engine-defaults step (as every real install predates it).
    from db.migration import _ENGINE_DEFAULTS_KEY

    first.connection.execute("DELETE FROM db_meta WHERE key = ?", (_ENGINE_DEFAULTS_KEY,))
    SettingsRepository(first.connection).set("speech", {"engine": "speech_recognition"})
    SettingsRepository(first.connection).set("tts", {"engine": "pyttsx3"})
    SettingsRepository(first.connection).set("wake_word", {"engine": "text"})
    first.connection.commit()

    reopened = ConfigService(
        db_path=db_path, config_dir=config_dir, root_dir=workspace_root
    )

    assert (
        SettingsRepository(reopened.connection).get("speech")["engine"]
        == "speech_recognition"
    )
    assert SettingsRepository(reopened.connection).get("tts")["engine"] == "piper"
    assert (
        SettingsRepository(reopened.connection).get("wake_word")["engine"] == "openwakeword"
    )
