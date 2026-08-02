"""Tests for the offline listeners added in Phase 3: ``WhisperListener`` and
``OpenWakeWordListener``.  Third party packages are faked at the module
boundary (``sys.modules``), matching the pattern already used for
``speech_recognition`` in ``test_voice_mode.py``.
"""

from __future__ import annotations

import sys
import types
from dataclasses import replace
from typing import Any, ClassVar

import pytest

import main
from core.models import SpeechError
from speech.listen import (
    ConsoleListener,
    OpenWakeWordListener,
    SpeechRecognitionListener,
    Transcript,
    WhisperListener,
    create_listener,
)
from utils.config import AppConfig, SpeechSettings, WakeWordSettings, WhisperSettings

# ---------------------------------------------------------------------------
# Fakes: speech_recognition (microphone capture, shared by WhisperListener)
# ---------------------------------------------------------------------------


class _WaitTimeoutError(Exception):
    pass


class FakeMicrophone:
    def __init__(self, device_index: int | None = None) -> None:
        self.device_index = device_index

    def __enter__(self) -> FakeMicrophone:
        return self

    def __exit__(self, *args: object) -> None:
        return None


class FakeAudio:
    def get_wav_data(self) -> bytes:
        return b"RIFF....WAVEfmt "

    def get_raw_data(
        self, convert_rate: int | None = None, convert_width: int | None = None
    ) -> bytes:
        """Raw PCM, as SpeechRecognition's AudioData provides for the
        Whisper fallback."""
        return bytes(1600)


class FakeRecognizer:
    def __init__(self) -> None:
        self.energy_threshold = 0
        self.dynamic_energy_threshold = False
        self.pause_threshold = 0.0
        self.captures: list[Any] = [FakeAudio()]

    def adjust_for_ambient_noise(self, source: Any, duration: float = 1.0) -> None:
        self.energy_threshold = 250

    def listen(self, source: Any, **kwargs: Any) -> Any:
        if not self.captures:
            raise _WaitTimeoutError
        return self.captures.pop(0)


@pytest.fixture
def fake_sr(monkeypatch: pytest.MonkeyPatch) -> FakeRecognizer:
    recognizer = FakeRecognizer()
    module = types.ModuleType("speech_recognition")
    module.Recognizer = lambda: recognizer  # type: ignore[attr-defined]
    module.Microphone = FakeMicrophone  # type: ignore[attr-defined]
    module.WaitTimeoutError = _WaitTimeoutError  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "speech_recognition", module)
    return recognizer


# ---------------------------------------------------------------------------
# Fakes: faster_whisper
# ---------------------------------------------------------------------------


class FakeSegment:
    def __init__(self, text: str) -> None:
        self.text = text


class FakeWhisperInfo:
    language_probability = 0.93


class FakeWhisperModel:
    instances: ClassVar[list[FakeWhisperModel]] = []
    fail: ClassVar[bool] = False

    def __init__(self, model_size: str, device: str, compute_type: str) -> None:
        if FakeWhisperModel.fail:
            raise RuntimeError("no CUDA device")
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.transcribe_calls: list[dict[str, Any]] = []
        FakeWhisperModel.instances.append(self)

    def transcribe(self, audio_io: Any, **kwargs: Any) -> tuple[list[FakeSegment], Any]:
        self.transcribe_calls.append(kwargs)
        return [FakeSegment("open vs code")], FakeWhisperInfo()


@pytest.fixture
def fake_faster_whisper(monkeypatch: pytest.MonkeyPatch) -> type[FakeWhisperModel]:
    FakeWhisperModel.instances.clear()
    FakeWhisperModel.fail = False
    module = types.ModuleType("faster_whisper")
    module.WhisperModel = FakeWhisperModel  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", module)
    return FakeWhisperModel


WHISPER_SETTINGS = SpeechSettings(
    engine="whisper",
    whisper=WhisperSettings(model_size="base.en", device="cpu", compute_type="int8"),
)


# ---------------------------------------------------------------------------
# WhisperListener
# ---------------------------------------------------------------------------


def test_whisper_requires_the_package(
    fake_sr: FakeRecognizer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "faster_whisper", None)  # simulate "not installed"
    with pytest.raises(SpeechError, match="faster-whisper"):
        WhisperListener(WHISPER_SETTINGS).start()


