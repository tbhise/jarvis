"""Tests for the audio cues."""

from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import Any

import pytest

from speech.sounds import (
    NullSoundPlayer,
    SoundEvent,
    SoundPlayer,
    WinsoundPlayer,
    create_sound_player,
)
from utils.config import SoundSettings


class FakeWinsound:
    """Records what would have been played."""

    SND_FILENAME = 0x20000
    SND_ASYNC = 0x0001
    SND_NODEFAULT = 0x0002
    SND_PURGE = 0x0040

    def __init__(self) -> None:
        self.beeps: list[tuple[int, int]] = []
        self.files: list[str] = []
        self.fail = False

    def Beep(self, frequency: int, duration: int) -> None:
        if self.fail:
            raise RuntimeError("no audio device")
        self.beeps.append((frequency, duration))

    def PlaySound(self, sound: str | None, flags: int) -> None:
        if self.fail:
            raise RuntimeError("no audio device")
        self.files.append(sound or "")


@pytest.fixture
def winsound(monkeypatch: pytest.MonkeyPatch) -> FakeWinsound:
    fake = FakeWinsound()
    module = types.ModuleType("winsound")
    for name in dir(fake):
        if not name.startswith("_"):
            setattr(module, name, getattr(fake, name))
    monkeypatch.setitem(sys.modules, "winsound", module)
    monkeypatch.setattr(sys, "platform", "win32")
    return fake


def test_null_player_satisfies_the_protocol() -> None:
    assert isinstance(NullSoundPlayer(), SoundPlayer)


def test_beeps_when_no_file_is_configured(winsound: FakeWinsound) -> None:
    WinsoundPlayer(SoundSettings()).play(SoundEvent.STARTUP)
    assert winsound.beeps, "a startup cue should fall back to a beep"
    assert winsound.files == []


def test_each_event_has_a_distinct_tone(winsound: FakeWinsound) -> None:
    player = WinsoundPlayer(SoundSettings())

    player.play(SoundEvent.SUCCESS)
    success = list(winsound.beeps)
    winsound.beeps.clear()
    player.play(SoundEvent.ERROR)

    assert success != winsound.beeps, "success and error must sound different"


def test_plays_a_configured_wav_file(winsound: FakeWinsound, tmp_path: Path) -> None:
    cue = tmp_path / "ready.wav"
    cue.write_bytes(b"RIFF")

    WinsoundPlayer(SoundSettings(startup_file=cue)).play(SoundEvent.STARTUP)

    assert winsound.files == [str(cue)]
    assert winsound.beeps == [], "a real file should not also beep"


def test_missing_file_falls_back_to_a_beep(winsound: FakeWinsound, tmp_path: Path) -> None:
    settings = SoundSettings(success_file=tmp_path / "absent.wav")
    WinsoundPlayer(settings).play(SoundEvent.SUCCESS)
    assert winsound.beeps


@pytest.mark.parametrize(
    ("settings", "event"),
    [
        (SoundSettings(enabled=False), SoundEvent.STARTUP),
        (SoundSettings(startup=False), SoundEvent.STARTUP),
        (SoundSettings(success=False), SoundEvent.SUCCESS),
        (SoundSettings(error=False), SoundEvent.ERROR),
    ],
)
def test_disabled_cues_are_silent(
    winsound: FakeWinsound, settings: SoundSettings, event: SoundEvent
) -> None:
    WinsoundPlayer(settings).play(event)
    assert winsound.beeps == [] and winsound.files == []


def test_individual_cues_can_be_switched_off(winsound: FakeWinsound) -> None:
    player = WinsoundPlayer(SoundSettings(startup=False, success=True))

    player.play(SoundEvent.STARTUP)
    assert winsound.beeps == []

    player.play(SoundEvent.SUCCESS)
    assert winsound.beeps


def test_audio_failures_are_swallowed(winsound: FakeWinsound) -> None:
    """A broken sound card must never stop a command from running."""
    winsound.fail = True
    WinsoundPlayer(SoundSettings()).play(SoundEvent.STARTUP)  # must not raise


def test_factory_returns_null_when_disabled() -> None:
    assert isinstance(create_sound_player(SoundSettings(enabled=False)), NullSoundPlayer)


def test_factory_returns_a_player_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    assert isinstance(create_sound_player(SoundSettings()), WinsoundPlayer)


def test_factory_is_silent_off_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    assert isinstance(create_sound_player(SoundSettings()), NullSoundPlayer)


def test_cues_are_asynchronous(winsound: FakeWinsound, tmp_path: Path) -> None:
    """A cue must never delay the command it announces."""
    cue = tmp_path / "ok.wav"
    cue.write_bytes(b"RIFF")
    captured: list[int] = []

    def record(sound: Any, flags: int) -> None:
        captured.append(flags)

    monkeypatched = sys.modules["winsound"]
    monkeypatched.PlaySound = record  # type: ignore[attr-defined]

    WinsoundPlayer(SoundSettings(success_file=cue)).play(SoundEvent.SUCCESS)

    assert captured and captured[0] & FakeWinsound.SND_ASYNC
