"""Tests for barge-in: talking over the assistant.

The point of the design is that interruption works through the ``Speaker``
protocol alone, so these tests use a fake speaker rather than any real engine -
which is also the proof that it will work for Piper later.
"""

from __future__ import annotations

import array
import threading
import time

import pytest

from speech.barge_in import NullActivityMonitor, rms
from speech.speak import InterruptibleSpeaker, Speaker, SpeechActivityMonitor


class SlowSpeaker:
    """A speaker that takes a measurable amount of time and can be cut off."""

    def __init__(self, duration: float = 2.0) -> None:
        self.duration = duration
        self.said: list[str] = []
        self.completed: list[str] = []
        self.stops = 0
        self._interrupted = threading.Event()

    def say(self, text: str) -> None:
        self.said.append(text)
        self._interrupted.clear()
        if not self._interrupted.wait(self.duration):
            self.completed.append(text)

    def stop(self) -> None:
        self.stops += 1
        self._interrupted.set()

    def shutdown(self) -> None:
        return None


class ScriptedMonitor:
    """Reports speech after a set number of polls."""

    def __init__(self, speak_after: int | None = None) -> None:
        self.speak_after = speak_after
        self.polls = 0

    def wait_for_speech(self, timeout: float) -> bool:
        self.polls += 1
        time.sleep(0.01)
        return self.speak_after is not None and self.polls >= self.speak_after


def test_satisfies_the_speaker_protocol() -> None:
    speaker = InterruptibleSpeaker(SlowSpeaker(), NullActivityMonitor())
    assert isinstance(speaker, Speaker)


def test_null_monitor_satisfies_the_monitor_protocol() -> None:
    assert isinstance(NullActivityMonitor(), SpeechActivityMonitor)


def test_speech_completes_when_nobody_interrupts() -> None:
    inner = SlowSpeaker(duration=0.05)
    speaker = InterruptibleSpeaker(inner, ScriptedMonitor())

    speaker.say("backend workspace is ready")

    assert inner.completed == ["backend workspace is ready"]
    assert inner.stops == 0


def test_speech_stops_when_the_user_starts_talking() -> None:
    inner = SlowSpeaker(duration=5.0)
    monitor = ScriptedMonitor(speak_after=2)
    speaker = InterruptibleSpeaker(inner, monitor)

    started = time.monotonic()
    speaker.say("a very long explanation that nobody wants to hear")
    elapsed = time.monotonic() - started

    assert inner.stops == 1
    assert inner.completed == [], "playback should not have run to completion"
    assert elapsed < 2.0, "interrupting must be prompt"
    assert speaker.was_interrupted


def test_interruption_flag_resets_between_utterances() -> None:
    inner = SlowSpeaker(duration=0.05)
    monitor = ScriptedMonitor(speak_after=1)
    speaker = InterruptibleSpeaker(inner, monitor)

    speaker.say("first")
    assert speaker.was_interrupted

    monitor.speak_after = None
    speaker.say("second")
    assert not speaker.was_interrupted


def test_empty_text_is_ignored() -> None:
    inner = SlowSpeaker()
    speaker = InterruptibleSpeaker(inner, ScriptedMonitor())

    speaker.say("   ")

    assert inner.said == []


def test_a_failing_engine_does_not_hang_the_caller() -> None:
    class BrokenSpeaker:
        def say(self, text: str) -> None:
            raise RuntimeError("audio device gone")

        def stop(self) -> None: ...

        def shutdown(self) -> None: ...

    speaker = InterruptibleSpeaker(BrokenSpeaker(), ScriptedMonitor())
    speaker.say("hello")  # must return rather than raise or block


def test_stop_forwards_to_the_wrapped_speaker() -> None:
    inner = SlowSpeaker()
    InterruptibleSpeaker(inner, ScriptedMonitor()).stop()
    assert inner.stops == 1


def test_shutdown_forwards_to_the_wrapped_speaker() -> None:
    class Recorder(SlowSpeaker):
        def __init__(self) -> None:
            super().__init__()
            self.closed = False

        def shutdown(self) -> None:
            self.closed = True

    inner = Recorder()
    InterruptibleSpeaker(inner, ScriptedMonitor()).shutdown()
    assert inner.closed


# ---------------------------------------------------------------------------
# Loudness measurement
# ---------------------------------------------------------------------------


def pcm(*samples: int) -> bytes:
    return array.array("h", samples).tobytes()


def test_silence_measures_zero() -> None:
    assert rms(pcm(0, 0, 0, 0)) == 0.0


def test_loud_audio_measures_higher_than_quiet_audio() -> None:
    assert rms(pcm(8000, -8000, 8000, -8000)) > rms(pcm(100, -100, 100, -100))


def test_empty_and_truncated_input_are_safe() -> None:
    assert rms(b"") == 0.0
    assert rms(b"\x01") == 0.0  # a trailing half sample must not raise


def test_null_monitor_never_reports_speech() -> None:
    assert NullActivityMonitor().wait_for_speech(0.01) is False


@pytest.mark.parametrize("sensitivity", [1.0, 2.0, 4.0])
def test_sensitivity_scales_the_threshold(sensitivity: float) -> None:
    from dataclasses import replace

    from speech.barge_in import EnergyActivityMonitor
    from utils.config import SpeechSettings

    settings = replace(
        SpeechSettings(), energy_threshold=300, interrupt_sensitivity=sensitivity
    )
    assert EnergyActivityMonitor(settings).threshold == pytest.approx(300 * sensitivity)


def test_monitor_without_a_stream_reports_no_speech() -> None:
    from speech.barge_in import EnergyActivityMonitor
    from utils.config import SpeechSettings

    monitor = EnergyActivityMonitor(SpeechSettings())
    assert monitor.wait_for_speech(0.01) is False  # start() was never called
    monitor.stop()  # idempotent teardown must not raise