def test_whisper_loads_the_configured_model_once(
    fake_sr: FakeRecognizer, fake_faster_whisper: type[FakeWhisperModel]
) -> None:
    listener = WhisperListener(WHISPER_SETTINGS)
    listener.start()
    listener.start()  # idempotent - must not build a second model

    assert len(fake_faster_whisper.instances) == 1
    model = fake_faster_whisper.instances[0]
    assert (model.model_size, model.device, model.compute_type) == (
        "base.en",
        "cpu",
        "int8",
    )


def test_whisper_transcribes_captured_audio(
    fake_sr: FakeRecognizer, fake_faster_whisper: type[FakeWhisperModel]
) -> None:
    listener = WhisperListener(WHISPER_SETTINGS)
    listener.start()

    transcript = listener.listen()

    assert transcript.text == "open vs code"
    assert transcript.engine == "faster-whisper"
    assert transcript.confidence == pytest.approx(0.93)


def test_whisper_passes_beam_size_and_language(
    fake_sr: FakeRecognizer, fake_faster_whisper: type[FakeWhisperModel]
) -> None:
    settings = SpeechSettings(
        engine="whisper",
        whisper=WhisperSettings(model_size="base.en", beam_size=5, language="en"),
    )
    listener = WhisperListener(settings)
    listener.start()
    listener.listen()

    call = fake_faster_whisper.instances[0].transcribe_calls[0]
    assert call["beam_size"] == 5
    assert call["language"] == "en"
    assert call["vad_filter"] is True


def test_whisper_silence_is_not_an_error(
    fake_sr: FakeRecognizer, fake_faster_whisper: type[FakeWhisperModel]
) -> None:
    fake_sr.captures.clear()
    listener = WhisperListener(WHISPER_SETTINGS)
    listener.start()

    transcript = listener.listen()

    assert transcript == Transcript(engine="faster-whisper")
    assert not transcript.error


def test_whisper_model_load_failure_is_a_friendly_speech_error(
    fake_sr: FakeRecognizer, fake_faster_whisper: type[FakeWhisperModel]
) -> None:
    FakeWhisperModel.fail = True
    with pytest.raises(SpeechError, match="Could not load faster-whisper model"):
        WhisperListener(WHISPER_SETTINGS).start()


def test_whisper_stop_releases_the_model(
    fake_sr: FakeRecognizer, fake_faster_whisper: type[FakeWhisperModel]
) -> None:
    listener = WhisperListener(WHISPER_SETTINGS)
    listener.start()
    listener.stop()
    listener.start()  # must reload since stop() cleared it

    assert len(fake_faster_whisper.instances) == 2


def test_factory_builds_the_whisper_listener() -> None:
    assert isinstance(create_listener(WHISPER_SETTINGS), WhisperListener)


# ---------------------------------------------------------------------------
# Fakes: openwakeword + pyaudio
# ---------------------------------------------------------------------------


class FakeOWWModel:
    instances: ClassVar[list[FakeOWWModel]] = []
    fail: ClassVar[bool] = False

    def __init__(self, wakeword_models: list[str], inference_framework: str) -> None:
        if FakeOWWModel.fail:
            raise RuntimeError("model file not found")
        self.wakeword_models = wakeword_models
        self.inference_framework = inference_framework
        self.scores_queue: list[dict[str, float]] = []
        self.reset_calls = 0
        FakeOWWModel.instances.append(self)

    def predict(self, frame: Any) -> dict[str, float]:
        if self.scores_queue:
            return self.scores_queue.pop(0)
        return dict.fromkeys(self.wakeword_models, 0.0)

    def reset(self) -> None:
        self.reset_calls += 1


class FakeStream:
    def __init__(self, frame_count: int = 5) -> None:
        self.frames = [b"\x00\x00" * 1280 for _ in range(frame_count)]
        self.closed = False
        self.stopped = False

    def read(self, n: int, exception_on_overflow: bool = False) -> bytes:
        if not self.frames:
            raise OSError("no more audio")
        return self.frames.pop(0)

    def stop_stream(self) -> None:
        self.stopped = True

    def close(self) -> None:
        self.closed = True


