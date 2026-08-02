"""Startup configuration validation.

``utils.config`` already rejects anything structurally wrong (bad YAML, missing
required keys, wrong types).  This module catches the problems that are only
visible once the whole configuration is in view, or once the filesystem is
consulted:

* two entries claiming the same spoken alias - the assistant would silently
  route to whichever came first;
* a workspace group naming a project that does not exist;
* a browser URL that the security policy would reject at runtime;
* a project path or executable that is not actually on this machine.

The distinction that matters is **error** versus **warning**:

*Errors* mean a command is guaranteed to misbehave, so startup stops with a
friendly message.  *Warnings* mean something may not work yet - a project
folder you have not cloned, an application you have not installed - and are
reported once before carrying on.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from core.logger import get_logger
from utils.config import AppConfig
from utils.helpers import normalize_text

__all__ = ["Issue", "ValidationReport", "validate_config"]

_LOGGER = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Issue:
    """One problem found in the configuration."""

    location: str
    message: str
    hint: str = ""

    def render(self) -> str:
        text = f"{self.location}: {self.message}"
        return f"{text}\n      -> {self.hint}" if self.hint else text


@dataclass(frozen=True, slots=True)
class ValidationReport:
    """The result of validating a configuration."""

    errors: tuple[Issue, ...] = ()
    warnings: tuple[Issue, ...] = ()

    @property
    def ok(self) -> bool:
        """True when nothing will misbehave (warnings are acceptable)."""
        return not self.errors

    def __bool__(self) -> bool:
        return self.ok

    def render(self) -> str:
        """A friendly, copy-pasteable summary - never a stack trace."""
        lines: list[str] = []
        if self.errors:
            lines.append("Configuration errors (these must be fixed):")
            lines.extend(f"  x  {issue.render()}" for issue in self.errors)
        if self.warnings:
            if lines:
                lines.append("")
            lines.append("Configuration warnings (the assistant will still start):")
            lines.extend(f"  !  {issue.render()}" for issue in self.warnings)
        return "\n".join(lines)

    def log(self) -> None:
        for issue in self.errors:
            _LOGGER.error("Config error - %s: %s", issue.location, issue.message)
        for issue in self.warnings:
            _LOGGER.warning("Config warning - %s: %s", issue.location, issue.message)


@dataclass(slots=True)
class _Collector:
    errors: list[Issue] = field(default_factory=list)
    warnings: list[Issue] = field(default_factory=list)

    def error(self, location: str, message: str, hint: str = "") -> None:
        self.errors.append(Issue(location, message, hint))

    def warn(self, location: str, message: str, hint: str = "") -> None:
        self.warnings.append(Issue(location, message, hint))


def validate_config(
    config: AppConfig, *, check_filesystem: bool = True
) -> ValidationReport:
    """Inspect *config* and report everything questionable about it.

    Args:
        config: The already-parsed configuration.
        check_filesystem: Whether to touch the disk (folder existence,
            executable lookup).  Tests turn it off for speed and determinism.
    """
    collector = _Collector()

    _check_duplicate_aliases(config, collector)
    _check_websites(config, collector)
    _check_drives(config, collector, check_filesystem=check_filesystem)
    _check_projects(config, collector, check_filesystem=check_filesystem)
    _check_folders(config, collector, check_filesystem=check_filesystem)
    _check_applications(config, collector, check_filesystem=check_filesystem)
    _check_workspaces(config, collector)
    _check_defaults(config, collector)
    _check_intents(config, collector)
    _check_security(config, collector)

    return ValidationReport(
        errors=tuple(collector.errors), warnings=tuple(collector.warnings)
    )


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------


def _spoken_names(name: str, aliases: tuple[str, ...]) -> list[str]:
    return [normalize_text(item) for item in (name, *aliases) if normalize_text(item)]


def _check_duplicate_aliases(config: AppConfig, collector: _Collector) -> None:
    """Two things answering to one name is always a bug.

    Lookup order is applications, then projects, then folders, so a duplicate
    means one of them becomes unreachable by voice.
    """
    owners: dict[str, str] = {}
    # Listed in the resolver's search order, so the message names the entry
    # that would actually win.
    groups = (
        ("websites", config.websites),
        ("applications", config.applications),
        ("projects", config.projects),
        ("folders", config.folders),
        ("drives", config.drives),
        ("workspaces", config.routines),
    )

    for section, entries in groups:
        for key, entry in entries.items():
            for spoken in _spoken_names(key, getattr(entry, "aliases", ())):
                location = f"commands.yaml:{section}.{key}"
                previous = owners.get(spoken)
                if previous is not None and previous != location:
                    collector.error(
                        location,
                        f"the name {spoken!r} is already used by {previous}",
                        "Rename one of them, or the assistant will only ever reach the first.",
                    )
                    continue
                owners[spoken] = location


def _check_websites(config: AppConfig, collector: _Collector) -> None:
    """A website that cannot be opened is worth catching before it is spoken."""
    for name, website in config.websites.items():
        location = f"commands.yaml:websites.{name}"
        _check_url(config, collector, location, website.url, label="url")

        if website.search_url is None:
            continue
        if "{query}" not in website.search_url:
            collector.error(
                location,
                "search_url has no {query} placeholder, so it cannot search",
                'Example: "https://www.google.com/search?q={query}".',
            )
        else:
            _check_url(
                config,
                collector,
                location,
                website.search_url.replace("{query}", "x"),
                label="search_url",
            )


def _check_drives(
    config: AppConfig, collector: _Collector, *, check_filesystem: bool
) -> None:
    """A drive that is not mounted is a warning, not an error - it may come back."""
    if not check_filesystem:
        return
    for name, drive in config.drives.items():
        if not drive.path.exists():
            collector.warn(
                f"commands.yaml:drives.{name}",
                f"path does not exist: {drive.path}",
                "Remove the entry, or plug the drive in.",
            )


def _check_projects(
    config: AppConfig, collector: _Collector, *, check_filesystem: bool
) -> None:
    for name, project in config.projects.items():
        location = f"commands.yaml:projects.{name}"

        if check_filesystem and not project.discovered and not project.path.exists():
            collector.warn(
                location,
                f"path does not exist: {project.path}",
                "Create it, or update the path.",
            )
        elif check_filesystem and not project.path.is_dir():
            collector.error(location, f"path is not a folder: {project.path}")

        if project.browser:
            _check_url(config, collector, location, project.browser)

        if project.port is not None and not 1 <= project.port <= 65535:
            collector.error(
                location, f"port {project.port} is out of range", "Use 1-65535."
            )

        if project.default_app and project.default_app not in config.applications:
            collector.error(
                location,
                f"default_app {project.default_app!r} is not a configured application",
            )

        if project.start and not _command_allowed(config, project.start):
            collector.error(
                location,
                f"start command {project.start!r} is not permitted",
                "Add its executable to security.allowed_commands in settings.yaml.",
            )

        if project.test_command and not _command_allowed(config, project.test_command):
            collector.error(
                location,
                f"test command {project.test_command!r} is not permitted",
                "Add its executable to security.allowed_commands in settings.yaml.",
            )


def _check_folders(
    config: AppConfig, collector: _Collector, *, check_filesystem: bool
) -> None:
    if not check_filesystem:
        return
    for name, folder in config.folders.items():
        if not folder.path.exists():
            collector.warn(
                f"commands.yaml:folders.{name}",
                f"path does not exist: {folder.path}",
            )


def _check_applications(
    config: AppConfig, collector: _Collector, *, check_filesystem: bool
) -> None:
    if not check_filesystem:
        return
    for name, application in config.applications.items():
        if _find_executable(application.executable, application.search_paths):
            continue
        collector.warn(
            f"commands.yaml:applications.{name}",
            f"executable not found: {application.executable}",
            "Add its folder to search_paths, or use an absolute path.",
        )


def _find_executable(executable: str, search_paths: tuple[Path, ...]) -> bool:
    candidate = Path(executable)
    if candidate.is_absolute():
        return candidate.exists()
    if shutil.which(executable) or shutil.which(candidate.stem):
        return True
    return any((root / executable).exists() for root in search_paths)


def _check_workspaces(config: AppConfig, collector: _Collector) -> None:
    """A group naming something that does not exist fails only when spoken."""
    for name, routine in config.routines.items():
        location = f"commands.yaml:workspaces.{name}"

        if not (routine.projects or routine.applications or routine.folders):
            collector.warn(location, "group is empty, so it will do nothing")

        for project in routine.projects:
            if project not in config.projects:
                collector.error(
                    location,
                    f"unknown project {project!r}",
                    f"Known projects: {', '.join(sorted(config.projects)) or '(none)'}",
                )
        for application in routine.applications:
            if application not in config.applications:
                collector.error(
                    location,
                    f"unknown application {application!r}",
                    f"Known applications: {', '.join(sorted(config.applications)) or '(none)'}",
                )
        for folder in routine.folders:
            if folder not in config.folders:
                collector.error(location, f"unknown folder {folder!r}")


def _check_defaults(config: AppConfig, collector: _Collector) -> None:
    default = config.defaults.project
    if default and default not in config.projects:
        collector.error(
            "commands.yaml:defaults.project",
            f"unknown project {default!r}",
            "This is used when a command omits its target.",
        )

    editor = config.workspace.editor
    if editor and editor not in config.applications:
        collector.error(
            "settings.yaml:workspace.editor",
            f"unknown application {editor!r}",
            "It must match a key under applications in commands.yaml.",
        )


def _check_intents(config: AppConfig, collector: _Collector) -> None:
    if not config.intents:
        collector.warn(
            "commands.yaml:intents",
            "no intents configured, so no spoken command will be understood",
        )
    seen: dict[str, str] = {}
    for definition in config.intents:
        for pattern in definition.patterns:
            normalized = normalize_text(pattern)
            owner = seen.get(normalized)
            if owner is not None and owner != definition.name:
                collector.warn(
                    f"commands.yaml:intents.{definition.name}",
                    f"pattern {pattern!r} is also used by intent {owner!r}",
                    "The more specific intent wins; the other will never match.",
                )
            seen[normalized] = definition.name


def _check_security(config: AppConfig, collector: _Collector) -> None:
    if config.security.allow_unlisted_commands:
        collector.warn(
            "settings.yaml:security.allow_unlisted_commands",
            "any command may run - the executable allow list is bypassed",
            "Set it back to false unless you are debugging.",
        )
    if not config.security.allowed_path_roots:
        collector.warn(
            "settings.yaml:security.allowed_path_roots",
            "empty, so folders anywhere on disk may be opened",
        )


def _check_url(
    config: AppConfig,
    collector: _Collector,
    location: str,
    url: str,
    *,
    label: str = "browser",
) -> None:
    candidate = url if "://" in url else f"http://{url}"
    parsed = urlparse(candidate)
    allowed = {scheme.lower() for scheme in config.security.allowed_url_schemes}

    if parsed.scheme.lower() not in allowed:
        collector.error(
            location,
            f"{label} URL uses the {parsed.scheme!r} scheme, which is not allowed",
            f"Allowed schemes: {', '.join(sorted(allowed))}.",
        )
    elif not parsed.netloc:
        collector.error(location, f"{label} URL is malformed: {url}")


def _command_allowed(config: AppConfig, command: str) -> bool:
    """Cheap pre-flight of the rule the executor enforces at runtime."""
    executable = command.strip().split()[0] if command.strip() else ""
    return bool(executable) and config.security.is_command_allowed(executable)
