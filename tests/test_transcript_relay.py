"""The interim-transcript path: listener -> relay -> assistant -> API.

No recogniser shipped today emits partials (see core/transcript.py), so
these drive the relay directly - which is exactly what a streaming backend
would do - and assert the value reaches the far end and is superseded
correctly.
"""

from __future__ import annotations

import threading

from core.transcript import NullTranscriptRelay, TranscriptRelay


def test_relay_starts_empty() -> None:
    assert TranscriptRelay().partial == ""


def test_relay_publishes_and_reads_back() -> None:
    relay = TranscriptRelay()
    relay.publish("what is lara")
    assert relay.partial == "what is lara"


def test_relay_keeps_only_the_latest_interim() -> None:
    relay = TranscriptRelay()
    for text in ("what", "what is", "what is laravel"):
        relay.publish(text)
    assert relay.partial == "what is laravel"


def test_relay_strips_surrounding_whitespace() -> None:
    relay = TranscriptRelay()
    relay.publish("  what is laravel \n")
    assert relay.partial == "what is laravel"


def test_relay_clears() -> None:
    relay = TranscriptRelay()
    relay.publish("half a sentence")
    relay.clear()
    assert relay.partial == ""


def test_relay_is_safe_across_threads() -> None:
    """The listener publishes from its capture thread; the API reads from
    the server thread."""
    relay = TranscriptRelay()
    errors: list[BaseException] = []

    def publisher() -> None:
        try:
            for i in range(500):
                relay.publish(f"word {i}")
        except BaseException as exc:  # pragma: no cover - failure path
            errors.append(exc)

    def reader() -> None:
        try:
            for _ in range(500):
                assert isinstance(relay.partial, str)
        except BaseException as exc:  # pragma: no cover - failure path
            errors.append(exc)

    threads = [threading.Thread(target=publisher), threading.Thread(target=reader)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert not errors
    assert relay.partial == "word 499"


def test_null_relay_accepts_and_discards() -> None:
    relay = NullTranscriptRelay()
    relay.publish("ignored")
    assert relay.partial == ""
