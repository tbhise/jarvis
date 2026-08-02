"""Short audio cues: startup, success, failure.

A cue is not speech, so it does not belong to the :class:`~speech.speak.Speaker`
protocol - a beep should still work with TTS disabled, and it must not wait for
a sentence to finish.

Every cue falls back to a synthesised tone through :mod:`winsound`, so the
feature works with no assets to download.  Point a ``*_file`` at a ``.wav`` to
use your own.
"""

from __future__ import annotations

import sys
from enum import StrEnum
from pathlib import Path
from typing import Protocol, runtime_checkable

from core.logger import get_logger
from utils.config import SoundSettings

__all__ = [
    "NullSoundPlayer",
    "SoundEvent",
    "SoundPlayer",
    "WinsoundPlayer",
    "create_sound_player",
]

_LOGGER = get_logger(__name__)


class SoundEvent(StrEnum):
    """The moments worth marking with a sound."""

    STARTUP = "startup"
    SUCCESS = "success"
    ERROR = "error"
    #: The wake word was heard - "go ahead" - played before the command
    #: itself is captured. See ``core.assistant.Assistant.run_once``.
    WAKE = "wake"


#: Fallback tones as ``(frequency Hz, duration ms)`` pairs.  Startup rises,
#: success is a short high blip, error is a low buzz, wake is a single short
#: tick - distinguishable without looking at the screen.
_TONES: dict[SoundEvent, tuple[tuple[int, int], ...]] = {
    SoundEvent.STARTUP: ((660, 90), (880, 120)),
    SoundEvent.SUCCESS: ((880, 80),),
    SoundEvent.ERROR: ((300, 160),),
    SoundEvent.WAKE: ((740, 60),),
}


@runtime_checkable
class SoundPlayer(Protocol):
    """Plays short, non-blocking audio cues."""

    def play(self, event: SoundEvent) -> None:
        """Play the cue for *event*, or do nothing if it is disabled."""


class NullSoundPlayer:
    """Plays nothing.  The default, and what tests and ``--quiet`` use."""

    def play(self, event: SoundEvent) -> None:
        _LOGGER.debug("Suppressed sound: %s", event)


class WinsoundPlayer:
    """Plays cues through the Windows multimedia API.

    Failures are logged and swallowed: a missing sound card must never stop a
    command from running.
    """

    def __init__(self, settings: SoundSettings) -> None:
        self._settings = settings
        self._files: dict[SoundEvent, Path | None] = {
            SoundEvent.STARTUP: settings.startup_file,
            SoundEvent.SUCCESS: settings.success_file,
            SoundEvent.ERROR: settings.error_file,
            SoundEvent.WAKE: settings.wake_file,
        }
        self._enabled: dict[SoundEvent, bool] = {
            SoundEvent.STARTUP: settings.startup,
            SoundEvent.SUCCESS: settings.success,
            SoundEvent.ERROR: settings.error,
            SoundEvent.WAKE: settings.wake,
        }

    def play(self, event: SoundEvent) -> None:
        if not self._settings.enabled or not self._enabled.get(event, False):
            return
        try:
            self._play(event)
        except Exception:
            _LOGGER.debug("Could not play the %s sound", event, exc_info=True)

    def _play(self, event: SoundEvent) -> None:
        if sys.platform != "win32":  # pragma: no cover - project targets Windows
            return
        import winsound

        path = self._files.get(event)
        if path is not None and path.is_file():
            # SND_ASYNC so a cue never delays the command it announces.
            winsound.PlaySound(
                str(path),
                winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
            )
            return

        if path is not None:
            _LOGGER.warning("Sound file not found, using a beep instead: %s", path)

        for frequency, duration in _TONES[event]:
            winsound.Beep(frequency, duration)


def create_sound_player(settings: SoundSettings) -> SoundPlayer:
    """Build the player for *settings*, or a silent one when disabled."""
    if not settings.enabled:
        return NullSoundPlayer()
    if sys.platform != "win32":  # pragma: no cover - project targets Windows
        _LOGGER.info("Audio cues are Windows only; disabling them")
        return NullSoundPlayer()
    return WinsoundPlayer(settings)
