"""Tests for continuous voice mode.

The microphone and the recogniser are faked at the ``speech_recognition``
module boundary, so the real capture/transcribe/recover logic runs while no
audio hardware is touched.
"""

from __future__ import annotations

import io
import sys
import types
from typing import Any, ClassVar

import pytest

from core.assistant import Assistant
from core.dispatcher import Dispatcher, ExecutionContext
from core.executor import AutoApproveConfirmation, ExecutionEngine
from core.feedback import TemplateFeedbackComposer
from core.models import ActionResult, ActionType, SpeechError
from core.parser import create_parser
from core.planner import RuleBasedPlanner
from core.status import ConsoleStatusReporter
from speech.listen import SpeechRecognitionListener, Transcript, create_listener
from speech.wakeword import TextWakeWordDetector
from utils.config import AppConfig, SpeechSettings

# ---------------------------------------------------------------------------
# A fake `speech_recognition` module
# ---------------------------------------------------------------------------


class _WaitTimeoutError(Exception):
    pass


class _UnknownValueError(Exception):
    pass


class _RequestError(Exception):
    pass


class FakeMicrophone:
    """Context-manager microphone that can be told to break."""

    instances: ClassVar[list[FakeMicrophone]] = []

    def __init__(self, device_index: int | None = None) -> None:
        self.device_index = device_index
        self.opened = 0
        self.fail_on_enter = False
        FakeMicrophone.instances.append(self)

    def __enter__(self) -> FakeMicrophone:
        if self.fail_on_enter:
            raise OSError("device disconnected")
        self.opened += 1
        return self

    def __exit__(self, *args: object) -> None:
        return None


class FakeRecognizer:
    """Replays a script of capture results and transcription results."""

    def __init__(self) -> None:
        self.energy_threshold = 0
        self.dynamic_energy_threshold = False
        self.pause_threshold = 0.0
        self.calibrations = 0
        self.captures: list[Any] = []
        self.transcriptions: list[Any] = []
        self.listen_kwargs: list[dict[str, Any]] = []

    def adjust_for_ambient_noise(self, source: Any, duration: float = 1.0) -> None:
        self.calibrations += 1
        self.energy_threshold = 250

    def listen(self, source: Any, **kwargs: Any) -> Any:
        self.listen_kwargs.append(kwargs)
        if not self.captures:
            raise _WaitTimeoutError
        outcome = self.captures.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def recognize_google(self, audio: Any, language: str = "en-US") -> str:
        if not self.transcriptions:
            raise _UnknownValueError
        outcome = self.transcriptions.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def recognize_sphinx(self, audio: Any) -> str:
        return self.recognize_google(audio)

    def recognize_whisper(self, audio: Any, language: str = "en") -> str:
        return self.recognize_google(audio)


@pytest.fixture
def fake_sr(monkeypatch: pytest.MonkeyPatch) -> FakeRecognizer:
    """Install a fake ``speech_recognition`` module."""
    FakeMicrophone.instances.clear()
    recognizer = FakeRecognizer()

    module = types.ModuleType("speech_recognition")
    module.Recognizer = lambda: recognizer  # type: ignore[attr-defined]
    module.Microphone = FakeMicrophone  # type: ignore[attr-defined]
    module.WaitTimeoutError = _WaitTimeoutError  # type: ignore[attr-defined]
    module.UnknownValueError = _UnknownValueError  # type: ignore[attr-defined]
    module.RequestError = _RequestError  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "speech_recognition", module)
    return recognizer


VOICE_SETTINGS = SpeechSettings(
    engine="speech_recognition",
    recognizer="google",
    energy_threshold=321,
    pause_threshold=0.9,
    listen_timeout=4.0,
    phrase_time_limit=8.0,
    calibration_seconds=1.0,
)


# ---------------------------------------------------------------------------
# Microphone setup
# ---------------------------------------------------------------------------


