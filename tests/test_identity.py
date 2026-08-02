"""Tests for the assistant's configurable identity.

The promise under test: renaming the assistant is a change to
``assistant.display_name`` and nothing else - no Python, no other
configuration - and no runtime code carries a name of its own.
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from core.status import ConsoleStatusReporter, SessionInfo
from speech.wakeword import TextWakeWordDetector, create_wake_word_detector
from utils.config import DEFAULT_ASSISTANT_NAME, AssistantSettings, load_config
from utils.startup import DEFAULT_LAUNCHER_STEM, StartupIntegration

BASE_SETTINGS = """
speech: {{engine: console}}
tts: {{engine: console}}
wake_word: {{engine: text}}
logging: {{directory: "{root}/logs", console: false}}
security: {{allowed_path_roots: ["{root}"]}}
{assistant}
"""


def build(tmp_path: Path, assistant_block: str):
    directory = tmp_path / "config"
    directory.mkdir(exist_ok=True)
    (tmp_path / "logs").mkdir(exist_ok=True)
    (directory / "settings.yaml").write_text(
        BASE_SETTINGS.format(root=tmp_path.as_posix(), assistant=assistant_block),
        encoding="utf-8",
    )
    (directory / "commands.yaml").write_text(
        'intents:\n  - name: open_target\n    patterns: ["open {target}"]\n',
        encoding="utf-8",
    )
    return load_config(directory, root_dir=tmp_path)


FRIDAY = """
assistant:
  display_name: Friday
  wake_words: [friday, hey friday, hello friday]
  greeting:
    startup: "{name} is online."
    shutdown: "Goodbye."
"""

JARVIS = """
assistant:
  display_name: Jarvis
  wake_words: [jarvis, hey jarvis, hello jarvis]
  greeting:
    startup: "{name} is online."
    shutdown: "Goodbye."
"""

NAME_ONLY = """
assistant:
  display_name: Athena