class FakePyAudio:
    paInt16 = 8  # noqa: N815 - mirrors pyaudio's real (mixedCase) constant name

    def __init__(self) -> None:
        self.terminated = False
        self.stream = FakeStream()
        self.open_kwargs: dict[str, Any] | None = None

    def open(self, **kwargs: Any) -> FakeStream:
        self.open_kwargs = kwargs
        return self.stream

    def terminate(self) -> None:
        self.terminated = True


@pytest.fixture
def fake_openwakeword(monkeypatch: pytest.MonkeyPatch) -> type[FakeOWWModel]:
    FakeOWWModel.instances.clear()
    FakeOWWModel.fail = False
    package = types.ModuleType("openwakeword")
    submodule = types.ModuleType("openwakeword.model")
    submodule.Model = FakeOWWModel  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "openwakeword", package)
    monkeypatch.setitem(sys.modules, "openwakeword.model", submodule)
    return FakeOWWModel


@pytest.fixture
def fake_pyaudio(monkeypatch: pytest.MonkeyPatch) -> FakePyAudio:
    instance = FakePyAudio()
    module = types.ModuleType("pyaudio")
    module.PyAudio = lambda: instance  # type: ignore[attr-defined]
    module.paInt16 = FakePyAudio.paInt16  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pyaudio", module)
    return instance


class FakeInnerListener:
    """A stand-in for the transcription listener the wake word gate wraps."""

    def __init__(self) -> None:
        self.started = 0
        self.stopped = 0
        self.listen_calls = 0

    def start(self) -> None:
        self.started += 1

    def listen(self) -> Transcript:
        self.listen_calls += 1
        return Transcript(text="open vs code", engine="fake-inner")

    def stop(self) -> None:
        self.stopped += 1


WAKE_SETTINGS = WakeWordSettings(
    engine="openwakeword", words=("hey_computer",), threshold=0.5
)

#: Short windows so capture tests finish in milliseconds rather than seconds.
SPEECH_SETTINGS = SpeechSettings(
    engine="whisper",
    listen_timeout=0.5,
    phrase_time_limit=2.0,
    pause_threshold=0.3,
    energy_threshold=300,
)


# ---------------------------------------------------------------------------
# OpenWakeWordListener
# ---------------------------------------------------------------------------


def test_openwakeword_requires_the_package(
    fake_pyaudio: FakePyAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "openwakeword", None)  # simulate "not installed"
    monkeypatch.setitem(sys.modules, "openwakeword.model", None)
    with pytest.raises(SpeechError, match="openwakeword"):
        OpenWakeWordListener(WAKE_SETTINGS, inner=FakeInnerListener()).start()


def test_openwakeword_requires_pyaudio(
    fake_openwakeword: type[FakeOWWModel], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "pyaudio", None)  # simulate "not installed"
    with pytest.raises(SpeechError, match="PyAudio"):
        OpenWakeWordListener(WAKE_SETTINGS, inner=FakeInnerListener()).start()


def test_openwakeword_requires_at_least_one_model_name(
    fake_openwakeword: type[FakeOWWModel], fake_pyaudio: FakePyAudio
) -> None:
    settings = WakeWordSettings(engine="openwakeword", words=())
    with pytest.raises(SpeechError, match="at least one"):
        OpenWakeWordListener(settings, inner=FakeInnerListener()).start()


def test_openwakeword_prewarms_the_inner_listener_at_startup(
    fake_openwakeword: type[FakeOWWModel], fake_pyaudio: FakePyAudio
) -> None:
    """The transcription model loads during start(), not on first detection.

    Loading it lazily meant the first wake word paid a multi-second model
    load *between* being heard and the microphone recording the command -
    the whole first command was spoken into a dead window.
    """
    inner = FakeInnerListener()
    listener = OpenWakeWordListener(WAKE_SETTINGS, inner=inner)
    listener.start()

    assert inner.started == 1


