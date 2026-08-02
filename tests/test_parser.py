"""Tests for the intent parser."""

from __future__ import annotations

import pytest

from core.models import UNKNOWN_INTENT
from core.parser import RuleBasedParser
from utils.config import IntentDefinition


@pytest.mark.parametrize(
    ("utterance", "intent"),
    [
        ("open terminal", "open_terminal"),
        ("git status", "git_status"),
        ("run tests", "run_tests"),
        ("system status", "system_status"),
        ("start work", "routine"),
        ("hello", "greeting"),
    ],
)
def test_literal_patterns(parser: RuleBasedParser, utterance: str, intent: str) -> None:
    assert parser.parse(utterance).name == intent


def test_slot_capture(parser: RuleBasedParser) -> None:
    """The generic "open X" is classified by what X turns out to be."""
    intent = parser.parse("open downloads")
    assert intent.name == "open_folder"
    assert intent.slot("target") == "downloads"


def test_multi_word_slot(parser: RuleBasedParser) -> None:
    intent = parser.parse("open vs code")
    assert intent.name == "open_application"
    assert intent.slot("target") == "vscode"
    assert intent.slot("spoken") == "vs code"


def test_most_specific_pattern_wins(parser: RuleBasedParser) -> None:
    """'open terminal' must beat the generic 'open {target}'."""
    assert parser.parse("open terminal").name == "open_terminal"
    assert parser.parse("open chrome").name == "open_application"


def test_trailing_literal_binds_before_the_slot(parser: RuleBasedParser) -> None:
    intent = parser.parse("start backend workspace")
    assert intent.name == "start_workspace"
    assert intent.slot("target") == "backend"


def test_punctuation_and_case_are_ignored(parser: RuleBasedParser) -> None:
    assert parser.parse("  Open Terminal!  ").name == "open_terminal"


def test_intent_defaults_are_applied(parser: RuleBasedParser) -> None:
    intent = parser.parse("start work")
    assert intent.slot("routine") == "work"


def test_fuzzy_recovery_on_fixed_phrases(parser: RuleBasedParser) -> None:
    """Speech recognisers mishear short commands; near misses still match."""
    intent = parser.parse("get status")
    assert intent.name == "git_status"
    assert intent.confidence < 1.0


def test_unknown_utterance(parser: RuleBasedParser) -> None:
    intent = parser.parse("please order me a pizza")
    assert intent.name == UNKNOWN_INTENT
    assert not intent.is_known
    assert intent.confidence == 0.0


def test_empty_utterance(parser: RuleBasedParser) -> None:
    assert parser.parse("   ").name == UNKNOWN_INTENT


def test_incomplete_slot_does_not_match() -> None:
    """'open' alone must not satisfy 'open {target}'."""
    parser = RuleBasedParser([IntentDefinition(name="open", patterns=("open {target}",))])
    assert parser.parse("open").name == UNKNOWN_INTENT


def test_patterns_come_only_from_configuration() -> None:
    parser = RuleBasedParser(
        [IntentDefinition(name="custom", patterns=("engage {mode} protocol",))]
    )
    intent = parser.parse("Engage silent protocol")
    assert intent.name == "custom"
    assert intent.slot("mode") == "silent"


def test_parser_with_no_intents_returns_unknown() -> None:
    assert RuleBasedParser([]).parse("anything").name == UNKNOWN_INTENT


def test_confidence_is_reported(parser: RuleBasedParser) -> None:
    assert parser.parse("git status").confidence == 1.0
    assert parser.parse("open downloads").confidence == pytest.approx(0.95)
