"""Speech-to-text.

The rest of Jarvis only ever depends on the :class:`Listener` protocol, so
swapping the recogniser is a one line change in ``settings.yaml``:

``engine: speech_recognition``
    Phase 1.  Microphone capture and transcription via the ``SpeechRecognition``
    package.  The ``recognizer`` key picks the backend - ``google`` (needs
    internet), ``sphinx`` (offline, needs ``pocketsphinx``) or ``whisper``.

``engine: whisper``
    Phase 2.  Microphone capture via ``SpeechRecognition``, transcription via
    ``faster-whisper`` running locally on the CPU.

``engine: console``
    No audio at all - reads typed lines.  Used by ``--console`` and by tests so
    the whole pipeline can run on a machine with no microphone.

Third party imports are deliberately deferred to ``start()`` so that importing
this module never requires PyAudio to be installed.
"""

from __future__ import annotations

import io
import time
import wave
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from core.logger import get_logger
from core.models import ListenerClosedError, SpeechError
from speech.trace import VoiceTrace
from utils.config import SpeechSettings, WakeWordSettings

__all__ = [
    "ConsoleListener",
    "Listener",
    "NullListener",
    "OpenWakeWordListener",
    "SpeechRecognitionListener",
    "Transcript",
    "WhisperListener",
    "create_listener",
]

_LOGGER = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Transcript:
    """A single recognised utterance.

    ``text`` is empty when nothing intelligible was heard; callers should treat
    that as "keep listening" rather than as an error.

    ``error`` distinguishes *why* the text is empty.  Plain silence leaves it
    blank, while a mangled phrase or an unreachable speech service sets a short
    human readable reason that the CLI can surface without the loop having to
    know anything about recognisers.
    """

    text: str = ""
    confidence: float = 0.0
    engine: str = ""
    error: str = ""

    def __bool__(self) -> bool:
        return bool(self.text.strip())


@runtime_checkable
class Listener(Protocol):
    """Anything that can turn speech into text."""

    def start(self) -> None:
        """Acquire audio devices / load models.  Idempotent."""

    def listen(self) -> Transcript:
        """Block until one utterance is captured, then transcribe it."""

    def stop(self) -> None:
        """Release resources.  Idempotent."""


# ---------------------------------------------------------------------------
# Microphone capture shared by the audio backends
# ---------------------------------------------------------------------------


class _MicrophoneSource:
    """Thin wrapper around ``speech_recognition`` microphone capture.

    Both audio listeners share this so that capture tuning (energy threshold,
    pause detection, ambient calibration) lives in exactly one place.
    """

    def __init__(self, settings: SpeechSettings) -> None:
        self._settings = settings
        self._recognizer: Any | None = None
        self._microphone: Any | None = None
        self._module: Any | None = None

    @property
    def module(self) -> Any:
        if self._module is None:  # pragma: no cover - import guard
            raise SpeechError("Microphone source used before start()")
        return self._module

    @property
    def recognizer(self) -> Any:
        if self._recognizer is None:  # pragma: no cover - import guard
            raise SpeechError("Microphone source used before start()")
        return self._recognizer

    def start(self) -> None:
        if self._microphone is not None:
            return
        try:
            import speech_recognition as sr
        except ImportError as exc:  # pragma: no cover - depends on environment
            raise SpeechError(
                "SpeechRecognition is not installed. Run: pip install -r requirements.txt"
            ) from exc

        self._module = sr
        recognizer = sr.Recognizer()
        recognizer.energy_threshold = self._settings.energy_threshold
        recognizer.dynamic_energy_threshold = self._settings.dynamic_energy
        # How much silence ends a phrase.  Too low and long commands get cut in
        # half; too high and the assistant feels sluggish.
        recognizer.pause_threshold = self._settings.pause_threshold
        self._recognizer = recognizer

        try:
            self._microphone = sr.Microphone(device_index=self._settings.device_index)
        except Exception as exc:
            # Deliberately broad: this third party call reports a missing
            # PyAudio as AttributeError, a bad device_index as AssertionError
            # and a busy device as OSError.  All of them mean the same thing to
            # the user, and none of them should reach them as a traceback.
            raise SpeechError(
                f"No microphone available ({exc}). "
                f"Check speech.device_index in settings.yaml, "
                f"or use --console for keyboard input."
            ) from exc

        self.calibrate()
        _LOGGER.info(
            "Microphone started (device=%s, energy threshold=%.0f)",
            (
                self._settings.device_index
                if self._settings.device_index is not None
                else "default"
            ),
            recognizer.energy_threshold,
        )

    def calibrate(self) -> None:
        """Measure the room's noise floor so silence detection works.

        Called once at startup, and again by the loop after repeated capture
        failures - ambient noise changes when a fan starts or a window opens.
        """
        if self._microphone is None or self._settings.calibration_seconds <= 0:
            return
        try:
            with self._microphone as source:
                self.recognizer.adjust_for_ambient_noise(
                    source, duration=self._settings.calibration_seconds
                )
        except OSError as exc:  # pragma: no cover - depends on hardware
            raise SpeechError(f"Microphone became unavailable: {exc}") from exc
        _LOGGER.debug(
            "Calibrated microphone, energy threshold=%.1f",
            self.recognizer.energy_threshold,
        )

    def capture(self) -> Any | None:
        """Record one phrase.

        Returns:
            The captured audio, or ``None`` when nobody spoke before the
            timeout - which is the normal case in a continuous loop and must
            not be treated as an error.

        Raises:
            SpeechError: When the audio device itself fails (unplugged,
                claimed by another application).
        """
        if self._microphone is None:
            self.start()
        assert self._microphone is not None  # narrowed by start()
        try:
            with self._microphone as source:
                return self.recognizer.listen(
                    source,
                    timeout=self._settings.listen_timeout,
                    phrase_time_limit=self._settings.phrase_time_limit,
                )
        except self.module.WaitTimeoutError:
            return None
        except OSError as exc:
            # The device vanished mid-session; let the loop decide whether to
            # retry or give up rather than crashing the process here.
            raise SpeechError(f"Microphone error: {exc}") from exc

    def stop(self) -> None:
        self._microphone = None
        self._recognizer = None