"""


# ---------------------------------------------------------------------------
# The documented shape
# ---------------------------------------------------------------------------


def test_the_shipped_identity_is_jarvis() -> None:
    """The default must not change when identity became configurable."""
    from utils.config import project_root

    config = load_config(project_root() / "config")

    assert config.assistant.display_name == "Jarvis"
    assert "jarvis" in config.wake_word.words
    assert config.assistant.startup_greeting == "Jarvis is online."
    assert config.assistant.shutdown_greeting == "Goodbye."


def test_renaming_changes_everything(tmp_path: Path) -> None:
    """The headline promise, in one assertion block."""
    config = build(tmp_path, FRIDAY)

    assert config.assistant.display_name == "Friday"
    assert config.wake_word.words == ("friday", "hey friday", "hello friday")
    assert config.assistant.startup_greeting == "Friday is online."
    assert (
        StartupIntegration(
            tmp_path, tmp_path, name=config.assistant.display_name
        ).launcher_path.name
        == "Friday.cmd"
    )


def test_the_display_name_alone_is_enough(tmp_path: Path) -> None:
    """`wake_words` is optional: the name itself becomes the wake word."""
    config = build(tmp_path, NAME_ONLY)

    assert config.wake_word.words == ("athena",)
    assert config.assistant.startup_greeting == "Athena is online."


@pytest.mark.parametrize("spoken", ["friday", "hey friday", "hello friday"])
def test_every_configured_wake_phrase_is_heard(tmp_path: Path, spoken: str) -> None:
    detector = create_wake_word_detector(build(tmp_path, FRIDAY).wake_word)

    match = detector.detect(f"{spoken} open youtube")

    assert match.detected, spoken
    assert match.command == "open youtube", spoken


def test_the_old_name_stops_working_after_a_rename(tmp_path: Path) -> None:
    detector = create_wake_word_detector(build(tmp_path, FRIDAY).wake_word)
    assert not detector.detect("jarvis open youtube")


def test_a_derived_wake_word_still_accepts_politeness(tmp_path: Path) -> None:
    """ "hey" and "hello" are default prefixes, so a bare name covers them."""
    detector = create_wake_word_detector(build(tmp_path, NAME_ONLY).wake_word)

    for spoken in ("athena", "hey athena", "hello athena"):
        assert detector.detect(f"{spoken} open youtube").command == "open youtube", spoken


# ---------------------------------------------------------------------------
# Multi-word wake phrases
# ---------------------------------------------------------------------------


def test_a_multi_word_phrase_is_stripped_whole() -> None:
    """Otherwise the leftover name would be parsed as part of the command."""
    settings = AssistantSettings(display_name="Friday", wake_words=("hey friday",))
    detector = TextWakeWordDetector(
        type(
            "W",
            (),
            {  # a minimal stand-in for WakeWordSettings
                "words": settings.spoken_wake_words,
                "prefixes": (),
                "fuzzy_threshold": 0.85,
                "require_wake_word": True,
                "strip_wake_word": True,
            },
        )()
    )

    match = detector.detect("hey friday open youtube")

    assert match.command == "open youtube"


def test_the_longest_phrase_wins(tmp_path: Path) -> None:
    detector = create_wake_word_detector(build(tmp_path, FRIDAY).wake_word)
    assert detector.detect("hey friday open youtube").command == "open youtube"


def test_a_mishearing_is_still_forgiven(tmp_path: Path) -> None:
    detector = create_wake_word_detector(build(tmp_path, JARVIS).wake_word)
    assert detector.detect("jervis open youtube").detected


# ---------------------------------------------------------------------------
# No hardcoded names in runtime code
# ---------------------------------------------------------------------------


#: Literals allowed to keep the project's own name.  These are namespaces and
#: package identity, which the brief explicitly puts out of scope.
_ALLOWED_NAME_LITERALS = frozenset(
    {
        "jarvis",  # the logger namespace: the package, not the assistant
        "jarvis.config",
        "jarviserror",  # an exported symbol name in __all__
    }
)


def test_no_runtime_module_hardcodes_an_assistant_name() -> None:
    """Identity belongs in configuration, not in source.

    Parsed rather than grepped, so docstrings and comments - which may keep the
    project's own name - are excluded precisely.  The logger namespace is
    allowed for the same reason: it names the package, not the assistant.
    """
    import ast

    from utils.config import project_root

    root = project_root()
    offenders: list[str] = []

    for package in ("core", "speech", "actions", "llm", "utils"):
        for path in sorted((root / package).glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))

            docstrings = {
                id(node.body[0].value)
                for node in ast.walk(tree)
                if isinstance(
                    node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
                )
                and node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            }

            for node in ast.walk(tree):
                if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                    continue
                if id(node) in docstrings:
                    continue
                if "jarvis" not in node.value.lower():
                    continue
                if node.value.lower() in _ALLOWED_NAME_LITERALS:
                    continue
                offenders.append(f"{path.name}:{node.lineno} -> {node.value!r}")

    assert offenders == [], f"hardcoded assistant name at: {offenders}"


def test_the_defaults_are_neutral() -> None:
    """With no configuration at all, nothing claims to be Jarvis."""
    assert AssistantSettings().display_name == DEFAULT_ASSISTANT_NAME
    assert "jarvis" not in DEFAULT_ASSISTANT_NAME.lower()
    assert "jarvis" not in DEFAULT_LAUNCHER_STEM.lower()
    assert SessionInfo().name == ""


# ---------------------------------------------------------------------------
# Phrases and back compatibility
# ---------------------------------------------------------------------------


def test_the_name_placeholder_is_substituted() -> None:
    settings = AssistantSettings(display_name="Friday", greeting="{name} reporting in.")
    assert settings.startup_greeting == "Friday reporting in."


def test_a_phrase_without_a_placeholder_is_untouched() -> None:
    settings = AssistantSettings(display_name="Friday", greeting="Online.")
    assert settings.startup_greeting == "Online."


def test_a_broken_phrase_does_not_stop_startup() -> None:
    settings = AssistantSettings(display_name="Friday", greeting="{nonsense} online.")
    assert settings.startup_greeting == "{nonsense} online."


def test_the_older_flat_shape_still_loads(tmp_path: Path) -> None:
    """`name:` and a flat `greeting:` predate the nested block."""
    config = build(
        tmp_path,
        '\nassistant:\n  name: Legacy\n  greeting: "Up and running."\n  farewell: "Bye."\n',
    )

    assert config.assistant.display_name == "Legacy"
    assert config.assistant.startup_greeting == "Up and running."
    assert config.assistant.shutdown_greeting == "Bye."
    assert config.wake_word.words == ("legacy",)


def test_the_wake_word_section_can_still_override(tmp_path: Path) -> None:
    directory = tmp_path / "config"
    directory.mkdir(exist_ok=True)
    (tmp_path / "logs").mkdir(exist_ok=True)
    (directory / "settings.yaml").write_text(
        BASE_SETTINGS.format(root=tmp_path.as_posix(), assistant=FRIDAY)
        + "\nwake_word:\n  words: [computer]\n",
        encoding="utf-8",
    )
    (directory / "commands.yaml").write_text("intents: []\n", encoding="utf-8")

    config = load_config(directory, root_dir=tmp_path)

    assert config.assistant.display_name == "Friday"
    assert config.wake_word.words == ("computer",)


def test_name_is_an_alias_for_display_name() -> None:
    assert AssistantSettings(display_name="Friday").name == "Friday"


# ---------------------------------------------------------------------------
# The identity reaches the console
# ---------------------------------------------------------------------------


def test_the_panel_shows_the_configured_name(tmp_path: Path) -> None:
    config = build(tmp_path, FRIDAY)
    stream = io.StringIO()
    session = SessionInfo(
        name=config.assistant.display_name,
        wake_word=config.wake_word.words[0].title(),
    )

    ConsoleStatusReporter(stream, emoji=False, session=session).ready(
        config.assistant.display_name
    )

    output = stream.getvalue()
    assert "Friday Online" in output
    assert "Friday" in output
    assert "Jarvis" not in output
