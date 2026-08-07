"""Voice pipeline instrumentation.

One dedicated logger (``jarvis.trace``) carrying wall-clock timings and
confidences for a single wake -> capture -> transcribe turn, so a report of
"I had to repeat myself" can be answered with numbers rather than a guess.

Deliberately not a metrics framework: a turn is a handful of phases, they
happen in order on one thread, and the output has to be readable in
``assistant.log`` next to everything else. Enable with ``logging.voice_trace:
true`` - which is the point of the flag, since turning the whole application
up to DEBUG to see six numbers buries them in everything else.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

from core.logger import get_logger

__all__ = ["VoiceTrace", "set_voice_trace_enabled"]

_LOGGER = get_logger(__name__)

#: Set from ``logging.voice_trace`` at startup - see
#: ``core.logger.configure_logging``. When on, a turn summary is worth an INFO
#: line; otherwise it stays at DEBUG with everything else.
_ENABLED = False


def set_voice_trace_enabled(enabled: bool) -> None:
    """Promote turn summaries to INFO so they survive the shipped log level."""
    global _ENABLED
    _ENABLED = enabled


@dataclass
class VoiceTrace:
    """Timings for one turn, in milliseconds since :meth:`begin`.

    Every ``mark_*`` is safe to skip - a turn that never reaches a phase
    simply has no entry for it, and the summary shows what did happen rather
    than pretending the phase took zero time.
    """

    #: Phase name -> ms since the trace began, in the order they occurred.
    phases: list[tuple[str, float]] = field(default_factory=list)
    #: Free-form values worth reporting alongside the timeline.
    facts: dict[str, object] = field(default_factory=dict)
    _origin: float = field(default_factory=time.perf_counter)

    def begin(self) -> VoiceTrace:
        """Reset the clock - call when the wake word wait starts."""
        self._origin = time.perf_counter()
        self.phases.clear()
        self.facts.clear()
        return self

    @property
    def elapsed_ms(self) -> float:
        return (time.perf_counter() - self._origin) * 1000.0

    def mark(self, phase: str) -> float:
        """Record that *phase* just happened.  Returns ms since ``begin``."""
        at = self.elapsed_ms
        self.phases.append((phase, at))
        return at

    def fact(self, key: str, value: object) -> None:
        self.facts[key] = value

    def gap_ms(self, start_phase: str, end_phase: str) -> float | None:
        """Time between two marks, or ``None`` if either never happened.

        This is what actually answers "was the microphone dead while I was
        talking?" - see ``wake_detected`` -> ``capture_started``.
        """
        marks = dict(self.phases)
        if start_phase not in marks or end_phase not in marks:
            return None
        return marks[end_phase] - marks[start_phase]

    def emit(self, outcome: str) -> None:
        """Log the whole turn as one line, newest phase last."""
        if not self.phases:
            return
        timeline = "  ".join(f"{name}={at:.0f}ms" for name, at in self.phases)
        extras = "  ".join(f"{k}={v}" for k, v in self.facts.items())

        # The number that matters: microphone dead time between hearing the
        # wake word and actually recording the command.
        dead = self.gap_ms("wake_detected", "capture_started")
        dead_note = f"  wake->capture={dead:.0f}ms" if dead is not None else ""

        _LOGGER.log(
            logging.INFO if _ENABLED else logging.DEBUG,
            "turn[%s] %s%s  %s",
            outcome,
            timeline,
            dead_note,
            extras,
        )

        # A long dead window is the difference between "it heard me" and
        # "I had to say it three times", so it is worth more than DEBUG.
        if dead is not None and dead > 250:
            _LOGGER.warning(
                "Microphone was not recording for %.0f ms after the wake word - "
                "the start of the command was likely lost",
                dead,
            )