def test_openwakeword_detects_then_delegates_to_the_inner_listener(
    fake_openwakeword: type[FakeOWWModel], fake_pyaudio: FakePyAudio
) -> None:
    inner = FakeInnerListener()
    listener = OpenWakeWordListener(WAKE_SETTINGS, inner=inner)
    listener.start()
    fake_pyaudio.stream.frames = [b"\x00\x00" * 1280] * 3
    fake_openwakeword.instances[0].scores_queue = [
        {"hey_computer": 0.1},
        {"hey_computer": 0.2},
        {"hey_computer": 0.9},  # crosses the 0.5 threshold on the third frame
    ]

    transcript = listener.listen()

    # No transcribe_pcm on this fake, so it still delegates the old way.
    assert transcript.text == "open vs code"
    assert inner.started == 1
    assert inner.listen_calls == 1
    assert fake_openwakeword.instances[0].reset_calls == 1


def test_openwakeword_only_starts_the_inner_listener_once(
    fake_openwakeword: type[FakeOWWModel], fake_pyaudio: FakePyAudio
) -> None:
    inner = FakeInnerListener()
    listener = OpenWakeWordListener(WAKE_SETTINGS, inner=inner)
    listener.start()
    # Enough for two whole turns: each capture keeps reading until it has
    # heard silence for listen_timeout, not just until the wake word fires.
    fake_pyaudio.stream.frames = [b"\x00\x00" * 1280] * 400
    fake_openwakeword.instances[0].scores_queue = [{"hey_computer": 0.9}] * 2

    listener.listen()
    fake_openwakeword.instances[0].scores_queue = [{"hey_computer": 0.9}]
    listener.listen()

    assert inner.started == 1  # pre-warmed once, never reloaded per detection


def test_openwakeword_model_load_failure_is_a_friendly_speech_error(
    fake_openwakeword: type[FakeOWWModel], fake_pyaudio: FakePyAudio
) -> None:
    FakeOWWModel.fail = True
    with pytest.raises(SpeechError, match="Could not load openWakeWord model"):
        OpenWakeWordListener(WAKE_SETTINGS, inner=FakeInnerListener()).start()


def test_openwakeword_stop_releases_the_stream_and_the_inner_listener(
    fake_openwakeword: type[FakeOWWModel], fake_pyaudio: FakePyAudio
) -> None:
    inner = FakeInnerListener()
    listener = OpenWakeWordListener(WAKE_SETTINGS, inner=inner)
    listener.start()
    fake_openwakeword.instances[0].scores_queue = [{"hey_computer": 0.9}]
    listener.listen()  # starts the inner listener

    listener.stop()

    assert fake_pyaudio.stream.stopped and fake_pyaudio.stream.closed
    assert fake_pyaudio.terminated
    assert inner.stopped == 1


def test_openwakeword_stop_releases_the_prewarmed_inner_listener(
    fake_openwakeword: type[FakeOWWModel], fake_pyaudio: FakePyAudio
) -> None:
    """start() pre-warms the inner listener, so stop() must release it even
    if no wake word was ever detected - otherwise the model stays resident."""
    inner = FakeInnerListener()
    listener = OpenWakeWordListener(WAKE_SETTINGS, inner=inner)
    listener.start()
    listener.stop()

    assert inner.stopped == 1


# ---------------------------------------------------------------------------
# main.py::build_listener - engine selection
# ---------------------------------------------------------------------------


def test_build_listener_wraps_with_openwakeword_when_configured(config: AppConfig) -> None:
    wired = replace(
        config,
        wake_word=replace(config.wake_word, engine="openwakeword", words=("hey_computer",)),
    )
    listener = main.build_listener(wired, console=False)
    assert isinstance(listener, OpenWakeWordListener)


def test_build_listener_leaves_the_text_engine_unwrapped(config: AppConfig) -> None:
    assert not isinstance(main.build_listener(config, console=False), OpenWakeWordListener)


def test_console_flag_wins_over_openwakeword(config: AppConfig) -> None:
    wired = replace(config, wake_word=replace(config.wake_word, engine="openwakeword"))
    assert isinstance(main.build_listener(wired, console=True), ConsoleListener)


# ---------------------------------------------------------------------------
# Voice reliability: the wake -> capture handoff (v1.0)
# ---------------------------------------------------------------------------