def test_start_configures_the_recognizer_from_settings(fake_sr: FakeRecognizer) -> None:
    SpeechRecognitionListener(VOICE_SETTINGS).start()

    assert fake_sr.energy_threshold == 250  # overwritten by calibration
    assert fake_sr.dynamic_energy_threshold is True
    assert fake_sr.pause_threshold == 0.9


def test_start_adjusts_for_ambient_noise(fake_sr: FakeRecognizer) -> None:
    SpeechRecognitionListener(VOICE_SETTINGS).start()
    assert fake_sr.calibrations == 1


def test_calibration_can_be_switched_off(fake_sr: FakeRecognizer) -> None:
    from dataclasses import replace

    SpeechRecognitionListener(replace(VOICE_SETTINGS, calibration_seconds=0)).start()
    assert fake_sr.calibrations == 0


def test_listen_passes_the_configured_timeouts(fake_sr: FakeRecognizer) -> None:
    listener = SpeechRecognitionListener(VOICE_SETTINGS)
    listener.start()
    fake_sr.captures.append(object())
    fake_sr.transcriptions.append("jarvis open downloads")

    listener.listen()

    assert fake_sr.listen_kwargs[0] == {"timeout": 4.0, "phrase_time_limit": 8.0}


def test_start_is_idempotent(fake_sr: FakeRecognizer) -> None:
    listener = SpeechRecognitionListener(VOICE_SETTINGS)
    listener.start()
    listener.start()
    assert len(FakeMicrophone.instances) == 1


@pytest.mark.parametrize(
    "failure",
    [
        OSError("no default input device"),  # device busy or absent
        AssertionError("Device index out of range"),  # bad speech.device_index
        AttributeError("Could not find PyAudio"),  # dependency missing
    ],
)
def test_microphone_problems_become_speech_errors(
    fake_sr: FakeRecognizer, monkeypatch: pytest.MonkeyPatch, failure: BaseException
) -> None:
    """SpeechRecognition reports device problems three different ways."""

    def explode(device_index: int | None = None) -> FakeMicrophone:
        raise failure

    monkeypatch.setattr(sys.modules["speech_recognition"], "Microphone", explode)

    with pytest.raises(SpeechError, match="No microphone available"):
        SpeechRecognitionListener(VOICE_SETTINGS).start()


# ---------------------------------------------------------------------------
# Transcription outcomes
# ---------------------------------------------------------------------------


def test_recognized_speech_is_returned(fake_sr: FakeRecognizer) -> None:
    listener = SpeechRecognitionListener(VOICE_SETTINGS)
    listener.start()
    fake_sr.captures.append(object())
    fake_sr.transcriptions.append("  Jarvis open downloads  ")

    transcript = listener.listen()

    assert transcript.text == "Jarvis open downloads"
    assert transcript.engine == "google"
    assert not transcript.error


def test_silence_returns_an_empty_transcript_without_an_error(
    fake_sr: FakeRecognizer,
) -> None:
    """A quiet room is not a failure - the loop just keeps waiting."""
    listener = SpeechRecognitionListener(VOICE_SETTINGS)
    listener.start()

    transcript = listener.listen()

    assert not transcript
    assert transcript.error == ""


def test_unintelligible_speech_is_reported(fake_sr: FakeRecognizer) -> None:
    listener = SpeechRecognitionListener(VOICE_SETTINGS)
    listener.start()
    fake_sr.captures.append(object())
    fake_sr.transcriptions.append(_UnknownValueError())

    transcript = listener.listen()

    assert not transcript
    assert "did not catch that" in transcript.error


def test_network_failure_is_reported_not_raised(fake_sr: FakeRecognizer) -> None:
    listener = SpeechRecognitionListener(VOICE_SETTINGS)
    listener.start()
    fake_sr.captures.append(object())
    fake_sr.transcriptions.append(_RequestError("recognition connection failed"))

    transcript = listener.listen()

    assert not transcript
    assert "Speech service unavailable" in transcript.error