# ---------------------------------------------------------------------------
# Phase 1: SpeechRecognition
# ---------------------------------------------------------------------------


class SpeechRecognitionListener:
    """Phase 1 listener built on the ``SpeechRecognition`` package."""

    def __init__(
        self,
        settings: SpeechSettings,
        *,
        on_partial: Callable[[str], None] | None = None,
    ) -> None:
        self._settings = settings
        self._source = _MicrophoneSource(settings)
        #: Built on first use only, when the online recogniser fails.
        self._whisper_fallback: WhisperListener | None = None
        # Where interim results would go. Never called today: every backend
        # SpeechRecognition exposes is one-shot (it has no streaming API), so
        # there is no partial to report until a streaming recogniser is added
        # here. See core/transcript.py.
        self._on_partial = on_partial

    def start(self) -> None:
        self._source.start()
        _LOGGER.info(
            "Speech engine ready (speech_recognition/%s)", self._settings.recognizer
        )

    def listen(self) -> Transcript:
        audio = self._source.capture()
        if audio is None:
            return Transcript(engine=self._settings.recognizer)
        return self._transcribe(audio)

    def _transcribe(self, audio: Any) -> Transcript:
        """Turn captured audio into text.

        Recognition problems are returned as data, never raised: an
        unintelligible phrase or a dropped internet connection is a normal
        event in a continuous loop, and the loop keeps going.
        """
        recognizer = self._source.recognizer
        backend = self._settings.recognizer
        try:
            if backend == "sphinx":
                text = recognizer.recognize_sphinx(audio)
            elif backend == "whisper":
                text = recognizer.recognize_whisper(
                    audio, language=self._settings.whisper.language or "en"
                )
            else:
                text = recognizer.recognize_google(audio, language=self._settings.language)
        except self._source.module.UnknownValueError:
            _LOGGER.debug("Speech was not intelligible")
            return Transcript(engine=backend, error="I did not catch that.")
        except self._source.module.RequestError as exc:
            # Typically no internet, or the free Google endpoint rate limiting.
            _LOGGER.warning("Speech backend %s unavailable: %s", backend, exc)
            fallback = self._transcribe_with_whisper(audio)
            if fallback is not None:
                return fallback
            return Transcript(
                engine=backend,
                error=f"Speech service unavailable ({exc}). Check your connection.",
            )
        return Transcript(text=str(text).strip(), confidence=1.0, engine=backend)

    def _transcribe_with_whisper(self, audio: Any) -> Transcript | None:
        """Re-transcribe locally when the online recogniser is unreachable.

        The phrase is already recorded, so this costs one local decode rather
        than asking the user to repeat themselves. Returns ``None`` when
        faster-whisper is not installed, leaving the caller to report the
        original network error.
        """
        listener = self._whisper_fallback
        if listener is None:
            try:
                listener = WhisperListener(self._settings)
                listener.start()
            except SpeechError as exc:
                _LOGGER.debug("No Whisper fallback available: %s", exc)
                return None
            self._whisper_fallback = listener

        try:
            pcm = audio.get_raw_data(convert_rate=16000, convert_width=2)
            transcript = listener.transcribe_pcm(pcm, 16000, 2)
        except Exception:  # pragma: no cover - a fallback must never be fatal
            _LOGGER.debug("Whisper fallback failed", exc_info=True)
            return None

        _LOGGER.info("Transcribed locally with Whisper instead")
        return transcript

    def transcribe_pcm(self, pcm: bytes, rate: int, sample_width: int) -> Transcript:
        """Transcribe audio that somebody else recorded.

        The counterpart to :meth:`WhisperListener.transcribe_pcm`, and the
        reason :class:`OpenWakeWordListener` no longer has to reopen the
        microphone: the wake word gate already has the phrase on tape, so
        asking the user to say it a second time is pure loss.

        Goes through the same :meth:`_transcribe` as :meth:`listen`, so the
        backend choice and the Google-to-Whisper fallback behave identically
        whichever way the audio arrived.
        """
        audio = self._source.module.AudioData(pcm, rate, sample_width)
        return self._transcribe(audio)

    def recalibrate(self) -> None:
        """Re-measure ambient noise; used by the loop to recover from silence."""
        self._source.calibrate()

    def stop(self) -> None:
        self._source.stop()


