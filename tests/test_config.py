"""Tests for the configuration loader."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.models import ConfigurationError
from utils.config import AppConfig, load_config, project_root


def test_loads_every_section(config: AppConfig) -> None:
    assert config.assistant.name == "Jarvis"
    assert config.speech.engine == "console"
    assert config.tts.engine == "console"
    assert config.wake_word.words == ("jarvis",)
    assert config.execution.port_poll_interval == pytest.approx(0.1)
    assert "npm" in config.security.allowed_commands


def test_paths_are_expanded_and_absolute(config: AppConfig) -> None:
    assert config.projects["backend"].path.is_absolute()
    assert config.folders["downloads"].path.is_absolute()
    assert config.logging.directory.is_absolute()


def test_relative_paths_resolve_against_the_root(
    config_dir: Path, workspace_root: Path
) -> None:
    (config_dir / "commands.yaml").write_text(
        'projects:\n  demo:\n    path: "Projects/Backend"\n', encoding="utf-8"
    )
    loaded = load_config(config_dir, root_dir=workspace_root)
    assert loaded.projects["demo"].path == workspace_root / "Projects" / "Backend"


def test_environment_variables_are_expanded(
    config_dir: Path, workspace_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JARVIS_TEST_HOME", str(workspace_root / "Downloads"))
    (config_dir / "commands.yaml").write_text(
        'folders:\n  dl:\n    path: "%JARVIS_TEST_HOME%"\n', encoding="utf-8"
    )
    loaded = load_config(config_dir, root_dir=workspace_root)
    assert loaded.folders["dl"].path == workspace_root / "Downloads"


def test_projects_expose_start_command_and_port(config: AppConfig) -> None:
    backend = config.projects["backend"]
    assert backend.start == "npm run dev"
    assert backend.port == 8000
    assert backend.browser == "http://localhost:8000"
    assert backend.test_command == "npm test"


def test_intents_are_loaded_with_defaults(config: AppConfig) -> None:
    routine = next(item for item in config.intents if item.name == "routine")
    assert routine.defaults == {"routine": "work"}


@pytest.mark.parametrize(
    ("spoken", "expected"),
    [
        ("vs code", "vscode"),
        ("VS Code", "vscode"),
        ("editor", "vscode"),
        ("chrome", "chrome"),
        ("browser", "chrome"),
    ],
)
def test_application_lookup_is_fuzzy(config: AppConfig, spoken: str, expected: str) -> None:
    application = config.find_application(spoken)
    assert application is not None
    assert application.name == expected


@pytest.mark.parametrize("spoken", ["backend", "back end", "api", "Backend"])
def test_project_lookup_is_fuzzy(config: AppConfig, spoken: str) -> None:
    project = config.find_project(spoken)
    assert project is not None and project.name == "backend"


def test_unknown_lookup_returns_none(config: AppConfig) -> None:
    assert config.find_project("photoshop") is None
    assert config.find_application("nonexistent tool") is None


def test_find_location_prefers_projects(config: AppConfig) -> None:
    assert config.find_location("backend") == config.projects["backend"].path
    assert config.find_location("downloads") == config.folders["downloads"].path


def test_routines_are_loaded(config: AppConfig) -> None:
    routine = config.routines["work"]
    assert routine.projects == ("backend",)
    assert routine.applications == ("chrome",)
    assert routine.done_message == "All set."


def test_defaults_section(config: AppConfig) -> None:
    assert config.defaults.project == "backend"
    assert config.defaults.terminal_path is not None


def test_speech_key_aliases_are_accepted(config_dir: Path, workspace_root: Path) -> None:
    """The short spellings people reach for map onto the canonical settings."""
    (config_dir / "settings.yaml").write_text(
        "speech:\n"
        "  engine: google\n"
        "  wake_word: computer\n"
        "  timeout: 3.5\n"
        "  phrase_time_limit: 7\n"
        "  ambient_duration: 2\n",
        encoding="utf-8",
    )
    loaded = load_config(config_dir, root_dir=workspace_root)

    # `engine: google` means "SpeechRecognition, Google backend".
    assert loaded.speech.engine == "speech_recognition"
    assert loaded.speech.recognizer == "google"
    assert loaded.speech.listen_timeout == pytest.approx(3.5)
    assert loaded.speech.phrase_time_limit == pytest.approx(7.0)
    assert loaded.speech.calibration_seconds == pytest.approx(2.0)
    assert loaded.wake_word.words == ("computer",)


def test_engine_whisper_still_means_faster_whisper(
    config_dir: Path, workspace_root: Path
) -> None:
    """`whisper` is both an engine and a backend - the engine meaning wins."""
    (config_dir / "settings.yaml").write_text(
        "speech:\n  engine: whisper\n", encoding="utf-8"
    )
    loaded = load_config(config_dir, root_dir=workspace_root)

    assert loaded.speech.engine == "whisper"


def test_engine_none_is_a_valid_choice(config_dir: Path, workspace_root: Path) -> None:
    """No audio input at all - the assistant runs on typed commands alone."""
    (config_dir / "settings.yaml").write_text("speech:\n  engine: none\n", encoding="utf-8")
    loaded = load_config(config_dir, root_dir=workspace_root)

    assert loaded.speech.engine == "none"


def test_canonical_keys_win_over_aliases(config_dir: Path, workspace_root: Path) -> None:
    (config_dir / "settings.yaml").write_text(
        "speech:\n  listen_timeout: 9\n  timeout: 1\n", encoding="utf-8"
    )
    loaded = load_config(config_dir, root_dir=workspace_root)

    assert loaded.speech.listen_timeout == pytest.approx(9.0)


def test_wake_word_section_still_works(config_dir: Path, workspace_root: Path) -> None:
    (config_dir / "settings.yaml").write_text(
        "wake_word:\n  words: [computer, hal]\n  fuzzy_threshold: 0.9\n", encoding="utf-8"
    )
    loaded = load_config(config_dir, root_dir=workspace_root)

    assert loaded.wake_word.words == ("computer", "hal")
    assert loaded.wake_word.fuzzy_threshold == pytest.approx(0.9)


def test_whisper_shorthand_keys_are_accepted(
    config_dir: Path, workspace_root: Path
) -> None:
    """`speech.model` / `.device` / `.compute_type` are shorthand for
    `speech.whisper.*`, matching config/settings.yaml's documented example."""
    (config_dir / "settings.yaml").write_text(
        "speech:\n"
        "  engine: whisper\n"
        "  model: small.en\n"
        "  device: auto\n"
        "  compute_type: auto\n",
        encoding="utf-8",
    )
    loaded = load_config(config_dir, root_dir=workspace_root)

    assert loaded.speech.whisper.model_size == "small.en"
    assert loaded.speech.whisper.device == "auto"
    assert loaded.speech.whisper.compute_type == "auto"


