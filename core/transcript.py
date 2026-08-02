"""Interim transcripts, from a streaming recogniser to the dashboard.

The assistant loop is built *after* the listener (``main.build_assistant``),
so a listener cannot call the assistant directly. This relay is created
first, handed to both, and carries partial results one way: listener writes,
dashboard reads.

Nothing shipped today emits partials - every backend in
:mod:`speech.listen` is one-shot (``SpeechRecognition`` has no streaming API,
and faster-whisper decodes a complete phrase). This exists so that plugging
in a streaming recogniser is a change to *one* listener rather than a change
that has to thread a new value through the loop, the API and the UI.
"""

from __future__ import annotations

import threading

__all__ = ["NullTranscriptRelay", "TranscriptRelay"]


class TranscriptRelay:
    """The latest interim transcript for the turn in progress.

    Written from the listener's capture thread and read by the API thread,
    so the (single, short) string is guarded by a lock rather than relying on
    attribute assignment being atomic.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._partial = ""

    def publish(self, text: str) -> None:
        """Record what the recogniser currently thinks it is hearing."""
        with self._lock:
            self._partial = text.strip()

    @property
    def partial(self) -> str:
        with self._lock:
            return self._partial

    def clear(self) -> None:
        """Drop the interim text - the final transcript supersedes it."""
        with self._lock:
            self._partial = ""


class NullTranscriptRelay(TranscriptRelay):
    """Accepts partials and forgets them, for callers with no UI to update."""

    def publish(self, text: str) -> None:
        return None
