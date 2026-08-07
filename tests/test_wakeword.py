"""Tests for wake word detection."""

from __future__ import annotations

import pytest

from speech.wakeword import (
    AlwaysActiveDetector,
    TextWakeWordDetector,
    WakeWordDetector,
    create_wake_word_detector,
)
from utils.config import WakeWordSettings


@pytest.fixture
def detector() -> TextWakeWordDetector:
    return TextWakeWordDetector(WakeWordSettings(words=("jarvis",)))


def test_detects_the_wake_word_and_strips_it(detector: TextWakeWordDetector) -> None:
    match = detector.detect("Jarvis open VS Code")
    assert match.detected
    assert match.command == "open vs code"
    assert match.wake_word == "jarvis"


def test_ignores_utterances_without_the_wake_word(detector: TextWakeWordDetector) -> None:
    assert not detector.detect("open vs code")


def test_accepts_a_politeness_prefix(detector: TextWakeWordDetector) -> None:
    assert detector.detect("hey Jarvis, open downloads").command == "open downloads"
    assert detector.detect("ok jarvis run tests").command == "run tests"


def test_tolerates_misrecognition(detector: TextWakeWordDetector) -> None:
    """ASR routinely mangles short proper nouns."""
    for heard in (
        "jervis open downloads",
        "jarvus open downloads",
        "jarvis, open downloads",
    ):
        assert detector.detect(heard).detected, heard


def test_rejects_a_word_that_is_merely_similar(detector: TextWakeWordDetector) -> None:
    assert not detector.detect("service open downloads")


def test_bare_wake_word_returns_an_empty_command(detector: TextWakeWordDetector) -> None:
    match = detector.detect("Jarvis")
    assert match.detected and match.command == ""


def test_empty_input(detector: TextWakeWordDetector) -> None:
    assert not detector.detect("")
    assert not detector.detect("   ")


def test_wake_word_can_be_kept() -> None:
    detector = TextWakeWordDetector(
        WakeWordSettings(words=("jarvis",), strip_wake_word=False)
    )
    assert detector.detect("jarvis open downloads").command == "jarvis open downloads"


def test_requirement_can_be_relaxed() -> None:
    """Typed mode: a bare command works, and a habitual prefix is still stripped."""
    detector = TextWakeWordDetector(
        WakeWordSettings(words=("jarvis",), require_wake_word=False)
    )

    assert detector.detect("open downloads").command == "open downloads"
    assert detector.detect("jarvis open downloads").command == "open downloads"


def test_custom_wake_words() -> None:
    detector = TextWakeWordDetector(WakeWordSettings(words=("computer",)))
    assert detector.detect("computer system status").command == "system status"
    assert not detector.detect("jarvis system status")


def test_always_active_detector_passes_everything_through() -> None:
    """The mode used with openWakeWord, where gating happened upstream."""
    match = AlwaysActiveDetector().detect("Open Downloads")
    assert match.detected and match.command == "open downloads"


def test_always_active_detector_rejects_silence() -> None:
    assert not AlwaysActiveDetector().detect("   ")


@pytest.mark.parametrize(
    ("engine", "expected"),
    [
        ("text", TextWakeWordDetector),
        # The audio-gated engines get a detector that cannot reject anything
        # but still strips a spoken wake word - see create_wake_word_detector.
        ("always_on", TextWakeWordDetector),
        ("openwakeword", TextWakeWordDetector),
    ],
)
def test_factory(engine: str, expected: type) -> None:
    detector = create_wake_word_detector(WakeWordSettings(words=("jarvis",), engine=engine))
    assert isinstance(detector, expected)
    assert isinstance(detector, WakeWordDetector)


@pytest.mark.parametrize("engine", ["always_on", "openwakeword"])
def test_audio_gated_engines_accept_everything(engine: str) -> None:
    """The gate already decided; the words themselves must never be rejected."""
    detector = create_wake_word_detector(WakeWordSettings(words=("jarvis",), engine=engine))

    match = detector.detect("open downloads")

    assert match.detected
    assert match.command == "open downloads"


@pytest.mark.parametrize("engine", ["always_on", "openwakeword"])
def test_audio_gated_engines_still_strip_a_spoken_wake_word(engine: str) -> None:
    """People say "Jarvis open downloads" in one breath and the gate hands the
    whole phrase over; the parser must not have to cope with the name."""
    detector = create_wake_word_detector(WakeWordSettings(words=("jarvis",), engine=engine))

    assert detector.detect("jarvis open downloads").command == "open downloads"
    assert detector.detect("hey jarvis open downloads").command == "open downloads"
