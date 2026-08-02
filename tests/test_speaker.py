"""Tests for the text-to-speech layer.

No real audio device is ever touched: the pyttsx3 engine is faked and the Piper
binary is replaced by a stub subprocess.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from core.models import SpeechError
from speech.speak import (
    ConsoleSpeaker,
    NullSpeaker,
    PiperSpeaker,
    Pyttsx3Speaker,
    Speaker,
    create_speaker,
)
from utils.config import PiperSettings, TextToSpeechSettings


class FakeVoice:
    def __init__(self, identifier: str, name: str) -> None:
        self.id = identifier
        self.name = name


class FakeEngine:
    """Stands in for a pyttsx3 engine."""

    def __init__(self) -> None:
        self.properties: dict[str, Any] = {}
        self.spoken: list[str] = []
        self.waited = 0
        self.stopped = False

    def setProperty(self, name: str, value: Any) -> None:
        self.properties[name] = value

    def getProperty(self, name: str) -> Any:
        if name == "voices":
            return [FakeVoice("id.david", "Microsoft David"), FakeVoice("id.zira", "Zira")]
        return self.properties.get(name)

    def say(self, text: str) -> None:
        self.spoken.append(text)

    def runAndWait(self) -> None:
        self.waited += 1

    def stop(self) -> None:
        self.stopped = True


@pytest.fixture
def fake_pyttsx3(monkeypatch: pytest.MonkeyPatch) -> FakeEngine:
    """Install a fake ``pyttsx3`` module so no audio device is used."""
    import sys
    import types

    engine = FakeEngine()
    module = types.ModuleType("pyttsx3")
    module.init = lambda *args, **kwargs: engine  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pyttsx3", module)
    return engine


# ---------------------------------------------------------------------------
# Protocol conformance
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "speaker",
    [ConsoleSpeaker(), NullSpeaker(), Pyttsx3Speaker(TextToSpeechSettings())],
)
def test_every_implementation_satisfies_the_protocol(speaker: object) -> None:
    assert isinstance(speaker, Speaker)


# ---------------------------------------------------------------------------
# Factory - "changing engines is one configuration value"
# ---------------------------------------------------------------------------


def test_factory_selects_pyttsx3() -> None:
    assert isinstance(
        create_speaker(TextToSpeechSettings(engine="pyttsx3")), Pyttsx3Speaker
    )


def test_factory_selects_piper() -> None:
    settings = TextToSpeechSettings(engine="piper", piper=PiperSettings(model="voice.onnx"))
    assert isinstance(create_speaker(settings), PiperSpeaker)


def test_factory_selects_console() -> None:
    assert isinstance(
        create_speaker(TextToSpeechSettings(engine="console")), ConsoleSpeaker
    )


def test_disabling_tts_yields_a_null_speaker() -> None:
    assert isinstance(create_speaker(TextToSpeechSettings(enabled=False)), NullSpeaker)


# ---------------------------------------------------------------------------
# pyttsx3
# ---------------------------------------------------------------------------


def test_pyttsx3_applies_settings_lazily(fake_pyttsx3: FakeEngine) -> None:
    speaker = Pyttsx3Speaker(TextToSpeechSettings(rate=220, volume=0.5))
    assert fake_pyttsx3.properties == {}, "engine must not be created before first use"

    speaker.say("hello")

    assert fake_pyttsx3.spoken == ["hello"]
    assert fake_pyttsx3.waited == 1
    assert fake_pyttsx3.properties["rate"] == 220
    assert fake_pyttsx3.properties["volume"] == 0.5


def test_pyttsx3_selects_a_voice_by_name(fake_pyttsx3: FakeEngine) -> None:
    Pyttsx3Speaker(TextToSpeechSettings(voice="david")).say("hi")
    assert fake_pyttsx3.properties["voice"] == "id.david"


def test_pyttsx3_falls_back_when_the_voice_is_missing(fake_pyttsx3: FakeEngine) -> None:
    Pyttsx3Speaker(TextToSpeechSettings(voice="nonexistent")).say("hi")
    assert "voice" not in fake_pyttsx3.properties


def test_pyttsx3_clamps_the_volume(fake_pyttsx3: FakeEngine) -> None:
    Pyttsx3Speaker(TextToSpeechSettings(volume=4.2)).say("hi")
    assert fake_pyttsx3.properties["volume"] == 1.0


def test_pyttsx3_ignores_empty_text(fake_pyttsx3: FakeEngine) -> None:
    Pyttsx3Speaker(TextToSpeechSettings()).say("   ")
    assert fake_pyttsx3.spoken == []


def test_every_utterance_is_spoken(monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: SAPI5 goes silent after the first ``runAndWait()``.

    Reusing one engine meant only the greeting was ever heard and every piece
    of command feedback was lost - silently, with no error.  A fresh engine per
    utterance is the fix, so this asserts the engines are distinct.
    """
    import sys
    import types

    engines: list[FakeEngine] = []

    def init(*args: Any, **kwargs: Any) -> FakeEngine:
        engines.append(FakeEngine())
        return engines[-1]

    module = types.ModuleType("pyttsx3")
    module.init = init  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pyttsx3", module)

    speaker = Pyttsx3Speaker(TextToSpeechSettings())
    for line in ("Jarvis online.", "YouTube has been opened.", "Tests passed."):
        speaker.say(line)

    assert len(engines) == 3, "each utterance needs its own engine"
    assert [engine.spoken for engine in engines] == [
        ["Jarvis online."],
        ["YouTube has been opened."],
        ["Tests passed."],
    ]
    assert all(engine.waited == 1 for engine in engines)


