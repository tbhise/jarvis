"""Typed configuration loading.

Everything Jarvis knows about *this* machine lives in ``config/*.yaml``:
project paths, executables, spoken phrases, security policy and engine
selection.  This module turns that YAML into frozen dataclasses so that the
rest of the code never touches a raw dictionary and never guesses a path.

Layout::

    config/settings.yaml   engines, logging, security, execution policy
    config/commands.yaml   applications, folders, projects, intent patterns

Loading is strict: an unknown engine name or a malformed section raises
:class:`ConfigurationError` at startup rather than halfway through a command.
"""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from core.models import ConfigurationError, IntentType
from utils.helpers import best_match, expand_path, unique

__all__ = [
    "DEFAULT_ASSISTANT_NAME",
    "AppConfig",
    "ApplicationConfig",
    "AssistantSettings",
    "DefaultsConfig",
    "DriveConfig",
    "ExecutionSettings",
    "FolderConfig",
    "IntentDefinition",
    "LoggingSettings",
    "NormalizationConfig",
    "OllamaSettings",
    "PiperSettings",
    "ProjectConfig",
    "ReminderSettings",
    "RewriteRuleConfig",
    "RoutineConfig",
    "SecuritySettings",
    "SoundSettings",
    "SpeechSettings",
    "TextToSpeechSettings",
    "WakeWordSettings",
    "WebsiteConfig",
    "WhisperSettings",
    "WindowsSettings",
    "WorkspaceSettings",
    "alias_index",
    "build_app_config",
    "discover_projects",
    "load_config",
    "project_root",
    "user_data_root",
]

_LOGGER = logging.getLogger("jarvis.config")

SETTINGS_FILENAME = "settings.yaml"
COMMANDS_FILENAME = "commands.yaml"


def _titled(name: str) -> str:
    """A readable default display name: ``vs_code`` -> ``Vs Code``.

    Good enough for most entries; set ``display:`` when the real name has
    unusual casing ("VS Code", "YouTube").
    """
    return name.replace("_", " ").replace("-", " ").title()


def alias_index(entries: Mapping[str, Any]) -> dict[str, str]:
    """Build ``{alias: canonical_key}`` for a catalogue section.

    Every entry answers to its own key, to that key with underscores spoken as
    spaces, and to each of its configured aliases.
    """
    index: dict[str, str] = {}
    for key, entry in entries.items():
        index[key] = key
        index[key.replace("_", " ")] = key
        for alias in getattr(entry, "aliases", ()):
            index[alias] = key
    return index


def project_root() -> Path:
    """Absolute path of the Jarvis installation.

    Derived from this file's location, never hardcoded, so the project can be
    cloned anywhere.  When frozen by PyInstaller this is the bundle directory,
    which holds the *read-only* payload: config templates, the built dashboard,
    models and voices.
    """
    return Path(__file__).resolve().parents[1]


def user_data_root() -> Path:
    """Where the assistant may actually write: database, logs.

    Running from a source checkout this is the project root, so a developer's
    ``data/`` and ``logs/`` stay exactly where they have always been.

    Installed under ``C:\\Program Files`` the bundle directory is read-only, so
    writable state moves to ``%LOCALAPPDATA%\\Friday`` instead - otherwise the
    first launch after a real install fails trying to create its database.
    """
    if not getattr(sys, "frozen", False):
        return project_root()

    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if base:
        return Path(base) / "Friday"
    return Path.home() / ".friday"  # pragma: no cover - Windows always sets one


