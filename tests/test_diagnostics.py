"""Tests for the self diagnostics command."""

from __future__ import annotations

import sys
import types
from dataclasses import replace

import pytest

from actions.diagnostics import collect_diagnostics, diagnostics
from core.dispatcher import ExecutionContext
from core.models import Action, ActionType


@pytest.fixture
def fake_microphones(monkeypatch: pytest.MonkeyPatch):
    """Install a ``speech_recognition`` stub reporting two devices."""

    def install(names: list[str] | None = None, *, explode: bool = False):
        module = types.ModuleType("speech_recognition")

        class Microphone:
            @staticmethod
            def list_microphone_names() -> list[str]:
                if explode:
                    raise OSError("audio subsystem is down")
                return names if names is not None else ["Realtek Mic", "USB Headset"]

        module.Microphone = Microphone  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "speech_recognition", module)

    return install


def action() -> Action:
    return Action(ActionType.DIAGNOSTICS, {}, "Run self diagnostics")


def check(report, name: str):
    return next(item for item in report.checks if item.name == name)


def voice_context(context: ExecutionContext) -> ExecutionContext:
    """The shared fixture is in console mode; diagnostics of audio needs voice."""
    context.config = replace(
        context.config, speech=replace(context.config.speech, engine="speech_recognition")
    )
    return context


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------


def test_reports_configured_counts(context: ExecutionContext) -> None:
    report = collect_diagnostics(context)

    assert "2 configured" in check(report, "Projects").detail
    assert "1 configured" in check(report, "Workspaces").detail
    assert "3 configured" in check(report, "Applications").detail


def test_reports_the_engines(context: ExecutionContext) -> None:
    report = collect_diagnostics(context)

    assert check(report, "Voice engine").detail == "console"
    assert check(report, "Wake word").detail == "jarvis"


def test_console_mode_does_not_require_a_microphone(context: ExecutionContext) -> None:
    microphone = check(collect_diagnostics(context), "Microphone")
    assert microphone.ok and "console" in microphone.detail


def test_default_microphone_is_reported(
    context: ExecutionContext, fake_microphones
) -> None:
    fake_microphones()
    microphone = check(collect_diagnostics(voice_context(context)), "Microphone")

    assert microphone.ok
    assert "2 device(s)" in microphone.detail


def test_a_specific_device_index_is_named(
    context: ExecutionContext, fake_microphones
) -> None:
    fake_microphones()
    context = voice_context(context)
    context.config = replace(
        context.config, speech=replace(context.config.speech, device_index=1)
    )

    microphone = check(collect_diagnostics(context), "Microphone")

    assert microphone.ok and "USB Headset" in microphone.detail


def test_an_out_of_range_device_index_fails(
    context: ExecutionContext, fake_microphones
) -> None:
    fake_microphones()
    context = voice_context(context)
    context.config = replace(
        context.config, speech=replace(context.config.speech, device_index=9)
    )

    microphone = check(collect_diagnostics(context), "Microphone")

    assert not microphone.ok
    assert "out of range" in microphone.detail


def test_no_input_devices_fails(context: ExecutionContext, fake_microphones) -> None:
    fake_microphones([])
    microphone = check(collect_diagnostics(voice_context(context)), "Microphone")
    assert not microphone.ok


def test_a_broken_audio_stack_fails_gracefully(
    context: ExecutionContext, fake_microphones
) -> None:
    fake_microphones(explode=True)
    microphone = check(collect_diagnostics(voice_context(context)), "Microphone")
    assert not microphone.ok and "could not enumerate" in microphone.detail


def test_piper_without_a_model_fails(context: ExecutionContext) -> None:
    context.config = replace(
        context.config, tts=replace(context.config.tts, engine="piper")
    )
    speaker = check(collect_diagnostics(context), "Speaker")

    assert not speaker.ok and "no model" in speaker.detail


def test_piper_with_a_missing_voice_model_file_fails(
    context: ExecutionContext, tmp_path
) -> None:
    from utils.config import PiperSettings

    context.config = replace(
        context.config,
        tts=replace(
            context.config.tts,
            engine="piper",
            piper=PiperSettings(model=str(tmp_path / "missing.onnx")),
        ),
    )
    speaker = check(collect_diagnostics(context), "Speaker")

    assert not speaker.ok and "voice model not found" in speaker.detail


def test_piper_with_an_unreachable_executable_fails(
    context: ExecutionContext, tmp_path
) -> None:
    from utils.config import PiperSettings

    model = tmp_path / "voice.onnx"
    model.write_bytes(b"")
    context.config = replace(
        context.config,
        tts=replace(
            context.config.tts,
            engine="piper",
            piper=PiperSettings(executable="no-such-piper.exe", model=str(model)),
        ),
    )
    speaker = check(collect_diagnostics(context), "Speaker")

    assert not speaker.ok and "executable not found" in speaker.detail


def test_piper_with_a_reachable_model_and_executable_succeeds(
    context: ExecutionContext, tmp_path
) -> None:
    from utils.config import PiperSettings

    model = tmp_path / "voice.onnx"
    model.write_bytes(b"")
    executable = tmp_path / "piper.exe"
    executable.write_bytes(b"")
    context.config = replace(
        context.config,
        tts=replace(
            context.config.tts,
            engine="piper",
            piper=PiperSettings(executable=str(executable), model=str(model)),
        ),
    )
    speaker = check(collect_diagnostics(context), "Speaker")

    assert speaker.ok