def test_the_engine_is_released_after_speaking(fake_pyttsx3: FakeEngine) -> None:
    """Dropping the reference is what frees the driver for the next utterance."""
    speaker = Pyttsx3Speaker(TextToSpeechSettings())
    speaker.say("hello")
    assert fake_pyttsx3.stopped


def test_the_voice_is_resolved_once(fake_pyttsx3: FakeEngine) -> None:
    """Rescanning the voice list per sentence would also re-log any warning."""
    speaker = Pyttsx3Speaker(TextToSpeechSettings(voice="david"))
    speaker.say("one")
    speaker.say("two")
    assert fake_pyttsx3.properties["voice"] == "id.david"


def test_pyttsx3_shutdown_is_idempotent(fake_pyttsx3: FakeEngine) -> None:
    speaker = Pyttsx3Speaker(TextToSpeechSettings())
    speaker.say("hi")
    speaker.shutdown()
    speaker.shutdown()
    assert fake_pyttsx3.stopped


# ---------------------------------------------------------------------------
# Piper
# ---------------------------------------------------------------------------


def test_piper_requires_a_model() -> None:
    with pytest.raises(SpeechError, match=r"piper\.model"):
        PiperSpeaker(PiperSettings()).say("hello")


def test_piper_invokes_the_binary(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[dict[str, Any]] = []

    def fake_run(command: list[str], **kwargs: Any) -> Any:
        calls.append({"command": command, **kwargs})

        class Completed:
            returncode = 0

        return Completed()

    monkeypatch.setattr("speech.speak.subprocess.run", fake_run)
    monkeypatch.setattr(PiperSpeaker, "_play", staticmethod(lambda path: None))

    settings = PiperSettings(
        executable="piper.exe",
        model=str(tmp_path / "voice.onnx"),
        output_path=str(tmp_path / "out.wav"),
    )
    PiperSpeaker(settings).say("workspace is ready")

    assert calls[0]["command"][0] == "piper.exe"
    assert "--model" in calls[0]["command"]
    assert calls[0]["input"] == b"workspace is ready"


def test_piper_reports_a_missing_binary(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def fake_run(*args: Any, **kwargs: Any) -> Any:
        raise FileNotFoundError

    monkeypatch.setattr("speech.speak.subprocess.run", fake_run)
    settings = PiperSettings(model=str(tmp_path / "voice.onnx"))

    with pytest.raises(SpeechError, match="not found"):
        PiperSpeaker(settings).say("hello")


def _write_silent_wav(path: Path, *, seconds: float, framerate: int = 8000) -> None:
    import wave

    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(framerate)
        handle.writeframes(b"\x00\x00" * int(seconds * framerate))


def test_piper_stop_purges_playback_and_sets_interrupted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import winsound

    purged: list[Any] = []
    monkeypatch.setattr(winsound, "PlaySound", lambda *a, **k: purged.append(a))

    speaker = PiperSpeaker(PiperSettings(model="voice.onnx"))
    speaker.stop()

    assert speaker._interrupted.is_set()
    assert purged and purged[0][1] == winsound.SND_PURGE


def test_piper_playback_returns_early_when_stopped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Async playback: ``stop()`` from another thread cuts ``_play`` short
    well before the audio's nominal duration - this is what makes barge-in
    possible for Piper, same as for pyttsx3."""
    import threading
    import time
    import winsound

    monkeypatch.setattr(winsound, "PlaySound", lambda *a, **k: None)
    wav = tmp_path / "out.wav"
    _write_silent_wav(wav, seconds=5.0)  # far longer than this test should take

    speaker = PiperSpeaker(PiperSettings(model="voice.onnx"))
    started = time.monotonic()
    worker = threading.Thread(target=speaker._play, args=(wav,))
    worker.start()
    time.sleep(0.1)
    speaker.stop()
    worker.join(timeout=2.0)

    assert not worker.is_alive()
    assert time.monotonic() - started < 1.0


# ---------------------------------------------------------------------------
# Console / null
# ---------------------------------------------------------------------------


def test_console_speaker_prints(capsys: pytest.CaptureFixture[str]) -> None:
    ConsoleSpeaker().say("workspace ready")
    assert "workspace ready" in capsys.readouterr().out


def test_console_speaker_ignores_blank_text(capsys: pytest.CaptureFixture[str]) -> None:
    ConsoleSpeaker().say("  ")
    assert capsys.readouterr().out == ""


def test_null_speaker_is_silent(capsys: pytest.CaptureFixture[str]) -> None:
    NullSpeaker().say("nothing to see")
    assert capsys.readouterr().out == ""


def test_engine_swap_requires_only_configuration() -> None:
    """The documented promise: change one value, get a different engine."""
    base = TextToSpeechSettings(engine="pyttsx3")
    assert type(create_speaker(base)) is not type(
        create_speaker(replace(base, engine="console"))
    )