# ---------------------------------------------------------------------------
# Phase 2: faster-whisper
# ---------------------------------------------------------------------------


class WhisperListener:
    """Fully local listener using ``faster-whisper``.

    Capture still uses ``SpeechRecognition`` (it provides good silence
    detection); only the transcription step changes.  The model is loaded once
    in :meth:`start` because loading costs a few seconds.
    """

    def __init__(self, settings: SpeechSettings) -> None:
        self._settings = settings
        self._source = _MicrophoneSource(settings)
        self._model: Any | None = None

    def start(self) -> None:
        self._source.start()
        if self._model is not None:
            return
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise SpeechError(
                "faster-whisper is not installed. Run: pip install faster-whisper"
            ) from exc

        whisper = self._settings.whisper
        _LOGGER.info("Loading faster-whisper model %s ...", whisper.model_size)
        try:
            self._model = WhisperModel(
                whisper.model_size, device=whisper.device, compute_type=whisper.compute_type
            )
        except Exception as exc:
            raise SpeechError(
                f"Could not load faster-whisper model {whisper.model_size!r} "
                f"(device={whisper.device}, compute_type={whisper.compute_type}): {exc}"
            ) from exc
        _LOGGER.info("Speech engine ready (faster-whisper/%s)", whisper.model_size)

    def listen(self) -> Transcript:
        audio = self._source.capture()
        if audio is None:
            return Transcript(engine="faster-whisper")
        if self._model is None:  # pragma: no cover - defensive
            raise SpeechError("WhisperListener.listen() called before start()")

        whisper = self._settings.whisper
        segments, info = self._model.transcribe(
            io.BytesIO(audio.get_wav_data()),
            beam_size=whisper.beam_size,
            language=whisper.language,
            vad_filter=True,
        )
        text = " ".join(segment.text.strip() for segment in segments).strip()
        confidence = float(getattr(info, "language_probability", 1.0) or 1.0)
        return Transcript(text=text, confidence=confidence, engine="faster-whisper")

    def transcribe_pcm(self, pcm: bytes, rate: int, sample_width: int) -> Transcript:
        """Transcribe raw mono PCM that somebody else already captured.

        Added so :class:`OpenWakeWordListener` can transcribe audio from the
        stream it already has open, instead of making this class reopen the
        microphone and lose whatever was said in between.
        """
        if self._model is None:  # pragma: no cover - defensive
            raise SpeechError("WhisperListener.transcribe_pcm() called before start()")
        if not pcm:
            return Transcript(engine="faster-whisper")

        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(sample_width)
            handle.setframerate(rate)
            handle.writeframes(pcm)
        buffer.seek(0)

        whisper = self._settings.whisper
        segments, info = self._model.transcribe(
            buffer,
            beam_size=whisper.beam_size,
            language=whisper.language,
            vad_filter=True,
        )
        text = " ".join(segment.text.strip() for segment in segments).strip()
        confidence = float(getattr(info, "language_probability", 1.0) or 1.0)
        return Transcript(text=text, confidence=confidence, engine="faster-whisper")

    def stop(self) -> None:
        self._source.stop()
        self._model = None


