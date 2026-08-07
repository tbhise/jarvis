"""Console status reporting for the interactive loop.

Voice mode needs visible feedback - logs on stderr are not a user interface.
Presentation is kept out of :class:`~core.assistant.Assistant` the same way
every other concern is: behind a protocol, injected at the composition root.
``SilentStatusReporter`` is the default, so nothing in the library layer prints
unless the CLI asks it to.

The console reporter is deliberately stateful in one respect: repeating the
"Listening..." prompt after every silent timeout would scroll the screen for no
reason, so consecutive identical prompts are suppressed.
"""

from __future__ import annotations

import sys
import threading
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol, TextIO, runtime_checkable

__all__ = [
    "ConsoleStatusReporter",
    "RecordingStatusReporter",
    "SessionInfo",
    "SilentStatusReporter",
    "StatusReporter",
    "VoiceEvent",
    "supports_emoji",
]

#: Width of the status panel rule.
PANEL_WIDTH = 44

#: Emoji markers and their plain-text fallbacks for legacy Windows code pages.
_MARKERS: dict[str, tuple[str, str]] = {
    "listening": ("\N{STUDIO MICROPHONE}", "[mic]"),
    "heard": ("\N{SPEECH BALLOON}", "[heard]"),
    "working": ("\N{HIGH VOLTAGE SIGN}", "[work]"),
    "ok": ("\N{WHITE HEAVY CHECK MARK}", "[ok]"),
    "warn": ("\N{WARNING SIGN}", "[warn]"),
    "fail": ("\N{CROSS MARK}", "[fail]"),
    "ready": ("\N{ROBOT FACE}", "[bot]"),
    "stop": ("\N{WAVING HAND SIGN}", "[bye]"),
}


@dataclass(frozen=True, slots=True)
class SessionInfo:
    """What the startup panel displays.

    Built at the composition root, because that is the only place that knows
    which concrete engines were selected.  The assistant never sees it.
    """

    name: str = ""
    wake_word: str = ""
    speech_engine: str = "unknown"
    voice_engine: str = "unknown"
    planner: str = "Rule Planner"
    mode: str = "voice"

    def rows(self) -> tuple[tuple[str, str], ...]:
        return (
            ("Wake Word", self.wake_word),
            ("Speech", self.speech_engine),
            ("Voice", self.voice_engine),
            ("Planner", self.planner),
        )


@runtime_checkable
class StatusReporter(Protocol):
    """Renders what the assistant is doing, for a human watching the terminal."""

    def ready(self, name: str) -> None:
        """The assistant has finished starting up."""

    def listening(self) -> None:
        """Waiting for speech."""

    def heard(self, text: str) -> None:
        """A transcript came back from the recogniser."""

    def ignored(self, text: str) -> None:
        """Speech was transcribed but was not addressed to the assistant."""

    def command(self, text: str) -> None:
        """A command was extracted and is about to be planned."""

    def executing(self, steps: int) -> None:
        """A plan of *steps* actions is about to run."""

    def finished(self, *, success: bool, message: str = "") -> None:
        """A plan finished."""

    def notice(self, message: str) -> None:
        """Ordinary information."""

    def warning(self, message: str) -> None:
        """A recoverable problem the user should know about."""

    def stopped(self) -> None:
        """The loop has ended."""


@dataclass(frozen=True, slots=True)
class VoiceEvent:
    """One thing the assistant heard, and what it decided about it."""

    #: heard | ignored | command | warning - what happened to this utterance.
    kind: str
    text: str
    at: datetime


class RecordingStatusReporter:
    """Keeps the last few utterances so a GUI can show them.

    The tray app has no terminal, so ``ConsoleStatusReporter`` writes to a
    stdout nobody can see and ``SilentStatusReporter`` discards everything -
    which means "I heard you and ignored you, there was no wake word" and "I
    heard you and ran it" look identical to anyone not reading the log file.
    This keeps a short ring buffer that ``/api/home`` can publish.

    Written from the assistant thread and read from an API thread, so the
    deque is guarded; ``maxlen`` keeps it bounded without any eviction logic.
    """

    def __init__(self, limit: int = 12) -> None:
        self._events: deque[VoiceEvent] = deque(maxlen=limit)
        self._lock = threading.Lock()

    def _record(self, kind: str, text: str) -> None:
        if not text.strip():
            return
        with self._lock:
            self._events.append(VoiceEvent(kind, text.strip(), datetime.now(UTC)))

    def recent(self) -> list[VoiceEvent]:
        """Newest last - the order a transcript log reads in."""
        with self._lock:
            return list(self._events)

    def ready(self, name: str) -> None: ...

    def listening(self) -> None: ...

    def heard(self, text: str) -> None:
        self._record("heard", text)

    def ignored(self, text: str) -> None:
        self._record("ignored", text)

    def command(self, text: str) -> None:
        self._record("command", text)

    def executing(self, steps: int) -> None: ...

    def finished(self, *, success: bool, message: str = "") -> None: ...

    def notice(self, message: str) -> None: ...

    def warning(self, message: str) -> None:
        self._record("warning", message)

    def stopped(self) -> None: ...


