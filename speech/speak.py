"""Text-to-speech.

Callers depend only on the :class:`Speaker` protocol.  Changing voice engine is
a single configuration value:

``engine: pyttsx3``
    Phase 1.  Offline Windows SAPI5 voices, no extra downloads.

``engine: piper``
    Phase 2.  Neural voices from a local ``piper`` binary; audio is synthesised
    to a temporary WAV and played through ``winsound``.

``engine: console``
    Prints instead of speaking.  Used by tests and by ``--quiet``.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from core.logger import get_logger
from core.models import SpeechError
from utils.config import PiperSettings, TextToSpeechSettings

__all__ = [
    "ConsoleSpeaker",
    "NullSpeaker",
    "PiperSpeaker",
    "Pyttsx3Speaker",
    "Speaker",
    "create_speaker",
]

_LOGGER = get_logger(__name__)


@runtime_checkable
class Speaker(Protocol):
    """Anything that can voice a line of text."""

    def say(self, text: str) -> None:
        """Speak *text*, blocking until playback finishes."""

    def stop(self) -> None:
        """Cut playback short immediately.

        Safe to call from another thread and safe to call when nothing is
        being said - that is what makes barge-in possible without every caller
        knowing which engine is in use.
        """

    def shutdown(self) -> None:
        """Release audio resources.  Idempotent."""


class Pyttsx3Speaker:
    """Windows SAPI5 speech via ``pyttsx3``.

    **One engine per utterance, deliberately.**  The SAPI5 driver ends its
    event loop after the first ``runAndWait()``: the first line is spoken and
    every later one returns instantly, in silence, with no error.  Reusing the
    engine therefore means only the greeting is ever heard.

    Building a fresh engine costs about 30 ms - far below the length of any
    sentence - so it is paid per utterance and the problem disappears.  The
    engine in flight is kept on ``_engine`` purely so :meth:`stop` can reach it
    for barge-in.
    """

    def __init__(self, settings: TextToSpeechSettings) -> None:
        self._settings = settings
        self._engine: Any | None = None
        self._voice_id: str | None = None
        self._voice_resolved = False

    def _new_engine(self) -> Any:
        try:
            import pyttsx3
        except ImportError as exc:  # pragma: no cover - depends on environment
            raise SpeechError(
                "pyttsx3 is not installed. Run: pip install -r requirements.txt"
            ) from exc

        engine = pyttsx3.init()
        engine.setProperty("rate", self._settings.rate)
        engine.setProperty("volume", max(0.0, min(self._settings.volume, 1.0)))

        voice_id = self._resolve_voice(engine)
        if voice_id:
            engine.setProperty("voice", voice_id)
        return engine

    def _resolve_voice(self, engine: Any) -> str | None:
        """Find the configured voice once and remember it.

        Cached across utterances so the voice list is not rescanned - and so a
        "voice not found" warning is logged once rather than every sentence.
        """
        if self._voice_resolved or not self._settings.voice:
            return self._voice_id

        self._voice_resolved = True
        wanted = self._settings.voice.lower()
        for voice in engine.getProperty("voices"):
            if wanted in voice.id.lower() or wanted in voice.name.lower():
                self._voice_id = voice.id
                return self._voice_id

        _LOGGER.warning(
            "Voice %r not found, using the system default", self._settings.voice
        )
        return None

    def say(self, text: str) -> None:
        if not text.strip():
            return

        engine = self._new_engine()
        self._engine = engine
        _LOGGER.debug("Speaking: %s", text)
        try:
            engine.say(text)
            engine.runAndWait()
        finally:
            self._dispose(engine)

    def _dispose(self, engine: Any) -> None:
        """Release the engine so the next one starts from a clean loop.

        ``pyttsx3`` keeps engines in a weak value dictionary, so dropping the
        last reference is what actually frees the driver.
        """
        try:
            engine.stop()
        except Exception:
            _LOGGER.debug("pyttsx3 did not stop cleanly", exc_info=True)
        if self._engine is engine:
            self._engine = None

    def stop(self) -> None:
        """Abort the utterance in flight, if there is one.

        Safe from another thread, which is what makes barge-in work.
        """
        engine = self._engine
        if engine is None:
            return
        try:
            engine.stop()
        except Exception:
            _LOGGER.debug("pyttsx3 did not stop cleanly", exc_info=True)

    def shutdown(self) -> None:
        engine, self._engine = self._engine, None
        if engine is None:
            return
        try:
            engine.stop()
        except Exception:  # pragma: no cover - engine teardown is best effort
            _LOGGER.debug("pyttsx3 engine did not shut down cleanly", exc_info=True)


class PiperSpeaker:
    """Neural TTS through a local Piper binary.

    Piper reads text on stdin and writes a WAV file; playback uses the stdlib
    ``winsound`` module on Windows so there is no extra audio dependency.
    """

    def __init__(self, settings: PiperSettings, *, timeout: float = 30.0) -> None:
        self._settings = settings
        self._timeout = timeout
        self._interrupted = threading.Event()
        self._output_path = (
            Path(settings.output_path)
            if settings.output_path
            else Path(tempfile.gettempdir()) / "piper_speech.wav"
        )

    def say(self, text: str) -> None:
        if not text.strip():
            return
        if not self._settings.model:
            raise SpeechError("tts.piper.model must point to a Piper .onnx voice model")
        self._interrupted.clear()

        command = [
            self._settings.executable,
            "--model",
            self._settings.model,
            "--length_scale",
            str(self._settings.length_scale),
            "--output_file",
            str(self._output_path),
        ]
        try:
            subprocess.run(  # noqa: S603 - fixed executable from config, shell disabled
                command,
                input=text.encode("utf-8"),
                check=True,
                timeout=self._timeout,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise SpeechError(
                f"Piper executable not found: {self._settings.executable}"
            ) from exc
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or b"").decode("utf-8", errors="replace").strip()
            raise SpeechError(f"Piper synthesis failed: {detail}") from exc
        except subprocess.TimeoutExpired as exc:
            raise SpeechError("Piper synthesis timed out") from exc

        self._play(self._output_path)

    def _play(self, path: Path) -> None:
        """Play *path*, returning early if :meth:`stop` is called.

        Playback is started asynchronously and the WAV's own duration is used
        as the deadline, so the call still blocks for exactly as long as the
        audio lasts while remaining interruptible.
        """
        if sys.platform != "win32":  # pragma: no cover - project targets Windows
            raise SpeechError("Piper playback currently supports Windows only")
        import winsound

        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
        deadline = time.monotonic() + self._duration(path)
        while time.monotonic() < deadline:
            if self._interrupted.wait(0.05):
                return

    @staticmethod
    def _duration(path: Path) -> float:
        """Length of a WAV file in seconds, or 0 when it cannot be read."""
        try:
            with wave.open(str(path), "rb") as handle:
                rate = handle.getframerate()
                return handle.getnframes() / rate if rate else 0.0
        except (OSError, wave.Error):  # pragma: no cover - malformed audio
            _LOGGER.debug("Could not read the duration of %s", path, exc_info=True)
            return 0.0

    def stop(self) -> None:
        self._interrupted.set()
        if sys.platform != "win32":  # pragma: no cover - project targets Windows
            return
        import winsound

        # SND_PURGE stops anything this process is currently playing.
        winsound.PlaySound(None, winsound.SND_PURGE)

    def shutdown(self) -> None:
        self.stop()


class ConsoleSpeaker:
    """Prints what would have been spoken.  Handy for tests and CI."""

    def __init__(self, prefix: str = "assistant>") -> None:
        self._prefix = prefix

    def say(self, text: str) -> None:
        if text.strip():
            print(f"{self._prefix} {text}")

    def stop(self) -> None:
        return None  # printing is instantaneous, there is nothing to cut short

    def shutdown(self) -> None:
        return None


class NullSpeaker:
    """Discards everything - used by ``--dry-run`` smoke tests."""

    def say(self, text: str) -> None:
        _LOGGER.debug("Suppressed speech: %s", text)

    def stop(self) -> None:
        return None

    def shutdown(self) -> None:
        return None


@runtime_checkable
class SpeechActivityMonitor(Protocol):
    """Reports whether the user has started talking."""

    def wait_for_speech(self, timeout: float) -> bool:
        """Block up to *timeout* seconds; return ``True`` if speech was heard."""


class InterruptibleSpeaker:
    """Wraps any :class:`Speaker` so the user can talk over it.

    The wrapped speaker runs on a worker thread while this one watches a
    :class:`SpeechActivityMonitor`.  When the user starts talking, the wrapped
    engine's :meth:`~Speaker.stop` is called and ``say`` returns early.

    Composition, not inheritance: it works with pyttsx3 today and Piper later
    because it only ever calls ``say``/``stop``.
    """

    #: How often to re-check while a sentence is being spoken.
    POLL_SECONDS = 0.15

    def __init__(self, inner: Speaker, monitor: SpeechActivityMonitor) -> None:
        self._inner = inner
        self._monitor = monitor
        self._interrupted = threading.Event()

    @property
    def was_interrupted(self) -> bool:
        """Whether the last utterance was cut short by the user."""
        return self._interrupted.is_set()

    def say(self, text: str) -> None:
        if not text.strip():
            return
        self._interrupted.clear()

        worker = threading.Thread(
            target=self._speak, args=(text,), name="assistant-tts", daemon=True
        )
        worker.start()

        while worker.is_alive():
            if self._monitor.wait_for_speech(self.POLL_SECONDS):
                _LOGGER.info("User started speaking, stopping playback")
                self._interrupted.set()
                self._inner.stop()
                break
        worker.join(timeout=2.0)

    def _speak(self, text: str) -> None:
        try:
            self._inner.say(text)
        except Exception:
            _LOGGER.exception("Speech failed")

    def stop(self) -> None:
        self._interrupted.set()
        self._inner.stop()

    def shutdown(self) -> None:
        self._inner.shutdown()


def create_speaker(settings: TextToSpeechSettings, *, prefix: str = "") -> Speaker:
    """Build the speaker named by ``settings.engine``.

    Args:
        settings: Which engine to build and how to tune it.
        prefix: What :class:`ConsoleSpeaker` prints in front of each line.
            Passed in rather than hardcoded so the assistant's own name can
            appear there.

    Raises:
        SpeechError: When the engine name is not recognised.
    """
    if not settings.enabled:
        return NullSpeaker()

    factories: dict[str, Any] = {
        "pyttsx3": lambda: Pyttsx3Speaker(settings),
        "piper": lambda: PiperSpeaker(settings.piper),
        "console": lambda: ConsoleSpeaker(prefix) if prefix else ConsoleSpeaker(),
    }
    factory = factories.get(settings.engine)
    if factory is None:  # pragma: no cover - guarded by config validation
        raise SpeechError(f"Unsupported TTS engine: {settings.engine!r}")
    return factory()