# ---------------------------------------------------------------------------
# Phase 3: openWakeWord audio-level gating
# ---------------------------------------------------------------------------


class OpenWakeWordListener:
    """Gates the microphone on ``openWakeWord`` before any transcription runs.

    ``wake_word.words`` doubles as the list of openWakeWord model names (the
    pretrained ``hey_jarvis``, or a path to a custom ``.onnx``/``.tflite``
    model) - no separate setting, so renaming the assistant's wake word stays
    a one line change.  Detection happens on small raw audio frames, which
    costs far less CPU than continuously transcribing; *inner* (typically a
    :class:`WhisperListener`) only starts - loading its model - the first
    time the wake word actually fires, so a heavy model never delays startup
    and is never reloaded per utterance.

    Because gating already happened here, :func:`create_wake_word_detector`
    pairs ``engine: openwakeword`` with :class:`~speech.wakeword.AlwaysActiveDetector`
    - every transcript this listener returns is already a real command.
    """

    #: openWakeWord expects 16 kHz mono 16-bit frames of exactly this length.
    FRAME_SAMPLES = 1280  # 80 ms at 16 kHz
    RATE = 16000
    SAMPLE_WIDTH = 2  # paInt16

    #: Audio kept from *before* the wake word fires. openWakeWord reports a
    #: detection a few frames after the word actually started, and people run
    #: "Friday open backend" together with no pause - without this the first
    #: syllable of the command is already gone by the time we start keeping
    #: frames.
    PREROLL_FRAMES = 8  # 640 ms

    #: Consecutive loud frames before the endpointer believes someone is
    #: speaking. One frame is not enough: the wake cue beep, a door, or a key
    #: press would open the phrase and then the trailing-silence rule would
    #: close it again before the user had said anything.
    SPEECH_ONSET_FRAMES = 3  # 240 ms

    #: How much louder than the measured room a frame must be to count as
    #: speech, and the range that multiple is allowed to produce. The clamps
    #: matter more than the multiplier: a dead-silent room would otherwise
    #: make every rustle "speech", and a roaring one would swallow a whisper.
    NOISE_MULTIPLIER = 2.5
    MIN_ENERGY_THRESHOLD = 120
    MAX_ENERGY_THRESHOLD = 4000

    #: Weight of each new frame in the rolling noise floor. Low, because the
    #: floor should follow the room over seconds rather than track a cough.
    NOISE_SMOOTHING = 0.05

    #: A wake score this fraction of the threshold is someone trying, not the
    #: room; worth saying so, at most this often.
    NEAR_MISS_FRACTION = 0.6
    NEAR_MISS_LOG_SECONDS = 2.0

    def __init__(
        self,
        settings: WakeWordSettings,
        inner: Listener,
        *,
        speech: SpeechSettings | None = None,
        on_wake: Callable[[], None] | None = None,
    ) -> None:
        self._settings = settings
        self._inner = inner
        self._speech = speech
        # Fired the instant the wake word is detected, before any capture, so
        # the "go ahead" beep reaches the user while they can still act on it.
        self._on_wake = on_wake
        self._inner_started = False
        self._model: Any | None = None
        self._pyaudio_module: Any | None = None
        self._pyaudio: Any | None = None
        self._stream: Any | None = None
        self._preroll: deque[bytes] = deque(maxlen=self.PREROLL_FRAMES)
        self._trace = VoiceTrace()
        #: Rolling RMS of the room, measured from the frames that go past
        #: while waiting for the wake word - those are non-speech by
        #: definition, so this costs nothing extra. ``None`` until the first
        #: frame has been read; see :meth:`_energy_threshold`.
        self._noise_floor: float | None = None
        #: Highest wake score seen since the last detection, and when it was
        #: last reported. Purely for diagnosing "it did not hear me".
        self._best_since_detection = 0.0
        self._last_near_miss_log = 0.0

    def start(self) -> None:
        """Load the wake word model, open the audio stream, and pre-warm the
        transcription model.

        ``inner`` is started here rather than on the first detection: loading
        faster-whisper takes seconds, and doing it *between* hearing the wake
        word and recording the command meant the whole first command was
        spoken into a microphone that was not listening yet.
        """
        if self._model is not None:
            return
        try:
            from openwakeword.model import Model
        except ImportError as exc:
            raise SpeechError(
                "openwakeword is not installed. Run: pip install openwakeword"
            ) from exc
        try:
            import pyaudio
        except ImportError as exc:
            raise SpeechError(
                "PyAudio is not installed. Run: pip install -r requirements.txt"
            ) from exc

        model_names = list(self._settings.words)
        if not model_names:
            raise SpeechError("wake_word.words must name at least one openWakeWord model")

        # `words` defaults to the *spoken* wake words, so it routinely holds
        # phrases with no pretrained model behind them ("hello jarvis"). Drop
        # those with a warning instead of letting one take the whole voice
        # loop offline while its siblings ("hey jarvis") resolve fine.
        usable, unusable = self._resolve_models(model_names)
        if unusable:
            _LOGGER.warning(
                "No openWakeWord model for %s - ignoring; listening for %s",
                ", ".join(repr(name) for name in unusable),
                ", ".join(repr(name) for name in usable) or "nothing",
            )
        if not usable:
            available = self._pretrained_names()
            if not available:
                # openWakeWord ships no weights: they are downloaded on first
                # use, which never happened here (or the bundle omitted them).
                raise SpeechError(
                    "No openWakeWord models are downloaded. Run: python -c "
                    '"import openwakeword.utils as u; u.download_models()"'
                )
            raise SpeechError(
                f"No openWakeWord model matches any of wake_word.words "
                f"{model_names}. Set wake_word.words to a pretrained model name "
                f"({', '.join(available)}) or the path to a custom .onnx model."
            )

        try:
            self._model = Model(wakeword_models=usable, inference_framework="onnx")
        except Exception as exc:
            raise SpeechError(
                f"Could not load openWakeWord model(s) {usable}: {exc}"
            ) from exc

        self._pyaudio_module = pyaudio
        self._pyaudio = pyaudio.PyAudio()
        try:
            self._stream = self._pyaudio.open(
                format=pyaudio.paInt16,
                channels=1,
                rate=16000,
                input=True,
                frames_per_buffer=self.FRAME_SAMPLES,
            )
        except Exception as exc:
            self._pyaudio.terminate()
            self._pyaudio = None
            raise SpeechError(
                f"No microphone available for wake word detection ({exc})"
            ) from exc
        _LOGGER.info("Wake word engine ready (openWakeWord/%s)", ", ".join(usable))

        # Pre-warm the transcription model now, while nobody is waiting on it.
        if not self._inner_started:
            warm = time.perf_counter()
            self._inner.start()
            self._inner_started = True
            _LOGGER.info(
                "Transcription model pre-warmed in %.0f ms",
                (time.perf_counter() - warm) * 1000.0,
            )

    @staticmethod
    def _pretrained_filenames() -> list[str] | None:
        """Filenames of the pretrained ONNX models present on disk.

        ``None`` means the installed openWakeWord does not expose the lookup at
        all - the signal for :meth:`_resolve_models` to stop second-guessing it
        and let ``Model`` rule.  An empty list is different and meaningful: the
        lookup worked and *nothing* is downloaded, which is worth its own error
        rather than an onnxruntime "file doesn't exist" from three frames down.
        """
        import os

        import openwakeword

        paths = getattr(openwakeword, "get_pretrained_model_paths", None)
        if paths is None:  # pragma: no cover - only on an unexpected version
            return None
        try:
            return [
                os.path.basename(path) for path in paths("onnx") if os.path.exists(path)
            ]
        except Exception:  # pragma: no cover - defensive
            _LOGGER.debug("Could not list pretrained models", exc_info=True)
            return None

    @classmethod
    def _pretrained_names(cls) -> list[str]:
        """The pretrained model names, for naming the real options in an error."""
        import os

        return sorted(
            os.path.splitext(name)[0].rsplit("_v", 1)[0]
            for name in cls._pretrained_filenames() or ()
        )

    @classmethod
    def _resolve_models(cls, names: list[str]) -> tuple[list[str], list[str]]:
        """Split *names* into the ones openWakeWord can load and the ones it cannot.

        Mirrors the matching ``openwakeword.model.Model`` does internally - an
        existing file path, or a name whose spaces-as-underscores form appears
        in a bundled model's filename - so an unusable entry is caught here,
        cheaply, instead of aborting construction of the whole model set.

        Duplicates are dropped: several spoken phrases routinely resolve to the
        same model (both "friday" and "hey friday" would hit a ``hey_friday``
        model), and loading it twice buys nothing but startup time.

        When the pretrained list is unavailable every name is passed through
        untouched, leaving the verdict to ``Model`` exactly as before.
        """
        import os

        filenames = cls._pretrained_filenames()
        if filenames is None:
            return list(names), []

        usable: list[str] = []
        unusable: list[str] = []
        seen: set[str] = set()
        for name in names:
            if os.path.exists(name):
                key = os.path.splitext(os.path.basename(name))[0]
            else:
                needle = name.replace(" ", "_")
                match = next((f for f in filenames if needle in f), None)
                if match is None:
                    unusable.append(name)
                    continue
                key = match
            if key in seen:
                continue
            seen.add(key)
            usable.append(name)
        return usable, unusable

    def listen(self) -> Transcript:
        """Block until the wake word fires, then capture and transcribe it.

        The command is captured from the *same* already-open stream the wake
        word was detected on. Handing off to ``inner.listen()`` here used to
        reopen the microphone as a second device, and everything spoken
        during that reopen was lost - the single biggest cause of having to
        repeat a command.
        """
        if self._model is None or self._stream is None:
            raise SpeechError("OpenWakeWordListener.listen() called before start()")

        self._trace.begin()
        # Whatever piled up while the last turn was being planned, executed
        # and spoken is stale by now - and on speakers it contains Friday's
        # own reply, which the detector would happily listen to.
        self._drain_stream()
        if not self._wait_for_wake_word():
            self._trace.emit("wake-read-error")
            return Transcript(engine="openwakeword")  # capture hiccup; loop again

        # Beep first, from the detection thread, so "go ahead" reaches the
        # user before recording rather than after transcription.
        if self._on_wake is not None:
            self._trace.mark("beep_start")
            try:
                self._on_wake()
            except Exception:  # pragma: no cover - a cue must never be fatal
                _LOGGER.debug("Wake cue failed", exc_info=True)
            self._trace.mark("beep_end")
            # winsound.Beep blocks, and the cue is audible to the microphone:
            # without this the first frames of the "command" are the beep.
            self._drain_stream()

        pcm = self._capture_command()
        self._trace.mark("capture_ended")
        duration = len(pcm) / (self.RATE * self.SAMPLE_WIDTH)
        self._trace.fact("audio_s", f"{duration:.2f}")

        transcribe = getattr(self._inner, "transcribe_pcm", None)
        if not callable(transcribe):
            # Every listener shipped today implements transcribe_pcm, so this
            # is a defect rather than a design choice: the phrase just recorded
            # above is discarded and the microphone reopened, which means the
            # user is asked to say the whole thing again. Loud on purpose.
            _LOGGER.warning(
                "%s cannot transcribe captured audio - reopening the microphone, "
                "which will ask the user to repeat the command",
                type(self._inner).__name__,
            )
            self._trace.emit("delegated")
            return self._inner.listen()

        transcript = transcribe(pcm, self.RATE, self.SAMPLE_WIDTH)
        self._trace.mark("transcribed")
        self._trace.fact("text", repr(transcript.text))
        self._trace.emit("ok" if transcript.text else "empty")
        return transcript

    def _wait_for_wake_word(self) -> bool:
        """Read frames until a model scores above the threshold.

        Frames are kept in a short pre-roll buffer so the audio leading into
        the detection is still available for the command capture.
        """
        import numpy as np

        try:
            while True:
                raw = self._stream.read(self.FRAME_SAMPLES, exception_on_overflow=False)
                self._preroll.append(raw)
                # Nobody has said the wake word yet, so this frame is the room.
                self._observe_noise(raw)
                frame = np.frombuffer(raw, dtype=np.int16)
                scores = self._model.predict(frame)
                best = max(scores.values()) if scores else 0.0
                if best >= self._settings.threshold:
                    self._trace.mark("wake_detected")
                    self._trace.fact("wake_confidence", f"{best:.3f}")
                    self._trace.fact("wake_threshold", self._settings.threshold)
                    _LOGGER.info(
                        "Wake word detected (confidence %.3f >= %.2f)",
                        best,
                        self._settings.threshold,
                    )
                    self._best_since_detection = 0.0
                    self._model.reset()
                    return True
                self._note_near_miss(best)
        except OSError as exc:
            raise SpeechError(f"Wake word microphone error: {exc}") from exc

    def _drain_stream(self) -> None:
        """Discard whatever the input buffer has been holding.

        PyAudio keeps recording into its buffer while we are busy elsewhere,
        so without this the next read returns audio from seconds ago. Bounded
        by what is already available, so it never blocks waiting for more.
        """
        stream = self._stream
        if stream is None:
            return
        available = getattr(stream, "get_read_available", None)
        if not callable(available):  # pragma: no cover - fakes may omit it
            return
        try:
            pending = int(available())
            while pending >= self.FRAME_SAMPLES:
                stream.read(self.FRAME_SAMPLES, exception_on_overflow=False)
                pending -= self.FRAME_SAMPLES
        except OSError as exc:  # pragma: no cover - draining must never be fatal
            _LOGGER.debug("Could not drain the audio buffer: %s", exc)

    def _note_near_miss(self, best: float) -> None:
        """Report wake attempts that almost fired.

        Without this a sub-threshold score is computed every 80 ms and thrown
        away, so "it did not hear me" produces no evidence at all - the single
        biggest blind spot when someone reports having to repeat themselves.
        Rate limited, and silent about the vast majority of frames, which are
        just room noise scoring near zero.
        """
        if best <= self._best_since_detection:
            return
        self._best_since_detection = best
        threshold = self._settings.threshold
        if best < threshold * self.NEAR_MISS_FRACTION:
            return  # not an attempt, just the room
        now = time.monotonic()
        if now - self._last_near_miss_log < self.NEAR_MISS_LOG_SECONDS:
            return
        self._last_near_miss_log = now
        _LOGGER.info(
            "Wake word almost detected (confidence %.3f < %.2f) - say it a "
            "little more clearly, or lower wake_word.threshold",
            best,
            threshold,
        )

    def _observe_noise(self, raw: bytes) -> None:
        """Fold one non-speech frame into the rolling noise floor."""
        import audioop

        level = float(audioop.rms(raw, self.SAMPLE_WIDTH))
        if self._noise_floor is None:
            self._noise_floor = level
            return
        smoothing = self.NOISE_SMOOTHING
        self._noise_floor = (1.0 - smoothing) * self._noise_floor + smoothing * level

    def _energy_threshold(self) -> int:
        """The RMS a frame must reach to count as speech, for *this* room.

        ``speech.energy_threshold`` is a fixed number chosen for a typical
        desk. The configured value is kept as a floor rather than used
        directly, because the same 300 that works there means "every frame is
        speech" in a noisy room and "no frame ever is" on a quiet, low-gain
        microphone - the two ways this endpointer fails.

        Note this is deliberately *not* ``recognizer.energy_threshold``: that
        belongs to the SpeechRecognition microphone, a different device handle
        from the PyAudio stream these frames come from.
        """
        configured = self._speech.energy_threshold if self._speech else 300
        if self._noise_floor is None:
            return int(configured)
        measured = self._noise_floor * self.NOISE_MULTIPLIER
        return int(
            min(
                max(measured, self.MIN_ENERGY_THRESHOLD, configured * 0.5),
                self.MAX_ENERGY_THRESHOLD,
            )
        )

    def recalibrate(self) -> None:
        """Forget the measured room, so the next frames re-establish it.

        ``core.assistant`` calls this after a listen failure. Without it the
        probe there finds nothing on this class and the recovery step silently
        does nothing.
        """
        self._noise_floor = None

    def _capture_command(self) -> bytes:
        """Record until the speaker stops, from the stream already open.

        Endpointing is energy based against the same knobs the
        SpeechRecognition path uses (``pause_threshold``,
        ``phrase_time_limit``, ``listen_timeout``), so tuning one tunes both.
        """
        import audioop

        speech = self._speech
        pause_s = speech.pause_threshold if speech else 0.8
        max_s = speech.phrase_time_limit if speech else 10.0
        lead_in_s = speech.listen_timeout if speech else 6.0
        threshold = self._energy_threshold()

        frame_s = self.FRAME_SAMPLES / self.RATE
        # Pre-roll first: this is the audio that used to be thrown away.
        frames: list[bytes] = list(self._preroll)
        self._preroll.clear()
        self._trace.mark("capture_started")
        self._trace.fact("preroll_frames", len(frames))
        self._trace.fact("energy_threshold", threshold)

        silent_for = 0.0
        spoken_for = 0.0
        heard_speech = False
        loud_run = 0

        while spoken_for < max_s:
            try:
                raw = self._stream.read(self.FRAME_SAMPLES, exception_on_overflow=False)
            except OSError as exc:
                # Device hiccup mid-phrase. Whatever was already captured is
                # still worth transcribing - throwing away a command the user
                # actually finished saying is exactly the "say it again"
                # behaviour this capture path exists to remove.
                if frames:
                    _LOGGER.debug("Audio read failed mid-capture: %s", exc)
                    break
                raise SpeechError(f"Microphone error while recording: {exc}") from exc
            frames.append(raw)
            spoken_for += frame_s

            if audioop.rms(raw, self.SAMPLE_WIDTH) >= threshold:
                loud_run += 1
                # Sustained, not instantaneous. A single loud frame is the
                # wake cue bleeding back through the speakers, or a keypress;
                # treating it as the start of the phrase means the trailing
                # silence rule below then fires during the user's reaction
                # gap and the recording stops before they say anything.
                if loud_run >= self.SPEECH_ONSET_FRAMES:
                    heard_speech = True
                    silent_for = 0.0
                continue

            loud_run = 0
            silent_for += frame_s
            if heard_speech and silent_for >= pause_s:
                break  # trailing silence - the phrase is over
            if not heard_speech and silent_for >= lead_in_s:
                break  # nobody ever started; hand back what we have

        self._trace.fact("heard_speech", heard_speech)
        return b"".join(frames)

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop_stream()
                self._stream.close()
            except Exception:
                _LOGGER.debug("Wake word audio stream did not close cleanly", exc_info=True)
            self._stream = None
        if self._pyaudio is not None:
            self._pyaudio.terminate()
            self._pyaudio = None
        self._model = None
        if self._inner_started:
            self._inner.stop()
            self._inner_started = False


