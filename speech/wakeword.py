"""Wake word detection.

Phase 1 works on the *transcript*: an utterance counts as addressed to Jarvis
when it starts with a wake word.  Because speech recognisers mangle short
names ("jarvis" -> "jervis", "service"), matching is fuzzy.

Phase 2 (``openWakeWord``) gates on *audio* instead, upstream of transcription.
When that is in place the transcript already contains only the command, so the
assistant switches to :class:`AlwaysActiveDetector` via
``wake_word.engine: always_on`` - no change to the assistant loop itself.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Protocol, runtime_checkable

from core.logger import get_logger
from core.models import SpeechError
from utils.config import WakeWordSettings
from utils.helpers import normalize_text, similarity

__all__ = [
    "AlwaysActiveDetector",
    "TextWakeWordDetector",
    "WakeWordDetector",
    "WakeWordMatch",
    "create_wake_word_detector",
]

_LOGGER = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class WakeWordMatch:
    """Outcome of checking one utterance for the wake word.

    Attributes:
        detected: Whether Jarvis was addressed.
        command: The utterance with the wake word removed.
        wake_word: Which configured wake word matched.
    """

    detected: bool
    command: str = ""
    wake_word: str = ""

    def __bool__(self) -> bool:
        return self.detected

    @classmethod
    def miss(cls) -> WakeWordMatch:
        return cls(detected=False)


@runtime_checkable
class WakeWordDetector(Protocol):
    """Decides whether an utterance is addressed to the assistant."""

    def detect(self, transcript: str) -> WakeWordMatch:
        """Inspect *transcript* and return the command to act on."""


class TextWakeWordDetector:
    """Fuzzy prefix matching on the transcript.

    Accepts ``jarvis open vs code``, ``hey jarvis, open VS Code`` and
    misrecognitions such as ``jervis open vs code``.  A bare wake word
    (``"jarvis"``) is reported as detected with an empty command so the
    assistant can answer with an acknowledgement.
    """

    def __init__(self, settings: WakeWordSettings) -> None:
        if not settings.words:
            raise SpeechError("wake_word.words must contain at least one word")
        self._settings = settings
        # Longest first, so "hey friday" is preferred over "friday".
        self._phrases = tuple(
            sorted(
                {
                    normalized
                    for word in settings.words
                    if (normalized := normalize_text(word))
                },
                key=lambda phrase: (-len(phrase.split()), phrase),
            )
        )
        self._prefixes = tuple(
            normalize_text(prefix) for prefix in settings.prefixes if prefix.strip()
        )

    def detect(self, transcript: str) -> WakeWordMatch:
        normalized = normalize_text(transcript)
        if not normalized:
            return WakeWordMatch.miss()

        tokens = normalized.split()
        matched, consumed = self._match_prefix(tokens)

        # A politeness word may sit in front: "hey jarvis ...".  Tried only
        # after the plain form, so a wake phrase that *starts* with one
        # ("hey friday") is matched whole rather than split.
        if matched is None and len(tokens) > 1 and tokens[0] in self._prefixes:
            matched, consumed = self._match_prefix(tokens[1:])
            consumed += 1

        if matched is None:
            if self._settings.require_wake_word:
                _LOGGER.debug("Ignoring utterance without wake word: %s", normalized)
                return WakeWordMatch.miss()
            return WakeWordMatch(detected=True, command=normalized)

        command = (
            " ".join(tokens[consumed:]) if self._settings.strip_wake_word else normalized
        )
        return WakeWordMatch(detected=True, command=command.strip(), wake_word=matched)

    def _match_prefix(self, tokens: list[str]) -> tuple[str | None, int]:
        """Match the longest configured wake phrase at the start of *tokens*.

        Wake words may be phrases ("hey friday", "hello friday"), so matching
        is longest-first: a two word phrase must win over the single word it
        contains, or the leftover "friday" would be parsed as the command.

        Returns:
            The phrase that matched and how many tokens it consumed.
        """
        for phrase in self._phrases:
            length = len(phrase.split())
            if length > len(tokens):
                continue
            candidate = " ".join(tokens[:length])
            if candidate == phrase:
                return phrase, length
            if similarity(candidate, phrase) >= self._settings.fuzzy_threshold:
                _LOGGER.debug("Fuzzy wake word: heard %r, matched %r", candidate, phrase)
                return phrase, length
        return None, 0


class AlwaysActiveDetector:
    """Treats every utterance as addressed to Jarvis.

    Used for push-to-talk, for ``--console`` mode, and for ``engine:
    openwakeword`` - gating already happened at the audio level, inside
    :class:`speech.listen.OpenWakeWordListener`, before transcription ever
    ran, so by the time a transcript reaches this detector it is already a
    real command.
    """

    def detect(self, transcript: str) -> WakeWordMatch:
        command = normalize_text(transcript)
        return WakeWordMatch(detected=bool(command), command=command)


def create_wake_word_detector(settings: WakeWordSettings) -> WakeWordDetector:
    """Build the detector named by ``settings.engine``.

    ``openwakeword`` and ``always_on`` have already decided the utterance is
    for us - the audio gate fired, or every utterance counts - so the wake
    word is not *required*. It is still usually *present*: people say "Jarvis
    open youtube" in one breath, and the gate hands the whole phrase over.
    A `TextWakeWordDetector` that cannot reject anything strips that leading
    name when it is there and passes everything else through untouched, so
    the parser never has to see it.
    """
    if settings.engine in ("always_on", "openwakeword"):
        return TextWakeWordDetector(replace(settings, require_wake_word=False))
    if settings.engine == "text":
        return TextWakeWordDetector(settings)
    raise SpeechError(  # pragma: no cover - guarded by config validation
        f"Unsupported wake word engine: {settings.engine!r}"
    )
