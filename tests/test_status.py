"""Tests for console status reporting."""

from __future__ import annotations

import io

from core.status import (
    ConsoleStatusReporter,
    SilentStatusReporter,
    StatusReporter,
    supports_emoji,
)


class NarrowStream(io.StringIO):
    """A stream that cannot encode emoji, like cmd.exe on code page 1252."""

    encoding = "cp1252"


class WideStream(io.StringIO):
    """A UTF-8 capable stream, like Windows Terminal."""

    encoding = "utf-8"


def reporter(**kwargs: object) -> tuple[ConsoleStatusReporter, io.StringIO]:
    stream = io.StringIO()
    return ConsoleStatusReporter(stream, **kwargs), stream  # type: ignore[arg-type]


def test_both_implementations_satisfy_the_protocol() -> None:
    assert isinstance(SilentStatusReporter(), StatusReporter)
    assert isinstance(ConsoleStatusReporter(io.StringIO()), StatusReporter)


def test_silent_reporter_writes_nothing(capsys) -> None:
    silent = SilentStatusReporter()
    silent.ready("Jarvis")
    silent.listening()
    silent.heard("jarvis open downloads")
    silent.finished(success=True)
    silent.stopped()
    assert capsys.readouterr().out == ""


def test_reports_the_whole_turn() -> None:
    status, stream = reporter(emoji=False)

    status.ready("Jarvis")
    status.listening()
    status.heard("Jarvis open vs code")
    status.command("open vs code")
    status.executing(1)
    status.finished(success=True)

    output = stream.getvalue()
    assert "Jarvis Online" in output
    assert "Listening..." in output
    assert "Recognized: Jarvis open vs code" in output
    assert "Command: open vs code" in output
    assert "Executing 1 step..." in output
    assert "Done." in output


def test_listening_prompt_is_not_repeated_while_nobody_speaks() -> None:
    """Silence timeouts must not scroll the screen."""
    status, stream = reporter(emoji=False)

    status.listening()
    status.listening()
    status.listening()

    assert stream.getvalue().count("Listening...") == 1


def test_listening_prompt_returns_after_a_command() -> None:
    status, stream = reporter(emoji=False)

    status.listening()
    status.heard("jarvis run tests")
    status.finished(success=True)
    status.listening()

    assert stream.getvalue().count("Listening...") == 2


def test_typed_mode_does_not_claim_to_be_listening() -> None:
    """The console listener prints its own prompt, and nothing is being heard."""
    status, stream = reporter(emoji=False, voice=False)

    status.ready("Jarvis")
    status.listening()

    output = stream.getvalue()
    assert "Type a command." in output
    assert "Say the wake word" not in output
    assert "Listening..." not in output


def test_failure_is_marked_and_explained() -> None:
    status, stream = reporter(emoji=False)
    status.finished(success=False, message="Port 8000 never came up.")

    output = stream.getvalue()
    assert "[fail]" in output
    assert "Port 8000 never came up." in output


def test_ignored_speech_is_shown_as_ignored() -> None:
    status, stream = reporter(emoji=False)
    status.ignored("what time is it")
    assert "ignored, no wake word" in stream.getvalue()


def test_warnings_are_marked() -> None:
    status, stream = reporter(emoji=False)
    status.warning("I did not catch that.")
    assert "[warn]" in stream.getvalue()
    assert "I did not catch that." in stream.getvalue()


def test_plural_agreement() -> None:
    status, stream = reporter(emoji=False)
    status.executing(7)
    assert "7 steps" in stream.getvalue()


def test_emoji_are_used_when_the_stream_supports_them() -> None:
    stream = WideStream()
    ConsoleStatusReporter(stream).listening()
    assert "\N{STUDIO MICROPHONE}" in stream.getvalue()


def test_falls_back_to_ascii_on_a_legacy_code_page() -> None:
    """Emoji on cp1252 would raise UnicodeEncodeError mid-command."""
    stream = NarrowStream()
    status = ConsoleStatusReporter(stream)

    status.listening()

    output = stream.getvalue()
    assert "[mic]" in output
    assert "\N{STUDIO MICROPHONE}" not in output


def test_supports_emoji_detection() -> None:
    assert supports_emoji(WideStream()) is True
    assert supports_emoji(NarrowStream()) is False
    assert supports_emoji(io.StringIO()) is False  # encoding is None