# ---------------------------------------------------------------------------
# Keyboard fallback
# ---------------------------------------------------------------------------


class ConsoleListener:
    """Reads typed commands - lets the full pipeline run without audio."""

    def __init__(self, prompt: str = "you> ") -> None:
        self._prompt = prompt

    def start(self) -> None:
        _LOGGER.info("Console listener ready (type commands, Ctrl+C to quit)")

    def listen(self) -> Transcript:
        """Read one line.

        Raises:
            ListenerClosedError: When stdin is exhausted.  Unlike a silent
                microphone this is terminal - without it, piping input would
                spin the assistant loop forever on end-of-file.
        """
        try:
            text = input(self._prompt)
        except EOFError as exc:
            raise ListenerClosedError("End of input") from exc
        return Transcript(text=text.strip(), confidence=1.0, engine="console")

    def stop(self) -> None:
        return None


class NullListener:
    """Hears nothing, ever - the assistant runs on typed commands alone.

    Used when there is no microphone to open (``desktop.app`` falls back to
    this rather than letting the whole assistant die, and ``speech.engine:
    none`` selects it deliberately).  Commands arrive through
    :meth:`core.assistant.Assistant.handle_command` instead - from the
    dashboard, over ``POST /api/assistant/command``.

    :class:`ConsoleListener` cannot serve here: a windowed exe has no stdin,
    where ``input()`` raises immediately rather than blocking, and the loop
    would spin at full CPU. This returns silence on a timer instead, which
    keeps the tick that fires due reminders (see
    :meth:`~core.assistant.Assistant._check_reminders`) without burning a core.
    """

    #: Long enough that an idle machine stays idle, short enough that a
    #: reminder is never noticeably late.
    TICK_SECONDS = 0.5

    def start(self) -> None:
        _LOGGER.info("No audio input - listening is disabled, type commands instead")

    def listen(self) -> Transcript:
        time.sleep(self.TICK_SECONDS)
        return Transcript(engine="none")

    def stop(self) -> None:
        return None


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------


def create_listener(
    settings: SpeechSettings, *, on_partial: Callable[[str], None] | None = None
) -> Listener:
    """Build the listener named by ``settings.engine``.

    ``on_partial`` is where a streaming recogniser would publish interim
    results. No backend here emits any yet - it is accepted so that adding
    one is a change to a single listener rather than to every caller in
    between (see :mod:`core.transcript`).

    Raises:
        SpeechError: When the engine name is not recognised.
    """
    factories: dict[str, Any] = {
        "speech_recognition": lambda: SpeechRecognitionListener(
            settings, on_partial=on_partial
        ),
        "whisper": lambda: WhisperListener(settings),
        "console": ConsoleListener,
        "none": NullListener,
    }
    factory = factories.get(settings.engine)
    if factory is None:  # pragma: no cover - guarded by config validation
        raise SpeechError(f"Unsupported speech engine: {settings.engine!r}")
    return factory()
