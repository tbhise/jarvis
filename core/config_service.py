"""The configuration service: SQLite is the runtime datastore, YAML is not.

``ConfigService`` is the *only* thing that talks to :mod:`db` directly.
Everything else - the assistant, the planner, the dashboard API - reads the
same :class:`~utils.config.AppConfig` it always has, or goes through the
mutation methods here.  On first run (an empty database) it imports whatever
``config/settings.yaml`` and ``config/commands.yaml`` it finds; after that
those files are only touched again for an explicit export or re-import.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import yaml

from core.engines import EngineResolution, resolve_engines
from core.logger import get_logger
from db.connection import DEFAULT_DB_FILENAME, connect
from db.migration import (
    already_migrated,
    engine_defaults_migrated,
    migrate_engine_defaults_v1,
    migrate_from_yaml,
)
from db.repositories import (
    AssistantRepository,
    CatalogRepository,
    CommandsRepository,
    SettingsRepository,
)
from db.schema import create_schema
from utils.config import (
    COMMANDS_FILENAME,
    SETTINGS_FILENAME,
    AppConfig,
    ConfigurationError,
    build_app_config,
    project_root,
    user_data_root,
)

__all__ = ["ConfigService"]

_LOGGER = get_logger(__name__)

#: catalog entity_type -> the commands.yaml section name it round-trips to.
CATALOG_SECTIONS: dict[str, str] = {
    "application": "applications",
    "folder": "folders",
    "website": "websites",
    "drive": "drives",
    "workspace": "workspaces",
    "project": "projects",
}


def _read_yaml_if_present(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigurationError(f"{path.name} is not valid YAML: {exc}") from exc
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigurationError(f"{path.name} must contain a mapping at the top level")
    return raw


class ConfigService:
    """Owns the SQLite connection and the current :class:`AppConfig` snapshot."""

    def __init__(
        self,
        *,
        db_path: Path | None = None,
        config_dir: Path | None = None,
        root_dir: Path | None = None,
    ) -> None:
        self._root_dir = root_dir or project_root()
        self._config_dir = config_dir or (self._root_dir / "config")
        # The database is written to, so it lives under the writable root -
        # the project root from a source checkout, %LOCALAPPDATA%\Friday once
        # installed under Program Files, where the bundle itself is read-only.
        self._db_path = db_path or (
            (root_dir or user_data_root()) / "data" / DEFAULT_DB_FILENAME
        )
        self._conn = connect(self._db_path)
        self._engine_resolutions: tuple[EngineResolution, ...] = ()
        self._ensure_migrated()
        self._ensure_engine_defaults_migrated()
        self._config = self._build()

    # -- lifecycle ------------------------------------------------------

    def _ensure_migrated(self) -> None:
        if already_migrated(self._conn):
            return
        settings_raw = _read_yaml_if_present(self._config_dir / SETTINGS_FILENAME)
        commands_raw = _read_yaml_if_present(self._config_dir / COMMANDS_FILENAME)
        migrate_from_yaml(self._conn, settings_raw, commands_raw)
        _LOGGER.info("Migrated configuration from YAML into %s", self._db_path)

    def _ensure_engine_defaults_migrated(self) -> None:
        """One-time, one-way upgrade onto the v1.0 offline-first defaults.

        Separate from :meth:`_ensure_migrated`: that flag is already set on
        every existing install, so it would never run. This only rewrites a
        section still holding the exact pre-1.0 default (see
        ``db.migration.migrate_engine_defaults_v1``) - a deliberate choice,
        including one already set to the new default, is left alone.
        """
        if engine_defaults_migrated(self._conn):
            return
        changed = migrate_engine_defaults_v1(self._conn)
        if changed:
            _LOGGER.info(
                "Upgraded default engines to the offline stack: %s", ", ".join(changed)
            )

    @property
    def db_path(self) -> Path:
        return self._db_path

    @property
    def config_dir(self) -> Path:
        return self._config_dir

    @property
    def connection(self) -> sqlite3.Connection:
        """Shared by :class:`~core.history.SqliteCommandHistory` and friends."""
        return self._conn

    @property
    def config(self) -> AppConfig:
        return self._config

    def reload(self) -> AppConfig:
        """Rebuild the ``AppConfig`` snapshot from the database.  Called after
        every mutation, and by the tray's "Reload configuration" action."""
        self._config = self._build()
        return self._config

    @property
    def engine_resolutions(self) -> tuple[EngineResolution, ...]:
        """Any engine that was downgraded because its dependency is missing
        on this machine - e.g. Whisper configured but faster-whisper not
        installed. Empty when everything configured is actually running."""
        return self._engine_resolutions

    def _build(self) -> AppConfig:
        settings_raw, commands_raw = self._read_raw()
        built = build_app_config(
            settings_raw, commands_raw, root_dir=self._root_dir, config_dir=self._config_dir
        )
        # Resolved here, once, so every consumer of `.config` - the
        # assistant loop, diagnostics, the dashboard - already sees the one
        # engine that will actually run rather than re-deriving it.
        resolved, self._engine_resolutions = resolve_engines(built)
        return resolved

    # -- reconstructing YAML-shaped mappings from SQLite -----------------

    def _read_raw(self) -> tuple[dict[str, Any], dict[str, Any]]:
        settings_repo = SettingsRepository(self._conn)
        sections = dict(settings_repo.all_sections())
        project_discovery = sections.pop("project_discovery", {})
        defaults = sections.pop("defaults", {})
        normalization = sections.pop("normalization", {})

        settings_raw: dict[str, Any] = dict(sections)
        settings_raw["assistant"] = AssistantRepository(self._conn).get()

        catalog = CatalogRepository(self._conn)
        commands_raw: dict[str, Any] = {
            section: self._catalog_section(catalog, entity_type)
            for entity_type, section in CATALOG_SECTIONS.items()
        }
        commands_raw["projects_root"] = project_discovery.get("projects_root")
        commands_raw["projects_ignore"] = project_discovery.get("projects_ignore")
        commands_raw["projects_default_app"] = project_discovery.get("projects_default_app")
        commands_raw["defaults"] = defaults
        commands_raw["normalization"] = normalization
        commands_raw["intents"] = self._intents_list()
        return settings_raw, commands_raw

    @staticmethod
    def _catalog_section(catalog: CatalogRepository, entity_type: str) -> dict[str, Any]:
        section: dict[str, Any] = {}
        for key, entry in catalog.list(entity_type).items():
            if not entry.get("enabled", True):
                continue
            section[key] = {k: v for k, v in entry.items() if k != "enabled"}
        return section

    def _intents_list(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for name, data in CommandsRepository(self._conn).list().items():
            if not data.get("enabled", True):
                continue
            entry: dict[str, Any] = {
                "name": name,
                "patterns": list(data["patterns"]),
                "description": data["description"],
                "defaults": data["defaults"],
            }
            if data.get("type"):
                entry["type"] = data["type"]
            items.append(entry)
        return items

    # -- catalog mutations (applications/folders/projects/websites/... ---

    def list_catalog(self, entity_type: str) -> dict[str, dict[str, Any]]:
        return CatalogRepository(self._conn).list(entity_type)

    def get_catalog_entry(self, entity_type: str, key: str) -> dict[str, Any] | None:
        return CatalogRepository(self._conn).get(entity_type, key)

    def upsert_catalog_entry(
        self,
        entity_type: str,
        key: str,
        data: dict[str, Any],
        *,
        aliases: tuple[str, ...] = (),
        enabled: bool = True,
    ) -> None:
        CatalogRepository(self._conn).upsert(
            entity_type, key, data, aliases=aliases, enabled=enabled
        )
        self.reload()

    def delete_catalog_entry(self, entity_type: str, key: str) -> bool:
        removed = CatalogRepository(self._conn).delete(entity_type, key)
        self.reload()
        return removed

    def set_catalog_enabled(self, entity_type: str, key: str, enabled: bool) -> bool:
        changed = CatalogRepository(self._conn).set_enabled(entity_type, key, enabled)
        self.reload()
        return changed

    # -- commands (custom intents) ---------------------------------------

    def list_commands(self) -> dict[str, dict[str, Any]]:
        return CommandsRepository(self._conn).list()

    def upsert_command(
        self,
        name: str,
        *,
        patterns: tuple[str, ...],
        description: str = "",
        defaults: dict[str, str] | None = None,
        type: str | None = None,
        enabled: bool = True,
    ) -> None:
        CommandsRepository(self._conn).upsert(
            name,
            patterns=patterns,
            description=description,
            defaults=defaults,
            type=type,
            enabled=enabled,
        )
        self.reload()

    def delete_command(self, name: str) -> bool:
        removed = CommandsRepository(self._conn).delete(name)
        self.reload()
        return removed

    # -- settings / assistant ---------------------------------------------

    def get_settings_section(self, section: str) -> dict[str, Any]:
        return SettingsRepository(self._conn).get(section)

    def set_settings_section(self, section: str, data: dict[str, Any]) -> None:
        SettingsRepository(self._conn).set(section, data)
        self.reload()

    def get_assistant_identity(self) -> dict[str, Any]:
        return AssistantRepository(self._conn).get()

    def set_assistant_identity(self, data: dict[str, Any]) -> None:
        AssistantRepository(self._conn).set(data)
        self.reload()

    # -- backup: YAML export / import --------------------------------------

    def export_to_yaml(self, target_dir: Path) -> None:
        """Write the current configuration out as ``settings.yaml`` / ``commands.yaml``."""
        settings_raw, commands_raw = self._read_raw()
        target_dir.mkdir(parents=True, exist_ok=True)
        (target_dir / SETTINGS_FILENAME).write_text(
            yaml.safe_dump(settings_raw, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
        (target_dir / COMMANDS_FILENAME).write_text(
            yaml.safe_dump(commands_raw, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )

    def import_from_yaml(self, source_dir: Path) -> None:
        """Replace the database contents with what is in *source_dir*'s YAML."""
        settings_raw = _read_yaml_if_present(source_dir / SETTINGS_FILENAME)
        commands_raw = _read_yaml_if_present(source_dir / COMMANDS_FILENAME)
        self._clear_all()
        migrate_from_yaml(self._conn, settings_raw, commands_raw)
        self.reload()

    # -- lifecycle -----------------------------------------------------------

    def close(self) -> None:
        """Commit anything outstanding and release the SQLite connection.

        Idempotent and never raises: this runs during shutdown, where a
        second call (or a connection another thread already closed) must not
        become the reason the process fails to exit.
        """
        try:
            self._conn.commit()
            self._conn.close()
        except sqlite3.Error:
            _LOGGER.debug("Database was already closed", exc_info=True)

    def _clear_all(self) -> None:
        # Table names are hardcoded, not user input; identifiers cannot be
        # bound as SQL parameters, hence the f-string over a fixed tuple.
        for table in (
            "settings",
            "assistant",
            "catalog_entries",
            "aliases",
            "commands",
            "db_meta",
        ):
            self._conn.execute(f"DELETE FROM {table}")  # noqa: S608
        create_schema(self._conn)
        self._conn.commit()