def test_whisper_engine_without_the_package_fails(
    context: ExecutionContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "faster_whisper", None)  # simulate "not installed"
    context.config = replace(
        context.config, speech=replace(context.config.speech, engine="whisper")
    )
    engine = check(collect_diagnostics(context), "Speech engine")

    assert not engine.ok and "faster-whisper" in engine.detail


def test_whisper_engine_reports_the_configured_model(
    context: ExecutionContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "faster_whisper", types.ModuleType("faster_whisper"))
    context.config = replace(
        context.config, speech=replace(context.config.speech, engine="whisper")
    )

    engine = check(collect_diagnostics(context), "Speech engine")

    assert engine.ok
    assert "base.en" in engine.detail and "cpu" in engine.detail


def test_openwakeword_engine_without_the_package_fails(
    context: ExecutionContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "openwakeword", None)  # simulate "not installed"
    context.config = replace(
        context.config, wake_word=replace(context.config.wake_word, engine="openwakeword")
    )
    wake_word = check(collect_diagnostics(context), "Wake word")

    assert not wake_word.ok and "openwakeword" in wake_word.detail


def test_openwakeword_engine_reports_the_configured_models(
    context: ExecutionContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "openwakeword", types.ModuleType("openwakeword"))
    context.config = replace(
        context.config,
        wake_word=replace(
            context.config.wake_word, engine="openwakeword", words=("hey_computer",)
        ),
    )

    wake_word = check(collect_diagnostics(context), "Wake word")

    assert wake_word.ok and "hey_computer" in wake_word.detail


def test_disabled_tts_is_not_a_failure(context: ExecutionContext) -> None:
    context.config = replace(context.config, tts=replace(context.config.tts, enabled=False))
    assert check(collect_diagnostics(context), "Speaker").ok


def test_configuration_health_is_reported(context: ExecutionContext) -> None:
    assert check(collect_diagnostics(context), "Configuration").ok


def test_broken_configuration_is_reported(context: ExecutionContext) -> None:
    from utils.config import DefaultsConfig

    context.config = replace(context.config, defaults=DefaultsConfig(project="nope"))
    configuration = check(collect_diagnostics(context), "Configuration")

    assert not configuration.ok and "error" in configuration.detail


def test_background_processes_are_counted(context: ExecutionContext) -> None:
    assert check(collect_diagnostics(context), "Background processes").detail == "0 running"


def test_learning_with_no_layer_configured(context: ExecutionContext) -> None:
    learning = check(collect_diagnostics(context), "Learning")
    assert learning.ok and "no learning layer" in learning.detail


def test_learning_reports_counts(context: ExecutionContext, tmp_path) -> None:
    from core.config_service import ConfigService
    from core.learning import LearningService
    from core.memory import MemoryService

    service = ConfigService(
        db_path=tmp_path / "friday.db",
        config_dir=tmp_path / "missing",
        root_dir=tmp_path,
    )
    memory = MemoryService(service.connection)
    memory.remember_fact(
        "learning:application:notion", "notion.exe", category="learned_application"
    )
    context.learning = LearningService(service, memory)

    learning = check(collect_diagnostics(context), "Learning")
    assert learning.ok and "1 learned" in learning.detail


# ---------------------------------------------------------------------------
# The action
# ---------------------------------------------------------------------------


def test_the_action_offers_a_short_summary(context: ExecutionContext, speaker) -> None:
    """The handler tags the result; the assistant does the talking."""
    result = diagnostics(action(), context)

    assert result.success
    assert result.spoken_success, "diagnostics must offer something to say"
    assert speaker.said == [], "handlers must never speak directly"
    assert len(result.spoken_success) < 300, "the spoken summary must stay brief"


def test_the_summary_mentions_counts(context: ExecutionContext, speaker) -> None:
    spoken = diagnostics(action(), context).spoken_success
    assert "2 projects" in spoken
    assert "1 workspaces" in spoken


def test_the_action_reports_problems_without_failing(
    context: ExecutionContext, speaker, fake_microphones
) -> None:
    """The command worked - it is the system that has a problem."""
    fake_microphones([])
    result = diagnostics(action(), voice_context(context))

    assert result.success
    assert result.data["healthy"] is False
    assert "Microphone" in result.spoken_success


def test_the_result_carries_structured_data(context: ExecutionContext) -> None:
    result = diagnostics(action(), context)

    names = {item["name"] for item in result.data["checks"]}
    assert {"Microphone", "Speaker", "Configuration", "Projects"} <= names


def test_report_renders_a_table(context: ExecutionContext) -> None:
    rendered = collect_diagnostics(context).render()
    assert "Projects" in rendered and "\n" in rendered


def test_diagnostics_is_reachable_by_voice(parser, planner) -> None:
    """The whole point: "jarvis diagnostics" must produce the action."""
    plan = planner.plan(parser.parse("diagnostics"))
    assert [a.action_type for a in plan] == [ActionType.DIAGNOSTICS]


# ---------------------------------------------------------------------------
# Engine resolution (v1.0): diagnostics reports the engine actually running
# ---------------------------------------------------------------------------


def test_diagnostics_reports_the_resolved_speech_engine_not_the_configured_one(
    context: ExecutionContext,
) -> None:
    """context.config is already resolved by ConfigService (core.engines) by
    the time diagnostics ever sees it - so a machine without faster-whisper
    must report the *active* engine (speech_recognition/google) as healthy,
    not a failed whisper check."""
    from dataclasses import replace

    context.config = replace(
        context.config, speech=replace(context.config.speech, engine="speech_recognition")
    )
    engine = check(collect_diagnostics(context), "Speech engine")
    assert engine.ok and "speech_recognition" in engine.detail
