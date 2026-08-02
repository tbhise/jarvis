"""Detecting that the user has started talking over the assistant.

Used by :class:`~speech.speak.InterruptibleSpeaker`.  This module only answers
one question - "is someone speaking right now?" - by sampling microphone
energy.  It never transcribes, so it is cheap enough to run while audio is
playing.

**The echo caveat.**  Without acoustic echo cancellation the microphone also
hears the assistant's own voice through the speakers.  ``interrupt_sensitivity``
sets how much louder than the ambient noise floor a sound must be before it
counts as a person talking; on speakers (rather than headphones) it may need
raising, which is why ``speech.interrupt_on_speech`` is off by default.
"""

from __future__ import annotations

import array
import math
import time
from typing import Any

from core.logger import get_logger
from utils.config import SpeechSettings

__all__ = ["EnergyActivityMonitor", "NullActivityMonitor", "rms"]

_LOGGER = get_logger(__name__)

#: Sampling parameters for the monitor's own stream.
_SAMPLE_RATE = 16_000
_CHUNK = 1024


def rms(chunk: bytes) -> float:
    """Root-mean-square loudness of 16-bit little-endian mono PCM.

    Implemented here rather than with :mod:`audioop`, which was removed from
    the standard library in Python 3.13.
    """
    if not chunk:
        return 0.0
    samples = array.array("h")
    # frombytes needs a whole number of samples; drop a trailing odd byte.
    samples.frombytes(chunk[: len(chunk) - (len(chunk) % samples.itemsize)])
    if not samples:
        return 0.0
    return math.sqrt(sum(float(sample) * sample for sample in samples) / len(samples))


class NullActivityMonitor:
    """Never reports speech.  The default, and what tests use."""

    def wait_for_speech(self, timeout: float) -> bool:
        time.sleep(min(timeout, 0.05))
        return False


class EnergyActivityMonitor:
    """Reports speech when microphone loudness exceeds the noise floor.

    The stream is opened once and kept open, because opening a device takes
    long enough to defeat the point of interrupting quickly.
    """

    def __init__(self, settings: SpeechSettings) -> None:
        self._settings = settings
        self._stream: Any | None = None
        self._audio: Any | None = None
        self._threshold = max(settings.energy_threshold, 1) * max(
            settings.interrupt_sensitivity, 1.0
        )

    @property
    def threshold(self) -> float:
        return self._threshold

    def start(self) -> bool:
        """Open the monitoring stream.

        Returns:
            ``True`` when monitoring is available.  A missing PyAudio or a busy
            device is not an error - barge-in simply stays off.
        """
        if self._stream is not None:
            return True
        try:
            import pyaudio

            self._audio = pyaudio.PyAudio()
            self._stream = self._audio.open(
                format=pyaudio.paInt16,
                channels=1,
                rate=_SAMPLE_RATE,
                input=True,
                input_device_index=self._settings.device_index,
                frames_per_buffer=_CHUNK,
            )
        except Exception:
            _LOGGER.warning("Barge-in monitoring unavailable", exc_info=True)
            self.stop()
            return False
        _LOGGER.info("Barge-in monitoring active (threshold %.0f)", self._threshold)
        return True

    def wait_for_speech(self, timeout: float) -> bool:
        """Sample the microphone for up to *timeout* seconds."""
        if self._stream is None:
            time.sleep(min(timeout, 0.05))
            return False

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._is_loud():
                return True
        return False

    def _is_loud(self) -> bool:
        try:
            chunk = self._stream.read(_CHUNK, exception_on_overflow=False)
        except Exception:
            _LOGGER.debug("Barge-in read failed", exc_info=True)
            return False
        return rms(chunk) > self._threshold

    def stop(self) -> None:
        """Close the stream.  Idempotent."""
        if self._stream is not None:
            try:
                self._stream.stop_stream()
                self._stream.close()
            except Exception:
                _LOGGER.debug("Barge-in stream did not close cleanly", exc_info=True)
            self._stream = None
        if self._audio is not None:
            try:
                self._audio.terminate()
            except Exception:
                _LOGGER.debug("PyAudio did not terminate cleanly", exc_info=True)
            self._audio = None