def test_whisper_nested_keys_win_over_shorthand(
    config_dir: Path, workspace_root: Path
) -> None:
    (config_dir / "settings.yaml").write_text(
        "speech:\n"
        "  engine: whisper\n"
        "  model: small.en\n"
        "  whisper:\n"
        "    model_size: tiny.en\n",
        encoding="utf-8",
    )
    loaded = load_config(config_dir, root_dir=workspace_root)

    assert loaded.speech.whisper.model_size == "tiny.en"


def test_whisper_defaults_when_unconfigured(config: AppConfig) -> None:
    assert config.speech.whisper.model_size == "base.en"


def test_tts_model_shorthand_maps_to_piper_model(
    config_dir: Path, workspace_root: Path
) -> None:
    (config_dir / "settings.yaml").write_text(
        "tts:\n  engine: piper\n  model: voices/en_US.onnx\n", encoding="utf-8"
    )
    loaded = load_config(config_dir, root_dir=workspace_root)

    assert loaded.tts.piper.model == "voices/en_US.onnx"


def test_tts_nested_piper_model_wins_over_shorthand(
    config_dir: Path, workspace_root: Path
) -> None:
    (config_dir / "settings.yaml").write_text(
        "tts:\n"
        "  engine: piper\n"
        "  model: voices/wrong.onnx\n"
        "  piper:\n"
        "    model: voices/right.onnx\n",
        encoding="utf-8",
    )
    loaded = load_config(config_dir, root_dir=workspace_root)

    assert loaded.tts.piper.model == "voices/right.onnx"