class PcmInnerListener(FakeInnerListener):
    """An inner listener that can transcribe raw PCM, like WhisperListener."""

    def __init__(self) -> None:
        super().__init__()
        self.pcm: bytes | None = None

    def transcribe_pcm(self, pcm: bytes, rate: int, sample_width: int) -> Transcript:
        self.pcm = pcm
        return Transcript(text="open backend", confidence=1.0, engine="fake")


def _loud_frame() -> bytes:
    """A frame well above the default energy threshold of 300."""
    return (4000).to_bytes(2, "little", signed=True) * 1280


def test_command_is_captured_without_reopening_the_microphone(
    fake_openwakeword: type[FakeOWWModel], fake_pyaudio: FakePyAudio
) -> None:
    """The root cause of having to repeat commands: the old handoff called
    inner.listen(), which opened a *second* microphone stream, and everything
    said during that reopen was lost."""
    inner = PcmInnerListener()
    listener = OpenWakeWordListener(WAKE_SETTINGS, inner=inner, speech=SPEECH_SETTINGS)
    listener.start()
    fake_pyaudio.stream.frames = [_loud_frame()] * 40 + [b"\x00\x00" * 1280] * 40
    fake_openwakeword.instances[0].scores_queue = [{"hey_computer": 0.9}]

    transcript = listener.listen()

    assert transcript.text == "open backend"
    assert inner.pcm  # captured from the stream that was already open
    assert inner.listen_calls == 0  # never reopened the device


def test_capture_includes_preroll_so_the_first_syllable_survives(
    fake_openwakeword: type[FakeOWWModel], fake_pyaudio: FakePyAudio
) -> None:
    """People say "Friday open backend" with no pause. openWakeWord reports
    the detection a few frames late, so audio from before it must be kept."""
    inner = PcmInnerListener()
    listener = OpenWakeWordListener(WAKE_SETTINGS, inner=inner, speech=SPEECH_SETTINGS)
    listener.start()
    # Three frames of speech before the wake fires on the third.
    fake_pyaudio.stream.frames = [_loud_frame()] * 3 + [b"\x00\x00" * 1280] * 40
    fake_openwakeword.instances[0].scores_queue = [
        {"hey_computer": 0.1},
        {"hey_computer": 0.2},
        {"hey_computer": 0.9},
    ]

    listener.listen()

    frame_bytes = 1280 * 2
    assert inner.pcm is not None
    # All three pre-wake frames are still in the captured audio.
    assert inner.pcm[: 3 * frame_bytes] == _loud_frame() * 3


def test_the_wake_cue_fires_before_capture_not_after_transcription(
    fake_openwakeword: type[FakeOWWModel], fake_pyaudio: FakePyAudio
) -> None:
    """The beep is the user's "speak now" signal. Playing it after listen()
    returned meant it arrived once the recording window had already closed."""
    order: list[str] = []

    class OrderedInner(PcmInnerListener):
        def transcribe_pcm(self, pcm: bytes, rate: int, sample_width: int) -> Transcript:
            order.append("transcribe")
            return super().transcribe_pcm(pcm, rate, sample_width)

    inner = OrderedInner()
    listener = OpenWakeWordListener(
        WAKE_SETTINGS,
        inner=inner,
        speech=SPEECH_SETTINGS,
        on_wake=lambda: order.append("beep"),
    )
    listener.start()
    fake_pyaudio.stream.frames = [_loud_frame()] * 10 + [b"\x00\x00" * 1280] * 40
    fake_openwakeword.instances[0].scores_queue = [{"hey_computer": 0.9}]

    listener.listen()

    assert order == ["beep", "transcribe"]


def test_a_failing_wake_cue_never_breaks_the_turn(
    fake_openwakeword: type[FakeOWWModel], fake_pyaudio: FakePyAudio
) -> None:
    def explode() -> None:
        raise RuntimeError("no audio device for cues")

    inner = PcmInnerListener()
    listener = OpenWakeWordListener(
        WAKE_SETTINGS, inner=inner, speech=SPEECH_SETTINGS, on_wake=explode
    )
    listener.start()
    fake_pyaudio.stream.frames = [_loud_frame()] * 10 + [b"\x00\x00" * 1280] * 40
    fake_openwakeword.instances[0].scores_queue = [{"hey_computer": 0.9}]

    assert listener.listen().text == "open backend"