def test_device_failure_becomes_a_speech_error(fake_sr: FakeRecognizer) -> None:
    listener = SpeechRecognitionListener(VOICE_SETTINGS)
    listener.start()
    FakeMicrophone.instances[0].fail_on_enter = True

    with pytest.raises(SpeechError, match="Microphone error"):
        listener.listen()


def test_factory_builds_the_speech_recognition_listener() -> None:
    assert isinstance(create_listener(VOICE_SETTINGS), SpeechRecognitionListener)


# ---------------------------------------------------------------------------
# The continuous loop
# ---------------------------------------------------------------------------


class ScriptedVoiceListener:
    """Yields a scripted sequence of transcripts and errors."""

    def __init__(self, *outcomes: object) -> None:
        self._outcomes = list(outcomes)
        self.started = False
        self.stopped = False
        self.recalibrations = 0

    def start(self) -> None:
        self.started = True

    def listen(self) -> Transcript:
        if not self._outcomes:
            return Transcript()
        outcome = self._outcomes.pop(0)
        # BaseException, not Exception: KeyboardInterrupt is not an Exception.
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome if isinstance(outcome, Transcript) else Transcript(text=str(outcome))

    def recalibrate(self) -> None:
        self.recalibrations += 1

    def stop(self) -> None:
        self.stopped = True


def build_assistant(
    config: AppConfig, speaker: Any, listener: Any, **kwargs: Any
) -> tuple[Assistant, list[ActionType]]:
    executed: list[ActionType] = []
    dispatcher = Dispatcher()
    for action_type in ActionType:
        dispatcher.register(
            action_type,
            lambda a, c: (executed.append(a.action_type), ActionResult.ok(a))[1],
        )
    assistant = Assistant(
        config,
        listener=listener,
        wake_word=TextWakeWordDetector(config.wake_word),
        parser=create_parser(config),
        planner=RuleBasedPlanner(config),
        engine=ExecutionEngine(
            dispatcher,
            ExecutionContext(config=config, speaker=speaker),
            confirmations=AutoApproveConfirmation(),
        ),
        speaker=speaker,
        feedback=TemplateFeedbackComposer(config),
        **kwargs,
    )
    return assistant, executed


def test_loop_keeps_listening_across_several_commands(
    config: AppConfig, speaker: Any
) -> None:
    listener = ScriptedVoiceListener(
        "jarvis open downloads",
        Transcript(),  # silence
        "jarvis system status",
        "jarvis goodbye",
    )
    assistant, executed = build_assistant(config, speaker, listener)

    assistant.run_forever()

    assert executed == [ActionType.OPEN_FOLDER, ActionType.SYSTEM_STATUS]
    assert listener.started and listener.stopped


def test_speech_without_the_wake_word_is_ignored(config: AppConfig, speaker: Any) -> None:
    listener = ScriptedVoiceListener("open downloads", "what time is it", "jarvis goodbye")
    assistant, executed = build_assistant(config, speaker, listener)

    assistant.run_forever()

    assert executed == []


def test_unintelligible_speech_does_not_stop_the_loop(
    config: AppConfig, speaker: Any
) -> None:
    listener = ScriptedVoiceListener(
        Transcript(error="I did not catch that."),
        "jarvis open downloads",
        "jarvis goodbye",
    )
    assistant, executed = build_assistant(config, speaker, listener)

    assistant.run_forever()

    assert executed == [ActionType.OPEN_FOLDER]


def test_network_failure_does_not_stop_the_loop(config: AppConfig, speaker: Any) -> None:
    listener = ScriptedVoiceListener(
        Transcript(error="Speech service unavailable (connection failed)."),
        "jarvis system status",
        "jarvis goodbye",
    )
    assistant, executed = build_assistant(config, speaker, listener)

    assistant.run_forever()

    assert executed == [ActionType.SYSTEM_STATUS]