def test_wake_word_openwakeword_engine(config_dir: Path, workspace_root: Path) -> None:
    (config_dir / "settings.yaml").write_text(
        "wake_word:\n  engine: openwakeword\n  words: [hey_computer]\n  threshold: 0.7\n",
        encoding="utf-8",
    )
    loaded = load_config(config_dir, root_dir=workspace_root)

    assert loaded.wake_word.engine == "openwakeword"
    assert loaded.wake_word.words == ("hey_computer",)
    assert loaded.wake_word.threshold == pytest.approx(0.7)


def test_wake_word_threshold_default(config: AppConfig) -> None:
    assert config.wake_word.threshold == pytest.approx(0.5)


def test_ollama_defaults(config: AppConfig) -> None:
    # The hermetic test config disables it (no test may reach a real daemon);
    # everything else keeps the documented, spec-matching defaults.
    assert config.ollama.enabled is False
    assert config.ollama.host == "http://localhost:11434"
    assert config.ollama.model == "qwen3:4b"
    assert config.ollama.timeout == pytest.approx(60.0)


def test_ollama_section_is_loaded(config_dir: Path, workspace_root: Path) -> None:
    (config_dir / "settings.yaml").write_text(
        "ollama:\n"
        "  enabled: true\n"
        "  host: http://192.168.1.10:11434\n"
        "  model: llama3.2\n"
        "  timeout: 45\n",
        encoding="utf-8",
    )
    loaded = load_config(config_dir, root_dir=workspace_root)

    assert loaded.ollama.enabled is True
    assert loaded.ollama.host == "http://192.168.1.10:11434"
    assert loaded.ollama.model == "llama3.2"
    assert loaded.ollama.timeout == pytest.approx(45.0)


def test_learning_defaults(config: AppConfig) -> None:
    assert config.learning.enabled is True
    assert config.learning.search_roots == ()


def test_learning_section_is_loaded(config_dir: Path, workspace_root: Path) -> None:
    (config_dir / "settings.yaml").write_text(
        "learning:\n  enabled: false\n  search_roots: [C:/Dev, D:/Projects]\n",
        encoding="utf-8",
    )
    loaded = load_config(config_dir, root_dir=workspace_root)

    assert loaded.learning.enabled is False
    assert loaded.learning.search_roots == ("C:/Dev", "D:/Projects")


def test_a_bad_engine_alias_is_still_rejected(
    config_dir: Path, workspace_root: Path
) -> None:
    (config_dir / "settings.yaml").write_text(
        "speech:\n  engine: telepathy\n", encoding="utf-8"
    )
    with pytest.raises(ConfigurationError, match="must be one of"):
        load_config(config_dir, root_dir=workspace_root)


def test_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="not found"):
        load_config(tmp_path / "missing")


def test_invalid_yaml_raises(config_dir: Path, workspace_root: Path) -> None:
    (config_dir / "settings.yaml").write_text("speech: [unclosed\n", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="not valid YAML"):
        load_config(config_dir, root_dir=workspace_root)


def test_unknown_engine_is_rejected(config_dir: Path, workspace_root: Path) -> None:
    (config_dir / "settings.yaml").write_text(
        "tts:\n  engine: festival\n", encoding="utf-8"
    )
    with pytest.raises(ConfigurationError, match="must be one of"):
        load_config(config_dir, root_dir=workspace_root)