class SilentStatusReporter:
    """Prints nothing.  The default, so importing the library is side effect free."""

    def ready(self, name: str) -> None: ...

    def listening(self) -> None: ...

    def heard(self, text: str) -> None: ...

    def ignored(self, text: str) -> None: ...

    def command(self, text: str) -> None: ...

    def executing(self, steps: int) -> None: ...

    def finished(self, *, success: bool, message: str = "") -> None: ...

    def notice(self, message: str) -> None: ...

    def warning(self, message: str) -> None: ...

    def stopped(self) -> None: ...


def supports_emoji(stream: TextIO) -> bool:
    """Return ``True`` when *stream* can encode the marker glyphs.

    ``cmd.exe`` on a legacy code page raises ``UnicodeEncodeError`` on emoji,
    which would crash the assistant mid-command - so this is checked rather
    than assumed.
    """
    encoding = getattr(stream, "encoding", None)
    if not encoding:
        return False
    try:
        "".join(emoji for emoji, _ in _MARKERS.values()).encode(encoding)
    except (UnicodeEncodeError, LookupError):
        return False
    return True


class ConsoleStatusReporter:
    """Human readable progress on stdout."""

    def __init__(
        self,
        stream: TextIO | None = None,
        *,
        emoji: bool | None = None,
        voice: bool = True,
        session: SessionInfo | None = None,
    ) -> None:
        """
        Args:
            stream: Where to write.  Defaults to stdout.
            emoji: Force emoji on or off.  ``None`` auto-detects from the
                stream's encoding.
            voice: ``False`` for typed input, where "Listening..." would be
                wrong and the listener prints its own prompt.
            session: Engine summary for the startup panel.
        """
        self._stream = stream if stream is not None else sys.stdout
        self._emoji = supports_emoji(self._stream) if emoji is None else emoji
        self._voice = voice
        self._session = session
        self._last_was_prompt = False

    # -- rendering ----------------------------------------------------------

    def _marker(self, key: str) -> str:
        emoji, plain = _MARKERS[key]
        return emoji if self._emoji else plain

    def _write(self, text: str = "", *, prompt: bool = False) -> None:
        print(text, file=self._stream, flush=True)
        self._last_was_prompt = prompt

    # -- events -------------------------------------------------------------

    def ready(self, name: str) -> None:
        """Draw the startup panel.

        This is the only multi-line output: afterwards each state change is a
        single line, so a long session never redraws the panel and never
        scrolls the terminal for no reason.
        """
        session = self._session or SessionInfo(name=name)
        rule = "-" * PANEL_WIDTH
        instruction = "Say the wake word." if self._voice else "Type a command."

        self._write()
        self._write(rule)
        self._write(f"{self._marker('ready')}  {name} Online")
        self._write(f"   {instruction}  Ctrl+C to stop.")
        self._write()
        for label, value in session.rows():
            self._write(f"   {label:<11}: {value}")
        self._write(rule)

    def listening(self) -> None:
        # In typed mode the listener prints its own "you> " prompt, and nothing
        # is being listened to.
        if not self._voice:
            return
        # Silence timeouts are normal in continuous mode; do not re-print the
        # prompt over and over while nobody is speaking.
        if self._last_was_prompt:
            return
        self._write()
        self._write(f"{self._marker('listening')}  Listening...", prompt=True)

    def heard(self, text: str) -> None:
        self._write(f"{self._marker('heard')}  Recognized: {text}")

    def ignored(self, text: str) -> None:
        self._write(f"   (ignored, no wake word) {text}")

    def command(self, text: str) -> None:
        self._write(f"   Command: {text}")

    def executing(self, steps: int) -> None:
        plural = "step" if steps == 1 else "steps"
        self._write(f"{self._marker('working')}  Executing {steps} {plural}...")

    def finished(self, *, success: bool, message: str = "") -> None:
        marker = self._marker("ok") if success else self._marker("fail")
        summary = message or ("Done." if success else "Failed.")
        self._write(f"{marker}  {summary}")

    def notice(self, message: str) -> None:
        self._write(f"   {message}")

    def warning(self, message: str) -> None:
        self._write(f"{self._marker('warn')}  {message}")

    def stopped(self) -> None:
        self._write()
        self._write(f"{self._marker('stop')}  Stopped.")