def test_transient_microphone_failure_is_retried(config: AppConfig, speaker: Any) -> None:
    listener = ScriptedVoiceListener(
        SpeechError("Microphone error: overrun"),
        "jarvis system status",
        "jarvis goodbye",
    )
    assistant, executed = build_assistant(config, speaker, listener)

    assistant.run_forever()

    assert executed == [ActionType.SYSTEM_STATUS]
    assert listener.recalibrations == 1, "room noise should be re-measured after a failure"


def test_permanent_microphone_failure_ends_the_loop(
    config: AppConfig, speaker: Any
) -> None:
    """An unplugged microphone fails instantly; the loop must not spin forever."""
    listener = ScriptedVoiceListener(*[SpeechError("device gone") for _ in range(50)])
    assistant, executed = build_assistant(config, speaker, listener, max_listen_failures=3)

    assistant.run_forever()

    assert executed == []
    assert listener.recalibrations == 2  # retried twice, gave up on the third


def test_failure_counter_resets_after_a_success(config: AppConfig, speaker: Any) -> None:
    listener = ScriptedVoiceListener(
        SpeechError("blip"),
        SpeechError("blip"),
        "jarvis system status",
        SpeechError("blip"),
        SpeechError("blip"),
        "jarvis goodbye",
    )
    assistant, executed = build_assistant(config, speaker, listener, max_listen_failures=3)

    assistant.run_forever()

    assert executed == [ActionType.SYSTEM_STATUS]


def test_a_crashing_turn_does_not_end_the_session(
    config: AppConfig, speaker: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    listener = ScriptedVoiceListener("jarvis system status", "jarvis goodbye")
    assistant, _ = build_assistant(config, speaker, listener)

    calls = {"count": 0}
    original = assistant.handle_command

    def flaky(command: str):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("unexpected boom")
        return original(command)

    monkeypatch.setattr(assistant, "handle_command", flaky)
    assistant.run_forever()

    assert calls["count"] == 1
    assert not assistant.is_running


def test_ctrl_c_shuts_down_cleanly(config: AppConfig, speaker: Any) -> None:
    listener = ScriptedVoiceListener(KeyboardInterrupt())
    assistant, _ = build_assistant(config, speaker, listener)

    assistant.run_forever()  # must not propagate

    assert listener.stopped
    assert speaker.closed
    assert not assistant.is_running
    assert speaker.said[-1] == "Bye."


def test_a_dead_microphone_at_startup_is_surfaced(config: AppConfig, speaker: Any) -> None:
    class DeadListener(ScriptedVoiceListener):
        def start(self) -> None:
            raise SpeechError("No microphone available.")

    listener = DeadListener()
    assistant, _ = build_assistant(config, speaker, listener)

    with pytest.raises(SpeechError, match="No microphone"):
        assistant.run_forever()

    assert listener.stopped, "resources must still be released"


# ---------------------------------------------------------------------------
# Status output through a full turn
# ---------------------------------------------------------------------------


def test_console_output_of_a_whole_session(config: AppConfig, speaker: Any) -> None:
    stream = io.StringIO()
    listener = ScriptedVoiceListener(
        "open downloads",  # ignored, no wake word
        "jarvis open downloads",
        "jarvis goodbye",
    )
    assistant, _ = build_assistant(
        config,
        speaker,
        listener,
        status=ConsoleStatusReporter(stream, emoji=False),
    )

    assistant.run_forever()

    output = stream.getvalue()
    assert "Jarvis Online" in output
    assert "Listening..." in output
    assert "Recognized: jarvis open downloads" in output
    assert "ignored, no wake word" in output
    assert "Command: open downloads" in output
    assert "Executing 1 step..." in output
    # The console shows the same sentence the assistant speaks.
    assert "Downloads folder has been opened." in output
    assert "Stopped." in output