def test_capture_ends_on_trailing_silence_not_on_a_fixed_timer(
    fake_openwakeword: type[FakeOWWModel], fake_pyaudio: FakePyAudio
) -> None:
    inner = PcmInnerListener()
    listener = OpenWakeWordListener(WAKE_SETTINGS, inner=inner, speech=SPEECH_SETTINGS)
    listener.start()
    speech_frames, silence_frames = 5, 40
    fake_pyaudio.stream.frames = [_loud_frame()] * speech_frames + [
        b"\x00\x00" * 1280
    ] * silence_frames
    fake_openwakeword.instances[0].scores_queue = [{"hey_computer": 0.9}]

    listener.listen()

    # Stopped shortly after speech ended rather than running to the 10s cap.
    assert fake_pyaudio.stream.frames, "capture consumed every frame available"


def test_a_device_error_mid_phrase_keeps_what_was_already_captured(
    fake_openwakeword: type[FakeOWWModel], fake_pyaudio: FakePyAudio
) -> None:
    """Discarding a command the user actually finished saying is exactly the
    behaviour this capture path exists to remove."""
    inner = PcmInnerListener()
    listener = OpenWakeWordListener(WAKE_SETTINGS, inner=inner, speech=SPEECH_SETTINGS)
    listener.start()
    fake_pyaudio.stream.frames = [_loud_frame()] * 4  # runs out mid-phrase
    fake_openwakeword.instances[0].scores_queue = [{"hey_computer": 0.9}]

    assert listener.listen().text == "open backend"
    assert inner.pcm


# ---------------------------------------------------------------------------
# Google -> Whisper fallback
# ---------------------------------------------------------------------------


class _RequestError(Exception):
    pass


@pytest.fixture
def failing_google(monkeypatch: pytest.MonkeyPatch) -> FakeRecognizer:
    """A SpeechRecognition stub whose Google backend is unreachable."""
    recognizer = FakeRecognizer()

    def boom(audio: Any, **kwargs: Any) -> str:
        raise _RequestError("recognition connection failed")

    recognizer.recognize_google = boom  # type: ignore[attr-defined]
    module = types.ModuleType("speech_recognition")
    module.Recognizer = lambda: recognizer  # type: ignore[attr-defined]
    module.Microphone = FakeMicrophone  # type: ignore[attr-defined]
    module.WaitTimeoutError = _WaitTimeoutError  # type: ignore[attr-defined]
    module.UnknownValueError = ValueError  # type: ignore[attr-defined]
    module.RequestError = _RequestError  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "speech_recognition", module)
    return recognizer


GOOGLE_SETTINGS = SpeechSettings(engine="speech_recognition", recognizer="google")


def test_google_is_the_default_speech_engine() -> None:
    defaults = SpeechSettings()
    assert defaults.engine == "speech_recognition"
    assert defaults.recognizer == "google"


def test_google_failure_falls_back_to_whisper(
    failing_google: FakeRecognizer, fake_faster_whisper: type[FakeWhisperModel]
) -> None:
    """The phrase is already recorded, so a network failure re-transcribes it
    locally instead of asking the user to repeat themselves."""
    listener = SpeechRecognitionListener(GOOGLE_SETTINGS)
    listener.start()

    transcript = listener.listen()

    assert transcript.text == "open vs code"
    assert transcript.engine == "faster-whisper"
    assert not transcript.error


def test_the_whisper_fallback_model_is_loaded_only_once(
    failing_google: FakeRecognizer, fake_faster_whisper: type[FakeWhisperModel]
) -> None:
    listener = SpeechRecognitionListener(GOOGLE_SETTINGS)
    listener.start()
    failing_google.captures = [FakeAudio(), FakeAudio()]

    listener.listen()
    listener.listen()

    assert len(fake_faster_whisper.instances) == 1


def test_google_failure_reports_the_error_when_whisper_is_unavailable(
    failing_google: FakeRecognizer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "faster_whisper", None)  # not installed
    listener = SpeechRecognitionListener(GOOGLE_SETTINGS)
    listener.start()

    transcript = listener.listen()

    assert not transcript.text
    assert "unavailable" in transcript.error