def test_project_without_path_is_rejected(config_dir: Path, workspace_root: Path) -> None:
    (config_dir / "commands.yaml").write_text(
        "projects:\n  broken:\n    start: npm run dev\n", encoding="utf-8"
    )
    with pytest.raises(ConfigurationError, match="'path' is required"):
        load_config(config_dir, root_dir=workspace_root)


def test_intent_without_patterns_is_rejected(
    config_dir: Path, workspace_root: Path
) -> None:
    (config_dir / "commands.yaml").write_text(
        "intents:\n  - name: broken\n", encoding="utf-8"
    )
    with pytest.raises(ConfigurationError, match="at least one pattern"):
        load_config(config_dir, root_dir=workspace_root)


def test_wrong_type_is_rejected(config_dir: Path, workspace_root: Path) -> None:
    (config_dir / "settings.yaml").write_text(
        "logging:\n  max_bytes: not-a-number\n", encoding="utf-8"
    )
    with pytest.raises(ConfigurationError, match="must be an integer"):
        load_config(config_dir, root_dir=workspace_root)


def test_shipped_configuration_is_valid() -> None:
    """The configuration committed to the repository must always load."""
    shipped = load_config(project_root() / "config")
    assert shipped.applications, "no applications configured"
    assert shipped.intents, "no intents configured"
    assert shipped.security.allowed_commands, "command allow list is empty"


def test_command_allow_list_ignores_extensions(config: AppConfig) -> None:
    assert config.security.is_command_allowed("npm")
    assert config.security.is_command_allowed("npm.cmd")
    assert config.security.is_command_allowed(r"C:\tools\python.exe")
    assert not config.security.is_command_allowed("format")


# ---------------------------------------------------------------------------
# Writable-root resolution (v1.0 packaging)
# ---------------------------------------------------------------------------


def test_user_data_root_is_the_project_root_from_a_source_checkout() -> None:
    from utils.config import project_root, user_data_root

    assert user_data_root() == project_root()


def test_user_data_root_moves_out_of_the_bundle_when_frozen(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Installed under Program Files the bundle is read-only, so the database
    and logs must not resolve inside it."""
    from utils import config as config_module

    monkeypatch.setattr(config_module.sys, "frozen", True, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    root = config_module.user_data_root()
    assert root == tmp_path / "Friday"
    assert config_module.project_root() not in root.parents


def test_a_relative_log_directory_follows_the_writable_root(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, config_dir: Path, workspace_root: Path
) -> None:
    from utils import config as config_module

    (config_dir / "settings.yaml").write_text(
        "logging:\n  directory: logs\n", encoding="utf-8"
    )
    monkeypatch.setattr(config_module.sys, "frozen", True, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    loaded = load_config(config_dir, root_dir=workspace_root)
    assert loaded.logging.directory == tmp_path / "Friday" / "logs"


def test_an_absolute_log_directory_still_wins(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, config_dir: Path, workspace_root: Path
) -> None:
    from utils import config as config_module

    explicit = tmp_path / "elsewhere"
    (config_dir / "settings.yaml").write_text(
        f'logging:\n  directory: "{explicit.as_posix()}"\n', encoding="utf-8"
    )
    monkeypatch.setattr(config_module.sys, "frozen", True, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    assert load_config(config_dir, root_dir=workspace_root).logging.directory == explicit


def test_voice_trace_is_off_by_default(config_dir: Path, workspace_root: Path) -> None:
    assert load_config(config_dir, root_dir=workspace_root).logging.voice_trace is False


def test_voice_trace_can_be_turned_on(config_dir: Path, workspace_root: Path) -> None:
    """The flag `speech/trace.py` has always documented but never had: shows
    the per-turn voice timeline without turning everything up to DEBUG."""
    (config_dir / "settings.yaml").write_text(
        "logging:\n  voice_trace: true\n", encoding="utf-8"
    )

    assert load_config(config_dir, root_dir=workspace_root).logging.voice_trace is True
