"""One-time import: YAML (``settings.yaml`` / ``commands.yaml``) -> SQLite.

Runs once, the first time the database is opened with nothing in it yet.
After that SQLite is the source of truth; YAML is only touched again for an
explicit export/backup or a deliberate re-import.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from typing import Any

from db.repositories import (
    AssistantRepository,
    CatalogRepository,
    CommandsRepository,
    SettingsRepository,
)

_MIGRATED_KEY = "migrated_from_yaml"
_ENGINE_DEFAULTS_KEY = "engine_defaults_migrated_v1"

#: settings.yaml sections stored verbatim as one JSON blob each.
_SETTINGS_SECTIONS = (
    "speech",
    "tts",
    "wake_word",
    "logging",
    "security",
    "execution",
    "workspace",
    "sounds",
    "feedback",
    "windows",
    "reminders",
    "ollama",
    "learning",
)

#: commands.yaml catalogue sections -> (entity_type, shorthand key).
#: The shorthand key is what a bare scalar value (``site: https://...``)
#: expands to, matching the loaders in ``utils/config.py``.
_CATALOG_SECTIONS = (
    ("applications", "application", "exe"),
    ("folders", "folder", "path"),
    ("websites", "website", "url"),
    ("drives", "drive", "path"),
)


def already_migrated(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT value FROM db_meta WHERE key = ?", (_MIGRATED_KEY,)
    ).fetchone()
    return row is not None


def mark_migrated(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO db_meta (key, value) VALUES (?, '1')", (_MIGRATED_KEY,)
    )
    conn.commit()


def engine_defaults_migrated(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT value FROM db_meta WHERE key = ?", (_ENGINE_DEFAULTS_KEY,)
    ).fetchone()
    return row is not None


def migrate_engine_defaults_v1(conn: sqlite3.Connection) -> tuple[str, ...]:
    """Move an *untouched* pre-1.0 install onto the v1.0 defaults - Piper
    and openWakeWord.

    Speech-to-text is deliberately not migrated: Google (via
    SpeechRecognition) is the default recogniser, and Whisper is the
    documented alternative plus the automatic fallback when Google cannot be
    reached - so there is nothing to move an existing install onto.

    One-time and conservative: a section is only upgraded when it still
    holds exactly what every install shipped with before this version -
    ``speech.recognizer`` included, since a custom offline recogniser
    (sphinx, a different whisper build) is exactly the kind of deliberate
    choice this must not overwrite. Anything else about the section (device
    index, energy threshold, ...) is left untouched either way.

    Safe to apply optimistically: a section moved to an engine whose
    dependency is not actually installed here (Piper with no binary yet,
    say) is caught at runtime by ``core.engines.resolve_engines`` and simply
    keeps working on the old engine until the new one is set up.

    Returns the dotted names of whatever changed, for the caller to log.
    """
    repo = SettingsRepository(conn)
    changed: list[str] = []

    tts = repo.get("tts")
    if tts.get("engine") == "pyttsx3":
        repo.set("tts", {**tts, "engine": "piper"})
        changed.append("tts.engine")

    wake_word = repo.get("wake_word")
    if wake_word.get("engine") == "text":
        repo.set("wake_word", {**wake_word, "engine": "openwakeword"})
        changed.append("wake_word.engine")

    conn.execute(
        "INSERT OR REPLACE INTO db_meta (key, value) VALUES (?, '1')",
        (_ENGINE_DEFAULTS_KEY,),
    )
    conn.commit()
    return tuple(changed)


def migrate_from_yaml(
    conn: sqlite3.Connection,
    settings_raw: Mapping[str, Any],
    commands_raw: Mapping[str, Any],
) -> None:
    """Populate every table from parsed YAML.  Safe to call on an empty DB only."""
    _migrate_settings(conn, settings_raw)
    _migrate_assistant(conn, settings_raw)
    _migrate_catalog(conn, commands_raw)
    _migrate_projects(conn, commands_raw)
    _migrate_workspaces(conn, commands_raw)
    _migrate_project_discovery(conn, commands_raw)
    _migrate_scalar_section(conn, commands_raw, "defaults")
    _migrate_scalar_section(conn, commands_raw, "normalization")
    _migrate_intents(conn, commands_raw)
    mark_migrated(conn)


def _migrate_settings(conn: sqlite3.Connection, settings_raw: Mapping[str, Any]) -> None:
    repo = SettingsRepository(conn)
    for section in _SETTINGS_SECTIONS:
        value = settings_raw.get(section)
        if isinstance(value, dict):
            repo.set(section, value)


def _migrate_assistant(conn: sqlite3.Connection, settings_raw: Mapping[str, Any]) -> None:
    value = settings_raw.get("assistant")
    if isinstance(value, dict):
        AssistantRepository(conn).set(value)


def _migrate_catalog(conn: sqlite3.Connection, commands_raw: Mapping[str, Any]) -> None:
    repo = CatalogRepository(conn)
    for section_name, entity_type, shorthand_key in _CATALOG_SECTIONS:
        section = commands_raw.get(section_name)
        if not isinstance(section, dict):
            continue
        for key, value in section.items():
            entry = value if isinstance(value, dict) else {shorthand_key: value}
            aliases = tuple(str(a) for a in entry.get("aliases", ()) or ())
            data = {k: v for k, v in entry.items() if k != "aliases"}
            repo.upsert(entity_type, str(key), data, aliases=aliases)


def _migrate_projects(conn: sqlite3.Connection, commands_raw: Mapping[str, Any]) -> None:
    """Only *declared* projects - discovery runs live against the filesystem."""
    section = commands_raw.get("projects")
    if not isinstance(section, dict):
        return
    repo = CatalogRepository(conn)
    for key, value in section.items():
        if not isinstance(value, dict):
            continue
        aliases = tuple(str(a) for a in value.get("aliases", ()) or ())
        data = {k: v for k, v in value.items() if k != "aliases"}
        repo.upsert("project", str(key), data, aliases=aliases)


def _migrate_workspaces(conn: sqlite3.Connection, commands_raw: Mapping[str, Any]) -> None:
    repo = CatalogRepository(conn)
    for section_name in ("workspaces", "routines"):
        section = commands_raw.get(section_name)
        if not isinstance(section, dict):
            continue
        for key, value in section.items():
            if isinstance(value, (list, tuple)):
                repo.upsert("workspace", str(key), {"projects": list(value)}, aliases=())
                continue
            if not isinstance(value, dict):
                continue
            aliases = tuple(str(a) for a in value.get("aliases", ()) or ())
            data = {k: v for k, v in value.items() if k != "aliases"}
            repo.upsert("workspace", str(key), data, aliases=aliases)


def _migrate_project_discovery(
    conn: sqlite3.Connection, commands_raw: Mapping[str, Any]
) -> None:
    data = {
        "projects_root": commands_raw.get("projects_root"),
        "projects_ignore": commands_raw.get("projects_ignore"),
        "projects_default_app": commands_raw.get("projects_default_app"),
    }
    SettingsRepository(conn).set("project_discovery", data)


def _migrate_scalar_section(
    conn: sqlite3.Connection, commands_raw: Mapping[str, Any], section: str
) -> None:
    value = commands_raw.get(section)
    if isinstance(value, dict):
        SettingsRepository(conn).set(section, value)


def _migrate_intents(conn: sqlite3.Connection, commands_raw: Mapping[str, Any]) -> None:
    section = commands_raw.get("intents")
    if not isinstance(section, list):
        return
    repo = CommandsRepository(conn)
    for item in section:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        patterns = item.get("patterns") or []
        repo.upsert(
            str(item["name"]),
            patterns=tuple(str(p) for p in patterns),
            description=str(item.get("description", "") or ""),
            defaults={str(k): str(v) for k, v in (item.get("defaults") or {}).items()},
            type=item.get("type"),
        )