# ---------------------------------------------------------------------------
# YAML access helpers
# ---------------------------------------------------------------------------


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ConfigurationError(f"Configuration file not found: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigurationError(f"{path.name} is not valid YAML: {exc}") from exc
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigurationError(f"{path.name} must contain a mapping at the top level")
    return raw


def _section(data: Mapping[str, Any], key: str, *, origin: str) -> dict[str, Any]:
    value = data.get(key, {})
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigurationError(f"{origin}: section '{key}' must be a mapping")
    return value


def _str(data: Mapping[str, Any], key: str, default: str, *, origin: str) -> str:
    value = data.get(key, default)
    if value is None:
        return default
    if not isinstance(value, (str, int, float)):
        raise ConfigurationError(f"{origin}: '{key}' must be a string")
    return str(value)


def _optional_str(data: Mapping[str, Any], key: str, *, origin: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, (str, int, float)):
        raise ConfigurationError(f"{origin}: '{key}' must be a string")
    text = str(value).strip()
    return text or None


def _int(data: Mapping[str, Any], key: str, default: int, *, origin: str) -> int:
    value = data.get(key, default)
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigurationError(f"{origin}: '{key}' must be an integer") from exc


def _optional_int(data: Mapping[str, Any], key: str, *, origin: str) -> int | None:
    if data.get(key) is None:
        return None
    return _int(data, key, 0, origin=origin)


def _float(data: Mapping[str, Any], key: str, default: float, *, origin: str) -> float:
    value = data.get(key, default)
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigurationError(f"{origin}: '{key}' must be a number") from exc


def _bool(data: Mapping[str, Any], key: str, default: bool, *, origin: str) -> bool:
    value = data.get(key, default)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    raise ConfigurationError(f"{origin}: '{key}' must be true or false")


def _str_tuple(
    data: Mapping[str, Any], key: str, default: Sequence[str] = (), *, origin: str
) -> tuple[str, ...]:
    value = data.get(key, default)
    if value is None:
        return tuple(default)
    if isinstance(value, str):
        return (value,)
    if not isinstance(value, Sequence):
        raise ConfigurationError(f"{origin}: '{key}' must be a list of strings")
    return tuple(str(item) for item in value)


def _alias(data: Mapping[str, Any], *keys: str) -> Any:
    """Return the first present key from *keys*.

    Lets a section accept more than one spelling of the same setting without
    creating two sources of truth: the canonical name is always the first
    argument, the accepted aliases follow.
    """
    for key in keys:
        if data.get(key) is not None:
            return data[key]
    return None


def _with_aliases(
    data: Mapping[str, Any], mapping: Mapping[str, Sequence[str]]
) -> dict[str, Any]:
    """Copy *data*, filling each canonical key from the first alias present.

    Args:
        data: The raw YAML section.
        mapping: ``{canonical_key: (alias, ...)}``.
    """
    resolved = dict(data)
    for canonical, aliases in mapping.items():
        if resolved.get(canonical) is None:
            value = _alias(data, *aliases)
            if value is not None:
                resolved[canonical] = value
    return resolved


def _one_of(value: str, allowed: Sequence[str], *, origin: str, key: str) -> str:
    normalized = value.strip().lower()
    if normalized not in allowed:
        raise ConfigurationError(
            f"{origin}: '{key}' must be one of {', '.join(allowed)} (got {value!r})"
        )
    return normalized


# ---------------------------------------------------------------------------
# Settings dataclasses
# ---------------------------------------------------------------------------

# `none` is a real choice, not an absence: it runs the assistant with no audio
# input at all, driven entirely by typed commands (speech.listen.NullListener).
SPEECH_ENGINES = ("speech_recognition", "whisper", "console", "none")
RECOGNIZER_BACKENDS = ("google", "sphinx", "whisper")
TTS_ENGINES = ("pyttsx3", "piper", "console")
WAKE_WORD_ENGINES = ("text", "always_on", "openwakeword")

#: Used only when configuration names nobody.  Deliberately not a real
#: assistant name: the identity belongs in ``settings.yaml``, and no runtime
#: code should carry one.
DEFAULT_ASSISTANT_NAME = "Assistant"
#: How an application accepts a folder.  See ``ApplicationConfig.open_with``.
OPEN_WITH_MODES = ("arguments", "working_directory")


@dataclass(frozen=True, slots=True)
class WhisperSettings:
    """Settings for the phase-2 ``faster-whisper`` recogniser."""

    model_size: str = "base.en"
    device: str = "cpu"
    compute_type: str = "int8"
    beam_size: int = 1
    language: str | None = "en"


@dataclass(frozen=True, slots=True)
class SpeechSettings:
    """Microphone capture and speech-to-text configuration."""

    engine: str = "speech_recognition"
    recognizer: str = "google"
    language: str = "en-US"
    device_index: int | None = None
    energy_threshold: int = 300
    dynamic_energy: bool = True
    pause_threshold: float = 0.8
    listen_timeout: float = 6.0
    phrase_time_limit: float = 10.0
    calibration_seconds: float = 0.8
    #: Stop speaking when the user starts talking over the assistant.  Off by
    #: default: without echo cancellation the microphone hears the assistant's
    #: own voice through the speakers and would cut every reply short.
    interrupt_on_speech: bool = False
    #: How much louder than the ambient threshold speech must be to count as an
    #: interruption.  Raise it if the assistant keeps interrupting itself.
    interrupt_sensitivity: float = 2.0
    whisper: WhisperSettings = field(default_factory=WhisperSettings)


@dataclass(frozen=True, slots=True)
class PiperSettings:
    """Settings for the phase-2 Piper neural voice."""

    executable: str = "piper.exe"
    model: str | None = None
    output_path: str | None = None
    length_scale: float = 1.0


@dataclass(frozen=True, slots=True)
class TextToSpeechSettings:
    """Voice output configuration.  Swap ``engine`` to change TTS backends."""

    engine: str = "piper"
    rate: int = 185
    volume: float = 1.0
    voice: str | None = None
    enabled: bool = True
    piper: PiperSettings = field(default_factory=PiperSettings)


@dataclass(frozen=True, slots=True)
class WakeWordSettings:
    """Wake word detection policy."""

    engine: str = "openwakeword"
    #: After a command succeeds, keep accepting follow-ups without the wake
    #: word for `conversation_timeout` seconds, resetting on each success.
    conversation_mode: bool = True
    conversation_timeout: float = 8.0
    #: Spoken while in conversation mode, these drop straight back to
    #: wake-word mode without ending the session (unlike `exit_phrases`).
    conversation_exit_phrases: tuple[str, ...] = ("cancel", "never mind", "nevermind")
    #: Neutral by design; the loader fills these from the assistant identity.
    words: tuple[str, ...] = (DEFAULT_ASSISTANT_NAME.lower(),)
    prefixes: tuple[str, ...] = ("hey", "hello", "hi", "ok", "okay")
    fuzzy_threshold: float = 0.8
    require_wake_word: bool = True
    strip_wake_word: bool = True
    #: ``engine: openwakeword`` only - the model's score must reach this
    #: before the wake word counts as detected.
    threshold: float = 0.5


@dataclass(frozen=True, slots=True)
class LoggingSettings:
    """Rotating file logging configuration."""

    directory: Path = field(default_factory=lambda: project_root() / "logs")
    level: str = "INFO"
    console: bool = True
    console_level: str = "INFO"
    max_bytes: int = 1_048_576
    backup_count: int = 5
    #: Log a per-turn voice timeline (wake confidence, captured seconds, what
    #: was heard) at INFO instead of DEBUG. For diagnosing "I had to say it
    #: three times" without turning the whole application up to DEBUG.
    voice_trace: bool = False

    @property
    def level_value(self) -> int:
        return _level_value(self.level)

    @property
    def console_level_value(self) -> int:
        return _level_value(self.console_level)


def _level_value(name: str) -> int:
    value = logging.getLevelName(name.strip().upper())
    if not isinstance(value, int):
        raise ConfigurationError(f"Unknown logging level: {name!r}")
    return value


@dataclass(frozen=True, slots=True)
class SecuritySettings:
    """The guard rails around everything that touches the operating system."""

    allowed_commands: tuple[str, ...] = ()
    allowed_url_schemes: tuple[str, ...] = ("http", "https")
    allowed_path_roots: tuple[Path, ...] = ()
    confirm_destructive: bool = True
    allow_unlisted_commands: bool = False

    def is_command_allowed(self, executable: str) -> bool:
        if self.allow_unlisted_commands:
            return True
        name = Path(executable).name.lower()
        for suffix in (".exe", ".cmd", ".bat", ".ps1"):
            if name.endswith(suffix):
                name = name[: -len(suffix)]
                break
        return name in {item.lower() for item in self.allowed_commands}


@dataclass(frozen=True, slots=True)
class ExecutionSettings:
    """How the execution engine behaves when things take time or go wrong."""

    stop_on_failure: bool = False
    command_timeout: float = 120.0
    port_wait_timeout: float = 90.0
    port_poll_interval: float = 0.5
    port_host: str = "127.0.0.1"
    #: Whether saying goodbye also stops the dev servers Jarvis started.
    #: Turn it off to leave them running after the assistant exits.
    stop_processes_on_exit: bool = True


@dataclass(frozen=True, slots=True)
class WorkspaceSettings:
    """Which steps a "start <project> workspace" command should perform."""

    editor: str = "vscode"
    terminal: str = "windows_terminal"
    open_editor: bool = True
    open_folder: bool = True
    open_terminal: bool = True
    run_start_command: bool = True
    wait_for_port: bool = True
    open_browser: bool = True


@dataclass(frozen=True, slots=True)
class SoundSettings:
    """Short audio cues played around commands.

    Each cue falls back to a system beep when no ``*_file`` is configured, so
    the feature works out of the box with no assets to download.
    """

    enabled: bool = True
    startup: bool = True
    success: bool = True
    error: bool = True
    #: A short confirmation tone the instant the wake word is heard, before
    #: the command itself is captured. Configurable independently of the
    #: other cues since some people find a beep-per-turn intrusive.
    wake: bool = True
    startup_file: Path | None = None
    success_file: Path | None = None
    error_file: Path | None = None
    wake_file: Path | None = None


#: Built-in phrasing, so spoken feedback works without any configuration.
#: ``settings.yaml`` overrides an entry by name and adds new ones.
DEFAULT_SUCCESS_TEMPLATES: Mapping[str, str] = {
    # By intent type.
    "open_application": "{target} has been opened.",
    "open_website": "{target} has been opened.",
    "open_folder": "{target} folder has been opened.",
    "open_drive": "{target} has been opened.",
    "open_project": "{target} project has been opened.",
    "open_workspace": "{target} workspace is ready.",
    "run_command": "Command completed.",
    "git_command": "Git command completed.",
    "system_command": "Done.",
    # By intent name - more specific, so these win.
    "open_terminal": "Terminal is open.",
    "run_tests": "Tests completed successfully.",
    "git_status": "Git status completed.",
    "git_pull": "Git pull completed.",
    "close_application": "{target} has been closed.",
    "routine": "{target} workspace is ready.",
    "system_status": "System status reported.",
    "diagnostics": "Diagnostics complete.",
}

DEFAULT_FAILURE_TEMPLATES: Mapping[str, str] = {
    "open_application": "Sorry, I couldn't open {target}.",
    "open_website": "Sorry, I couldn't open {target}.",
    "open_folder": "Sorry, I couldn't open the {target} folder.",
    "open_drive": "Sorry, I couldn't open {target}.",
    "open_project": "Sorry, I couldn't open the {target} project.",
    "open_workspace": "Sorry, I couldn't start the {target} workspace.",
    "run_command": "Sorry, I couldn't run that command.",
    "git_command": "Sorry, I couldn't complete that git command.",
    "system_command": "Sorry, that didn't work.",
    "open_terminal": "Sorry, I couldn't open a terminal.",
    "run_tests": "Sorry, the tests did not pass.",
    "routine": "Sorry, I couldn't start the {target} workspace.",
    "git_status": "Sorry, I couldn't check the git status.",
    "git_pull": "Sorry, I couldn't pull the latest changes.",
    "system_status": "Sorry, I couldn't read the system status.",
    "diagnostics": "Sorry, I couldn't run diagnostics.",
    "close_application": "Sorry, I couldn't close {target}.",
}


@dataclass(frozen=True, slots=True)
class FeedbackSettings:
    """What the assistant says after a command, and how.

    ``success`` and ``failure`` map an intent *name* or intent *type* to a
    template.  ``{target}``, ``{command}``, ``{intent}`` and ``{reason}`` are
    substituted.
    """

    enabled: bool = True
    unknown: str = "Sorry, I don't know how to {command} yet."
    success_default: str = "Done."
    failure_default: str = "Sorry, I couldn't execute that command."
    success: Mapping[str, str] = field(
        default_factory=lambda: dict(DEFAULT_SUCCESS_TEMPLATES)
    )
    failure: Mapping[str, str] = field(
        default_factory=lambda: dict(DEFAULT_FAILURE_TEMPLATES)
    )


@dataclass(frozen=True, slots=True)
class WindowsSettings:
    """Optional desktop integration.  Everything here is off by default."""

    start_with_windows: bool = False
    start_minimized: bool = True


@dataclass(frozen=True, slots=True)
class ReminderSettings:
    """How recurring reminders behave.

    Per-reminder timing (message, interval) comes from the voice command that
    creates it; this section only holds the defaults that apply to every
    reminder, so "nag me every 5 minutes instead of 15" is a one line
    settings change rather than something to re-specify each time.
    """

    enabled: bool = True
    #: How soon an unacknowledged reminder nags again.
    retry_after_seconds: float = 900.0
    #: A sane cap so a runaway script (or a very enthusiastic user) cannot
    #: fill the reminders file without limit.
    max_active: int = 50


@dataclass(frozen=True, slots=True)
class OllamaSettings:
    """Connection settings for a local Ollama daemon - the LLM planner's
    only backend.  Off by default has no cost: the rule planner never
    depends on this, and :meth:`llm.ollama.OllamaClient.is_available`
    short-circuits on ``enabled`` before any network call."""

    enabled: bool = True
    host: str = "http://localhost:11434"
    model: str = "qwen3:4b"
    temperature: float = 0.0
    timeout: float = 60.0
    keep_alive: str = "5m"


@dataclass(frozen=True, slots=True)
class LearningSettings:
    """Whether Friday teaches itself unknown targets and commands (Phase 6).

    Off entirely disables the search/ask/remember flow: an unresolved
    "open X" or an unrecognised phrase falls back to the plain "I don't
    know" reply, exactly as it did before this setting existed.
    """

    enabled: bool = True
    #: Extra directories searched (one level deep) for a folder/project
    #: match, in addition to the user's home, Desktop, Documents and
    #: Downloads, which are always searched.
    search_roots: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AssistantSettings:
    """Who the assistant *is*: its name, its wake words and what it says.

    This is the whole runtime identity.  Renaming the assistant is a change to
    ``display_name`` and nothing else - spoken phrases carry a ``{name}``
    placeholder, and the wake words default to the display name, so
    ``display_name: Friday`` answers to "friday" and says "Friday is online."
    with no code change and no other configuration.
    """

    display_name: str = DEFAULT_ASSISTANT_NAME
    #: Empty means "whatever the display name is", which is usually right.
    wake_words: tuple[str, ...] = ()
    greeting: str = "{name} is online."
    farewell: str = "Goodbye."
    acknowledgement: str = "Yes?"
    unknown_response: str = "Sorry, I do not know how to do that yet."
    error_response: str = "Something went wrong. Check the logs."
    not_understood_response: str = "I did not catch that."
    exit_phrases: tuple[str, ...] = ("stop listening", "goodbye", "shut down", "exit")
    speak_acknowledgement: bool = True

    @property
    def name(self) -> str:
        """The display name.  Kept so existing call sites read naturally."""
        return self.display_name

    @property
    def spoken_wake_words(self) -> tuple[str, ...]:
        """The words that summon the assistant.

        Falling back to the display name is what makes a rename a one line
        edit; spell out ``wake_words`` when you want extras like "hey friday".
        """
        return self.wake_words or (self.display_name.lower(),)

    def phrase(self, template: str) -> str:
        """Render a spoken line, substituting ``{name}``.

        A template with no placeholder is returned unchanged, and a malformed
        one is returned literally rather than raising - a typo in a greeting
        must never stop the assistant from starting.
        """
        try:
            return template.format(name=self.display_name)
        except (KeyError, IndexError, ValueError):
            _LOGGER.warning("Unusable assistant phrase: %r", template)
            return template

    @property
    def startup_greeting(self) -> str:
        return self.phrase(self.greeting)

    @property
    def shutdown_greeting(self) -> str:
        return self.phrase(self.farewell)


# ---------------------------------------------------------------------------
# Command catalogue dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ApplicationConfig:
    """A launchable application."""

    name: str
    executable: str
    arguments: tuple[str, ...] = ()
    search_paths: tuple[Path, ...] = ()
    aliases: tuple[str, ...] = ()
    process_name: str | None = None
    display: str = ""
    #: How this application receives a folder:
    #:   arguments         - append the path to the command line (editors, Explorer)
    #:   working_directory - launch it *in* that folder (shells, terminals)
    open_with: str = "arguments"

    @property
    def display_name(self) -> str:
        """The name spoken and printed back to the user."""
        return self.display or _titled(self.name)

    @property
    def spoken_name(self) -> str:
        return self.aliases[0] if self.aliases else self.name


@dataclass(frozen=True, slots=True)
class FolderConfig:
    """A shortcut folder such as Downloads or Projects."""

    name: str
    path: Path
    aliases: tuple[str, ...] = ()
    display: str = ""

    @property
    def display_name(self) -> str:
        """The name spoken and printed back to the user."""
        return self.display or _titled(self.name)


@dataclass(frozen=True, slots=True)
class DriveConfig:
    """A drive or a well known root on it: ``E:\\`` or ``E:\\``.

    Separate from ``folders`` only so it can be phrased differently - "E drive
    has been opened" rather than "E drive folder has been opened" - and so
    drives can be listed on their own.  Give each root its own entry; that is
    how ``open e drive`` and ``open e repo`` reach different places.
    """

    name: str
    path: Path
    aliases: tuple[str, ...] = ()
    display: str = ""

    @property
    def display_name(self) -> str:
        """The name spoken and printed back to the user."""
        return self.display or _titled(self.name)


@dataclass(frozen=True, slots=True)
class WebsiteConfig:
    """A site reachable by name: "open youtube", "open github"."""

    name: str
    url: str
    aliases: tuple[str, ...] = ()
    display: str = ""
    #: Template with a ``{query}`` placeholder, e.g.
    #: ``https://www.youtube.com/results?search_query={query}``.
    #: Its presence is what makes "search <site> for ..." possible.
    search_url: str | None = None

    @property
    def display_name(self) -> str:
        """The name spoken and printed back to the user."""
        return self.display or _titled(self.name)

    @property
    def spoken_name(self) -> str:
        return self.aliases[0] if self.aliases else self.name


@dataclass(frozen=True, slots=True)
class RewriteRuleConfig:
    """One normalisation rewrite: a template in, a template out."""

    source: str
    target: str


@dataclass(frozen=True, slots=True)
class NormalizationConfig:
    """How raw utterances are tidied up before the parser sees them."""

    fillers: tuple[str, ...] = ()
    rewrites: tuple[RewriteRuleConfig, ...] = ()
    max_passes: int = 3


@dataclass(frozen=True, slots=True)
class ProjectConfig:
    """A development project and everything needed to bring it up."""

    name: str
    path: Path
    start: str | None = None
    browser: str | None = None
    port: int | None = None
    test_command: str | None = None
    aliases: tuple[str, ...] = ()
    display: str = ""
    #: Application key used by a bare "open <project>"; falls back to
    #: ``workspace.editor``.
    default_app: str | None = None
    #: True when the project was found by scanning ``projects_root``.
    discovered: bool = False

    @property
    def display_name(self) -> str:
        """The name spoken and printed back to the user."""
        return self.display or _titled(self.name)

    @property
    def spoken_name(self) -> str:
        return self.aliases[0] if self.aliases else self.name


@dataclass(frozen=True, slots=True)
class IntentDefinition:
    """A rule based intent: a name plus the phrasings that trigger it.

    ``type`` is the typed classification.  Leave it out for a built-in intent
    (the parser knows those) and set it when adding your own.
    """

    name: str
    patterns: tuple[str, ...]
    description: str = ""
    defaults: Mapping[str, str] = field(default_factory=dict)
    type: IntentType | None = None


@dataclass(frozen=True, slots=True)
class RoutineConfig:
    """A named group of projects and applications, e.g. "start work".

    Declared under ``workspaces:`` (or the older ``routines:``) in
    ``commands.yaml``, in either the shorthand list form::

        workspaces:
          work: [backend, frontend]

    or the full form when you want applications, folders or spoken lines.
    """

    name: str
    speak: str | None = None
    done_message: str | None = None
    applications: tuple[str, ...] = ()
    folders: tuple[str, ...] = ()
    projects: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    display: str = ""

    @property
    def display_name(self) -> str:
        """The name spoken and printed back to the user."""
        return self.display or _titled(self.name)


@dataclass(frozen=True, slots=True)
class DefaultsConfig:
    """Fallbacks used when a command omits its target."""

    project: str | None = None
    terminal_path: Path | None = None
    #: Where a bare "play <something>" or "search for <something>" goes.
    website: str | None = None


# ---------------------------------------------------------------------------
# Aggregate
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AppConfig:
    """The fully validated configuration, injected wherever it is needed."""

    root_dir: Path
    config_dir: Path
    speech: SpeechSettings
    tts: TextToSpeechSettings
    wake_word: WakeWordSettings
    logging: LoggingSettings
    security: SecuritySettings
    execution: ExecutionSettings
    workspace: WorkspaceSettings
    assistant: AssistantSettings
    sounds: SoundSettings = field(default_factory=SoundSettings)
    windows: WindowsSettings = field(default_factory=WindowsSettings)
    feedback: FeedbackSettings = field(default_factory=FeedbackSettings)
    reminders: ReminderSettings = field(default_factory=ReminderSettings)
    ollama: OllamaSettings = field(default_factory=OllamaSettings)
    learning: LearningSettings = field(default_factory=LearningSettings)
    applications: Mapping[str, ApplicationConfig] = field(default_factory=dict)
    folders: Mapping[str, FolderConfig] = field(default_factory=dict)
    projects: Mapping[str, ProjectConfig] = field(default_factory=dict)
    routines: Mapping[str, RoutineConfig] = field(default_factory=dict)
    websites: Mapping[str, WebsiteConfig] = field(default_factory=dict)
    drives: Mapping[str, DriveConfig] = field(default_factory=dict)
    intents: tuple[IntentDefinition, ...] = ()
    defaults: DefaultsConfig = field(default_factory=DefaultsConfig)
    normalization: NormalizationConfig = field(default_factory=NormalizationConfig)

    # -- fuzzy lookups ------------------------------------------------------

    def find_application(self, spoken: str) -> ApplicationConfig | None:
        key = best_match(spoken, alias_index(self.applications))
        return self.applications.get(key) if key else None

    def find_routine(self, spoken: str) -> RoutineConfig | None:
        key = best_match(spoken, alias_index(self.routines))
        return self.routines.get(key) if key else None

    def find_website(self, spoken: str) -> WebsiteConfig | None:
        key = best_match(spoken, alias_index(self.websites))
        return self.websites.get(key) if key else None

    def find_drive(self, spoken: str) -> DriveConfig | None:
        key = best_match(spoken, alias_index(self.drives))
        return self.drives.get(key) if key else None

    def find_folder(self, spoken: str) -> FolderConfig | None:
        key = best_match(spoken, alias_index(self.folders))
        return self.folders.get(key) if key else None

    def find_project(self, spoken: str) -> ProjectConfig | None:
        key = best_match(spoken, alias_index(self.projects))
        return self.projects.get(key) if key else None

    def find_location(self, spoken: str) -> Path | None:
        """Resolve a spoken name against projects first, then folders."""
        project = self.find_project(spoken)
        if project is not None:
            return project.path
        folder = self.find_folder(spoken)
        return folder.path if folder is not None else None

    def known_phrases(self) -> tuple[str, ...]:
        """Every configured name - used by ``--list-commands`` and the README."""
        names = [*self.applications, *self.folders, *self.projects]
        return unique(sorted(names))


# ---------------------------------------------------------------------------
# Loaders
# ---------------------------------------------------------------------------


def load_config(
    config_dir: Path | None = None, *, root_dir: Path | None = None
) -> AppConfig:
    """Load and validate ``settings.yaml`` and ``commands.yaml``.

    Args:
        config_dir: Directory holding the YAML files.  Defaults to
            ``<project root>/config``.
        root_dir: Base for relative paths.  Defaults to the project root.

    Raises:
        ConfigurationError: If a file is missing or a value has the wrong type.
    """
    base = root_dir or project_root()
    directory = config_dir or (base / "config")
    settings_raw = _read_yaml(directory / SETTINGS_FILENAME)
    commands_raw = _read_yaml(directory / COMMANDS_FILENAME)
    return build_app_config(settings_raw, commands_raw, root_dir=base, config_dir=directory)


def build_app_config(
    settings_raw: Mapping[str, Any],
    commands_raw: Mapping[str, Any],
    *,
    root_dir: Path,
    config_dir: Path,
) -> AppConfig:
    """Build :class:`AppConfig` from already-parsed settings/commands mappings.

    Split out of :func:`load_config` so a non-YAML source - :mod:`core.config_service`
    assembling the same shapes from SQLite - can produce an identical, identically
    validated ``AppConfig`` without duplicating a single loader.
    """
    # The identity is loaded first: the wake words fall back to it.
    assistant = _load_assistant(settings_raw)

    return AppConfig(
        root_dir=root_dir,
        config_dir=config_dir,
        speech=_load_speech(settings_raw),
        tts=_load_tts(settings_raw),
        wake_word=_load_wake_word(settings_raw, assistant),
        logging=_load_logging(settings_raw, root_dir),
        security=_load_security(settings_raw, root_dir),
        execution=_load_execution(settings_raw),
        workspace=_load_workspace(settings_raw),
        assistant=assistant,
        sounds=_load_sounds(settings_raw, root_dir),
        windows=_load_windows(settings_raw),
        reminders=_load_reminders(settings_raw),
        ollama=_load_ollama(settings_raw),
        learning=_load_learning(settings_raw),
        feedback=_load_feedback(settings_raw),
        applications=_load_applications(commands_raw, root_dir),
        folders=_load_folders(commands_raw, root_dir),
        projects=_load_projects(commands_raw, root_dir),
        routines=_load_routines(commands_raw),
        websites=_load_websites(commands_raw),
        drives=_load_drives(commands_raw, root_dir),
        intents=_load_intents(commands_raw),
        defaults=_load_defaults(commands_raw, root_dir),
        normalization=_load_normalization(commands_raw),
    )


def _load_speech(raw: Mapping[str, Any]) -> SpeechSettings:
    origin = f"{SETTINGS_FILENAME}:speech"
    section = _section(raw, "speech", origin=SETTINGS_FILENAME)
    # Accept the shorter spellings people naturally reach for.
    data = _with_aliases(
        section,
        {
            "listen_timeout": ("timeout",),
            "calibration_seconds": ("ambient_duration", "ambient_noise_duration"),
        },
    )
    # `speech.model` / `speech.device` / `speech.compute_type` are accepted
    # directly under `speech:` (the natural place to put them), falling back
    # to the more explicit `speech.whisper.*` when both are given.
    whisper_raw = _section(data, "whisper", origin=origin)
    whisper_data = {
        k: v
        for k, v in {
            "model_size": whisper_raw.get("model_size", data.get("model")),
            "device": whisper_raw.get("device", data.get("device")),
            "compute_type": whisper_raw.get("compute_type", data.get("compute_type")),
            "beam_size": whisper_raw.get("beam_size"),
            "language": whisper_raw.get("language"),
        }.items()
        if v is not None
    }

    engine = _str(data, "engine", "whisper", origin=origin).strip().lower()
    recognizer = _str(data, "recognizer", "google", origin=origin)
    # `engine: google` is a natural thing to write and unambiguous - a
    # recogniser name in the engine slot means "SpeechRecognition, that backend".
    if engine in RECOGNIZER_BACKENDS and engine not in SPEECH_ENGINES:
        recognizer, engine = engine, "speech_recognition"

    return SpeechSettings(
        engine=_one_of(engine, SPEECH_ENGINES, origin=origin, key="engine"),
        recognizer=_one_of(
            recognizer, RECOGNIZER_BACKENDS, origin=origin, key="recognizer"
        ),
        language=_str(data, "language", "en-US", origin=origin),
        device_index=_optional_int(data, "device_index", origin=origin),
        energy_threshold=_int(data, "energy_threshold", 300, origin=origin),
        dynamic_energy=_bool(data, "dynamic_energy", True, origin=origin),
        pause_threshold=_float(data, "pause_threshold", 0.8, origin=origin),
        listen_timeout=_float(data, "listen_timeout", 6.0, origin=origin),
        phrase_time_limit=_float(data, "phrase_time_limit", 10.0, origin=origin),
        calibration_seconds=_float(data, "calibration_seconds", 0.8, origin=origin),
        interrupt_on_speech=_bool(data, "interrupt_on_speech", False, origin=origin),
        interrupt_sensitivity=_float(data, "interrupt_sensitivity", 2.0, origin=origin),
        whisper=WhisperSettings(
            model_size=_str(whisper_data, "model_size", "base.en", origin=origin),
            device=_str(whisper_data, "device", "cpu", origin=origin),
            compute_type=_str(whisper_data, "compute_type", "int8", origin=origin),
            beam_size=_int(whisper_data, "beam_size", 1, origin=origin),
            language=_optional_str(whisper_data, "language", origin=origin),
        ),
    )


def _load_tts(raw: Mapping[str, Any]) -> TextToSpeechSettings:
    origin = f"{SETTINGS_FILENAME}:tts"
    data = _section(raw, "tts", origin=SETTINGS_FILENAME)
    piper_raw = _section(data, "piper", origin=origin)
    # `tts.model` is accepted directly under `tts:` as a shorthand for
    # `tts.piper.model`, matching the whisper shorthand above.
    piper_data = {**piper_raw, "model": piper_raw.get("model", data.get("model"))}
    return TextToSpeechSettings(
        engine=_one_of(
            _str(data, "engine", "piper", origin=origin),
            TTS_ENGINES,
            origin=origin,
            key="engine",
        ),
        rate=_int(data, "rate", 185, origin=origin),
        volume=_float(data, "volume", 1.0, origin=origin),
        voice=_optional_str(data, "voice", origin=origin),
        enabled=_bool(data, "enabled", True, origin=origin),
        piper=PiperSettings(
            executable=_str(piper_data, "executable", "piper.exe", origin=origin),
            model=_optional_str(piper_data, "model", origin=origin),
            output_path=_optional_str(piper_data, "output_path", origin=origin),
            length_scale=_float(piper_data, "length_scale", 1.0, origin=origin),
        ),
    )


def _load_wake_word(
    raw: Mapping[str, Any], assistant: AssistantSettings
) -> WakeWordSettings:
    """Load wake word detection, taking the words from the identity.

    Precedence, most explicit first: ``wake_word.words`` (the tuning section),
    ``speech.wake_word`` (a shorthand), ``assistant.wake_words`` (the identity),
    and finally the display name itself - so naming the assistant is enough.
    """
    origin = f"{SETTINGS_FILENAME}:wake_word"
    data = _section(raw, "wake_word", origin=SETTINGS_FILENAME)
    defaults = WakeWordSettings()

    if data.get("words") is None:
        speech_section = _section(raw, "speech", origin=SETTINGS_FILENAME)
        shorthand = _alias(speech_section, "wake_word", "wake_words")
        data = {**data, "words": shorthand or list(assistant.spoken_wake_words)}

    return WakeWordSettings(
        engine=_one_of(
            _str(data, "engine", "openwakeword", origin=origin),
            WAKE_WORD_ENGINES,
            origin=origin,
            key="engine",
        ),
        conversation_mode=_bool(
            data, "conversation_mode", defaults.conversation_mode, origin=origin
        ),
        conversation_timeout=_float(
            data, "conversation_timeout", defaults.conversation_timeout, origin=origin
        ),
        conversation_exit_phrases=_str_tuple(
            data,
            "conversation_exit_phrases",
            defaults.conversation_exit_phrases,
            origin=origin,
        ),
        words=_str_tuple(data, "words", assistant.spoken_wake_words, origin=origin),
        prefixes=_str_tuple(
            data, "prefixes", ("hey", "hello", "hi", "ok", "okay"), origin=origin
        ),
        fuzzy_threshold=_float(data, "fuzzy_threshold", 0.8, origin=origin),
        require_wake_word=_bool(data, "require_wake_word", True, origin=origin),
        strip_wake_word=_bool(data, "strip_wake_word", True, origin=origin),
        threshold=_float(data, "threshold", 0.5, origin=origin),
    )


def _load_logging(raw: Mapping[str, Any], base: Path) -> LoggingSettings:
    origin = f"{SETTINGS_FILENAME}:logging"
    data = _section(raw, "logging", origin=SETTINGS_FILENAME)
    # Logs are written, not read, so a *relative* directory resolves against
    # the writable root rather than the install directory - identical to
    # `base` from a source checkout, but %LOCALAPPDATA% once installed under
    # Program Files.  An absolute path in settings still wins outright.
    return LoggingSettings(
        directory=expand_path(
            _str(data, "directory", "logs", origin=origin), user_data_root()
        ),
        level=_str(data, "level", "INFO", origin=origin).upper(),
        console=_bool(data, "console", True, origin=origin),
        console_level=_str(data, "console_level", "INFO", origin=origin).upper(),
        max_bytes=_int(data, "max_bytes", 1_048_576, origin=origin),
        backup_count=_int(data, "backup_count", 5, origin=origin),
        voice_trace=_bool(data, "voice_trace", False, origin=origin),
    )


def _load_security(raw: Mapping[str, Any], base: Path) -> SecuritySettings:
    origin = f"{SETTINGS_FILENAME}:security"
    data = _section(raw, "security", origin=SETTINGS_FILENAME)
    roots = tuple(
        expand_path(item, base)
        for item in _str_tuple(data, "allowed_path_roots", origin=origin)
    )
    return SecuritySettings(
        allowed_commands=_str_tuple(data, "allowed_commands", origin=origin),
        allowed_url_schemes=_str_tuple(
            data, "allowed_url_schemes", ("http", "https"), origin=origin
        ),
        allowed_path_roots=roots,
        confirm_destructive=_bool(data, "confirm_destructive", True, origin=origin),
        allow_unlisted_commands=_bool(
            data, "allow_unlisted_commands", False, origin=origin
        ),
    )


def _load_sounds(raw: Mapping[str, Any], base: Path) -> SoundSettings:
    origin = f"{SETTINGS_FILENAME}:sounds"
    data = _section(raw, "sounds", origin=SETTINGS_FILENAME)

    def sound_file(key: str) -> Path | None:
        value = _optional_str(data, key, origin=origin)
        return expand_path(value, base) if value else None

    return SoundSettings(
        enabled=_bool(data, "enabled", True, origin=origin),
        startup=_bool(data, "startup", True, origin=origin),
        success=_bool(data, "success", True, origin=origin),
        error=_bool(data, "error", True, origin=origin),
        wake=_bool(data, "wake", True, origin=origin),
        startup_file=sound_file("startup_file"),
        success_file=sound_file("success_file"),
        error_file=sound_file("error_file"),
        wake_file=sound_file("wake_file"),
    )


def _load_feedback(raw: Mapping[str, Any]) -> FeedbackSettings:
    origin = f"{SETTINGS_FILENAME}:feedback"
    data = _section(raw, "feedback", origin=SETTINGS_FILENAME)
    defaults = FeedbackSettings()

    def phrases(key: str, builtin: Mapping[str, str]) -> tuple[dict[str, str], str]:
        """Merge configured templates over the built-in ones."""
        section = _section(data, key, origin=origin)
        configured = {str(name): str(text) for name, text in section.items() if text}
        fallback = configured.pop("default", "")
        return {**builtin, **configured}, fallback

    success, success_default = phrases("success", DEFAULT_SUCCESS_TEMPLATES)
    failure, failure_default = phrases("failure", DEFAULT_FAILURE_TEMPLATES)

    return FeedbackSettings(
        enabled=_bool(data, "enabled", defaults.enabled, origin=origin),
        unknown=_str(data, "unknown", defaults.unknown, origin=origin),
        success_default=success_default or defaults.success_default,
        failure_default=failure_default or defaults.failure_default,
        success=success,
        failure=failure,
    )


def _load_windows(raw: Mapping[str, Any]) -> WindowsSettings:
    origin = f"{SETTINGS_FILENAME}:windows"
    data = _section(raw, "windows", origin=SETTINGS_FILENAME)
    return WindowsSettings(
        start_with_windows=_bool(data, "start_with_windows", False, origin=origin),
        start_minimized=_bool(data, "start_minimized", True, origin=origin),
    )


def _load_reminders(raw: Mapping[str, Any]) -> ReminderSettings:
    origin = f"{SETTINGS_FILENAME}:reminders"
    data = _section(raw, "reminders", origin=SETTINGS_FILENAME)
    defaults = ReminderSettings()
    return ReminderSettings(
        enabled=_bool(data, "enabled", defaults.enabled, origin=origin),
        retry_after_seconds=_float(
            data, "retry_after_seconds", defaults.retry_after_seconds, origin=origin
        ),
        max_active=_int(data, "max_active", defaults.max_active, origin=origin),
    )


def _load_ollama(raw: Mapping[str, Any]) -> OllamaSettings:
    origin = f"{SETTINGS_FILENAME}:ollama"
    data = _section(raw, "ollama", origin=SETTINGS_FILENAME)
    defaults = OllamaSettings()
    return OllamaSettings(
        enabled=_bool(data, "enabled", defaults.enabled, origin=origin),
        host=_str(data, "host", defaults.host, origin=origin),
        model=_str(data, "model", defaults.model, origin=origin),
        temperature=_float(data, "temperature", defaults.temperature, origin=origin),
        timeout=_float(data, "timeout", defaults.timeout, origin=origin),
        keep_alive=_str(data, "keep_alive", defaults.keep_alive, origin=origin),
    )


def _load_learning(raw: Mapping[str, Any]) -> LearningSettings:
    origin = f"{SETTINGS_FILENAME}:learning"
    data = _section(raw, "learning", origin=SETTINGS_FILENAME)
    defaults = LearningSettings()
    return LearningSettings(
        enabled=_bool(data, "enabled", defaults.enabled, origin=origin),
        search_roots=_str_tuple(data, "search_roots", origin=origin),
    )


def _load_execution(raw: Mapping[str, Any]) -> ExecutionSettings:
    origin = f"{SETTINGS_FILENAME}:execution"
    data = _section(raw, "execution", origin=SETTINGS_FILENAME)
    return ExecutionSettings(
        stop_on_failure=_bool(data, "stop_on_failure", False, origin=origin),
        command_timeout=_float(data, "command_timeout", 120.0, origin=origin),
        port_wait_timeout=_float(data, "port_wait_timeout", 90.0, origin=origin),
        port_poll_interval=_float(data, "port_poll_interval", 0.5, origin=origin),
        port_host=_str(data, "port_host", "127.0.0.1", origin=origin),
        stop_processes_on_exit=_bool(data, "stop_processes_on_exit", True, origin=origin),
    )


def _load_workspace(raw: Mapping[str, Any]) -> WorkspaceSettings:
    origin = f"{SETTINGS_FILENAME}:workspace"
    data = _section(raw, "workspace", origin=SETTINGS_FILENAME)
    return WorkspaceSettings(
        editor=_str(data, "editor", "vscode", origin=origin),
        terminal=_str(data, "terminal", "windows_terminal", origin=origin),
        open_editor=_bool(data, "open_editor", True, origin=origin),
        open_folder=_bool(data, "open_folder", True, origin=origin),
        open_terminal=_bool(data, "open_terminal", True, origin=origin),
        run_start_command=_bool(data, "run_start_command", True, origin=origin),
        wait_for_port=_bool(data, "wait_for_port", True, origin=origin),
        open_browser=_bool(data, "open_browser", True, origin=origin),
    )


def _load_assistant(raw: Mapping[str, Any]) -> AssistantSettings:
    """Load the assistant's identity.

    ``greeting`` may be a single line or a mapping of ``startup``/``shutdown``,
    and the display name answers to ``display_name`` or ``name`` - so an older
    configuration keeps working while the documented shape is the nested one.
    """
    origin = f"{SETTINGS_FILENAME}:assistant"
    data = _with_aliases(
        _section(raw, "assistant", origin=SETTINGS_FILENAME),
        {"display_name": ("name",), "wake_words": ("wake_word",)},
    )
    defaults = AssistantSettings()

    # greeting: "..."           -> the startup line
    # greeting: {startup, shutdown} -> both
    greeting_raw = data.get("greeting")
    if isinstance(greeting_raw, dict):
        greeting = _str(greeting_raw, "startup", defaults.greeting, origin=origin)
        farewell = _str(
            greeting_raw,
            "shutdown",
            _str(data, "farewell", defaults.farewell, origin=origin),
            origin=origin,
        )
    else:
        greeting = _str(data, "greeting", defaults.greeting, origin=origin)
        farewell = _str(data, "farewell", defaults.farewell, origin=origin)

    return AssistantSettings(
        display_name=_str(data, "display_name", defaults.display_name, origin=origin),
        wake_words=_str_tuple(data, "wake_words", origin=origin),
        greeting=greeting,
        farewell=farewell,
        acknowledgement=_str(
            data, "acknowledgement", defaults.acknowledgement, origin=origin
        ),
        unknown_response=_str(
            data, "unknown_response", defaults.unknown_response, origin=origin
        ),
        error_response=_str(data, "error_response", defaults.error_response, origin=origin),
        not_understood_response=_str(
            data, "not_understood_response", defaults.not_understood_response, origin=origin
        ),
        exit_phrases=_str_tuple(data, "exit_phrases", defaults.exit_phrases, origin=origin),
        speak_acknowledgement=_bool(
            data, "speak_acknowledgement", defaults.speak_acknowledgement, origin=origin
        ),
    )


def _load_applications(raw: Mapping[str, Any], base: Path) -> dict[str, ApplicationConfig]:
    origin = f"{COMMANDS_FILENAME}:applications"
    section = _section(raw, "applications", origin=COMMANDS_FILENAME)
    applications: dict[str, ApplicationConfig] = {}
    for key, value in section.items():
        entry_origin = f"{origin}.{key}"
        data = value if isinstance(value, dict) else {"exe": value}
        executable = _optional_str(data, "exe", origin=entry_origin) or _optional_str(
            data, "executable", origin=entry_origin
        )
        if not executable:
            raise ConfigurationError(f"{entry_origin}: 'exe' is required")
        applications[str(key)] = ApplicationConfig(
            name=str(key),
            executable=executable,
            arguments=_str_tuple(data, "args", origin=entry_origin),
            search_paths=tuple(
                expand_path(item, base)
                for item in _str_tuple(data, "search_paths", origin=entry_origin)
            ),
            aliases=_str_tuple(data, "aliases", origin=entry_origin),
            process_name=_optional_str(data, "process_name", origin=entry_origin),
            display=_str(data, "display", "", origin=entry_origin),
            open_with=_one_of(
                _str(data, "open_with", "arguments", origin=entry_origin),
                OPEN_WITH_MODES,
                origin=entry_origin,
                key="open_with",
            ),
        )
    return applications


def _load_folders(raw: Mapping[str, Any], base: Path) -> dict[str, FolderConfig]:
    origin = f"{COMMANDS_FILENAME}:folders"
    section = _section(raw, "folders", origin=COMMANDS_FILENAME)
    folders: dict[str, FolderConfig] = {}
    for key, value in section.items():
        entry_origin = f"{origin}.{key}"
        data = value if isinstance(value, dict) else {"path": value}
        path = _optional_str(data, "path", origin=entry_origin)
        if not path:
            raise ConfigurationError(f"{entry_origin}: 'path' is required")
        folders[str(key)] = FolderConfig(
            name=str(key),
            path=expand_path(path, base),
            aliases=_str_tuple(data, "aliases", origin=entry_origin),
            display=_str(data, "display", "", origin=entry_origin),
        )
    return folders


def _load_projects(raw: Mapping[str, Any], base: Path) -> dict[str, ProjectConfig]:
    """Declared projects, layered over anything found under ``projects_root``.

    Discovery runs first so that a declared entry only has to add what
    discovery cannot know - aliases, a start command, a port - and may omit the
    path entirely.
    """
    origin = f"{COMMANDS_FILENAME}:projects"
    section = _section(raw, "projects", origin=COMMANDS_FILENAME)

    roots = tuple(
        expand_path(item, base)
        for item in _str_tuple(raw, "projects_root", origin=COMMANDS_FILENAME)
    )
    ignore = _str_tuple(
        raw, "projects_ignore", DEFAULT_PROJECT_IGNORES, origin=COMMANDS_FILENAME
    )
    fallback_app = _optional_str(raw, "projects_default_app", origin=COMMANDS_FILENAME)

    projects: dict[str, ProjectConfig] = discover_projects(
        roots, ignore=ignore, default_app=fallback_app
    )
    if projects:
        _LOGGER.info(
            "Discovered %d project(s) under %s",
            len(projects),
            ", ".join(str(root) for root in roots),
        )

    for key, value in section.items():
        entry_origin = f"{origin}.{key}"
        if not isinstance(value, dict):
            raise ConfigurationError(f"{entry_origin}: project entries must be mappings")

        path = _optional_str(value, "path", origin=entry_origin)
        existing = projects.get(str(key))
        if not path and existing is None:
            raise ConfigurationError(
                f"{entry_origin}: 'path' is required, "
                f"or set projects_root so it can be discovered"
            )

        projects[str(key)] = ProjectConfig(
            name=str(key),
            path=expand_path(path, base) if path else existing.path,  # type: ignore[union-attr]
            start=_optional_str(value, "start", origin=entry_origin),
            browser=_optional_str(value, "browser", origin=entry_origin),
            port=_optional_int(value, "port", origin=entry_origin),
            test_command=_optional_str(value, "test_command", origin=entry_origin),
            aliases=_str_tuple(value, "aliases", origin=entry_origin),
            display=_str(value, "display", "", origin=entry_origin),
            default_app=_optional_str(value, "default_app", origin=entry_origin)
            or fallback_app,
        )
    return projects


def _load_routines(raw: Mapping[str, Any]) -> dict[str, RoutineConfig]:
    """Load workspace groups from ``workspaces:`` and legacy ``routines:``.

    Two shapes are accepted per entry - a bare list of project names, or a
    mapping with the full set of keys.
    """
    routines: dict[str, RoutineConfig] = {}

    for section_name in ("routines", "workspaces"):
        section = _section(raw, section_name, origin=COMMANDS_FILENAME)
        origin = f"{COMMANDS_FILENAME}:{section_name}"
        for key, value in section.items():
            entry_origin = f"{origin}.{key}"

            # Shorthand:  work: [backend, frontend]
            if isinstance(value, (list, tuple)):
                routines[str(key)] = RoutineConfig(
                    name=str(key),
                    projects=tuple(str(item) for item in value),
                )
                continue

            if not isinstance(value, dict):
                raise ConfigurationError(
                    f"{entry_origin}: must be a list of project names or a mapping"
                )
            routines[str(key)] = RoutineConfig(
                name=str(key),
                speak=_optional_str(value, "speak", origin=entry_origin),
                done_message=_optional_str(value, "done_message", origin=entry_origin),
                applications=_str_tuple(value, "applications", origin=entry_origin),
                folders=_str_tuple(value, "folders", origin=entry_origin),
                projects=_str_tuple(
                    _with_aliases(value, {"projects": ("members",)}),
                    "projects",
                    origin=entry_origin,
                ),
                aliases=_str_tuple(value, "aliases", origin=entry_origin),
                display=_str(value, "display", "", origin=entry_origin),
            )
    return routines


def _load_websites(raw: Mapping[str, Any]) -> dict[str, WebsiteConfig]:
    origin = f"{COMMANDS_FILENAME}:websites"
    section = _section(raw, "websites", origin=COMMANDS_FILENAME)
    websites: dict[str, WebsiteConfig] = {}
    for key, value in section.items():
        entry_origin = f"{origin}.{key}"
        # Accept the shorthand `youtube: https://youtube.com` as well.
        data = value if isinstance(value, dict) else {"url": value}
        url = _optional_str(data, "url", origin=entry_origin)
        if not url:
            raise ConfigurationError(f"{entry_origin}: 'url' is required")
        websites[str(key)] = WebsiteConfig(
            name=str(key),
            url=url,
            aliases=_str_tuple(data, "aliases", origin=entry_origin),
            display=_str(data, "display", "", origin=entry_origin),
            search_url=_optional_str(data, "search_url", origin=entry_origin),
        )
    return websites


def _load_drives(raw: Mapping[str, Any], base: Path) -> dict[str, DriveConfig]:
    origin = f"{COMMANDS_FILENAME}:drives"
    section = _section(raw, "drives", origin=COMMANDS_FILENAME)
    drives: dict[str, DriveConfig] = {}
    for key, value in section.items():
        entry_origin = f"{origin}.{key}"
        # Accept the shorthand `e: "E:\\"` as well as the full mapping.
        data = value if isinstance(value, dict) else {"path": value}
        path = _optional_str(data, "path", origin=entry_origin)
        if not path:
            raise ConfigurationError(f"{entry_origin}: 'path' is required")
        drives[str(key)] = DriveConfig(
            name=str(key),
            path=expand_path(path, base),
            aliases=_str_tuple(data, "aliases", origin=entry_origin),
            display=_str(data, "display", "", origin=entry_origin),
        )
    return drives


def _load_normalization(raw: Mapping[str, Any]) -> NormalizationConfig:
    origin = f"{COMMANDS_FILENAME}:normalization"
    data = _section(raw, "normalization", origin=COMMANDS_FILENAME)

    rules_raw = data.get("rewrites", [])
    if rules_raw is None:
        rules_raw = []
    if not isinstance(rules_raw, list):
        raise ConfigurationError(f"{origin}.rewrites: must be a list")

    rewrites: list[RewriteRuleConfig] = []
    for index, item in enumerate(rules_raw):
        entry_origin = f"{origin}.rewrites[{index}]"
        if not isinstance(item, dict):
            raise ConfigurationError(f"{entry_origin}: must be a mapping")
        source = _optional_str(item, "from", origin=entry_origin)
        target = item.get("to")
        if not source:
            raise ConfigurationError(f"{entry_origin}: 'from' is required")
        if target is None:
            raise ConfigurationError(f"{entry_origin}: 'to' is required")
        rewrites.append(RewriteRuleConfig(source=source, target=str(target)))

    return NormalizationConfig(
        fillers=_str_tuple(data, "fillers", origin=origin),
        rewrites=tuple(rewrites),
        max_passes=_int(data, "max_passes", 3, origin=origin),
    )


#: Never offered as a project, however the roots are configured.
DEFAULT_PROJECT_IGNORES: tuple[str, ...] = (
    # Hidden and build output.
    ".*",
    "__pycache__",
    "node_modules",
    "venv",
    ".venv",
    "dist",
    "build",
    # Windows plumbing, which shows up when a whole drive root is scanned.
    "$*",
    "system volume information",
    "recovery",
    "windows",
    "program files*",
    "programdata",
    "$recycle.bin",
)


def discover_projects(
    roots: Sequence[Path],
    *,
    ignore: Sequence[str] = DEFAULT_PROJECT_IGNORES,
    default_app: str | None = None,
) -> dict[str, ProjectConfig]:
    """Turn every folder under *roots* into a project.

    Adding a project becomes "make a folder" rather than "edit YAML".  Entries
    declared explicitly always win, so a discovered project can be given
    aliases, a start command or a port simply by naming it in ``projects:``.

    Args:
        roots: Directories to scan, one level deep.
        ignore: ``fnmatch`` patterns for folders to skip.
        default_app: Applied to every discovered project.

    Returns:
        ``{key: ProjectConfig}``; empty when a root does not exist, because a
        drive that is not plugged in is not a configuration error.
    """
    from fnmatch import fnmatch

    discovered: dict[str, ProjectConfig] = {}
    for root in roots:
        if not root.is_dir():
            continue
        for entry in sorted(root.iterdir()):
            if not entry.is_dir():
                continue
            if any(fnmatch(entry.name.lower(), pattern.lower()) for pattern in ignore):
                continue

            key = _project_key(entry.name)
            if key in discovered:
                continue  # an earlier root wins
            discovered[key] = ProjectConfig(
                name=key,
                path=entry,
                display=_folder_display(entry.name),
                default_app=default_app,
                discovered=True,
            )
    return discovered


def _folder_display(folder_name: str) -> str:
    """How a discovered folder is spoken back.

    A name that already carries capitals ("NextJS") is deliberate, so it is
    left alone; an all-lowercase one ("frontend") reads better title-cased.
    """
    return _titled(folder_name) if folder_name == folder_name.lower() else folder_name


def _project_key(folder_name: str) -> str:
    """``Start-Your-Story`` -> ``start_your_story``."""
    cleaned = folder_name.strip().lower().replace("-", "_").replace(" ", "_")
    return "_".join(part for part in cleaned.split("_") if part) or folder_name.lower()


def _load_defaults(raw: Mapping[str, Any], base: Path) -> DefaultsConfig:
    origin = f"{COMMANDS_FILENAME}:defaults"
    data = _section(raw, "defaults", origin=COMMANDS_FILENAME)
    terminal_path = _optional_str(data, "terminal_path", origin=origin)
    return DefaultsConfig(
        project=_optional_str(data, "project", origin=origin),
        terminal_path=expand_path(terminal_path, base) if terminal_path else None,
        website=_optional_str(data, "website", origin=origin),
    )


def _load_intents(raw: Mapping[str, Any]) -> tuple[IntentDefinition, ...]:
    origin = f"{COMMANDS_FILENAME}:intents"
    section = raw.get("intents", [])
    if section is None:
        return ()
    if not isinstance(section, list):
        raise ConfigurationError(f"{origin}: must be a list of intent definitions")

    definitions: list[IntentDefinition] = []
    for index, item in enumerate(section):
        entry_origin = f"{origin}[{index}]"
        if not isinstance(item, dict):
            raise ConfigurationError(f"{entry_origin}: must be a mapping")
        name = _optional_str(item, "name", origin=entry_origin)
        if not name:
            raise ConfigurationError(f"{entry_origin}: 'name' is required")
        patterns = _str_tuple(item, "patterns", origin=entry_origin)
        if not patterns:
            raise ConfigurationError(f"{entry_origin}: at least one pattern is required")
        defaults = _section(item, "defaults", origin=entry_origin)
        raw_type = _optional_str(item, "type", origin=entry_origin)
        intent_type: IntentType | None = None
        if raw_type is not None:
            try:
                intent_type = IntentType(raw_type.strip().lower())
            except ValueError as exc:
                allowed = ", ".join(item.value for item in IntentType)
                raise ConfigurationError(
                    f"{entry_origin}: 'type' must be one of {allowed} (got {raw_type!r})"
                ) from exc

        definitions.append(
            IntentDefinition(
                name=name,
                patterns=patterns,
                description=_str(item, "description", "", origin=entry_origin),
                defaults={str(k): str(v) for k, v in defaults.items()},
                type=intent_type,
            )
        )
    return tuple(definitions)
