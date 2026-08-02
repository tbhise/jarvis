"""Self diagnostics - "Jarvis, diagnostics".

Reports what the assistant can currently see: audio devices, engines,
configuration health and how much is configured.  The spoken summary is kept
short (nobody wants a paragraph read aloud); the full detail goes to the log
and into the action result for the console.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.dispatcher import ExecutionContext
from core.models import Action, ActionResult
from core.validation import validate_config

__all__ = ["DiagnosticsReport", "collect_diagnostics", "diagnostics"]


@dataclass(frozen=True, slots=True)
class Check:
    """One line of the diagnostics report."""

    name: str
    ok: bool
    detail: str

    def render(self) -> str:
        return f"{'ok  ' if self.ok else 'FAIL'}  {self.name}: {self.detail}"


@dataclass(frozen=True, slots=True)
class DiagnosticsReport:
    """Everything the diagnostics command found."""

    checks: tuple[Check, ...]

    @property
    def healthy(self) -> bool:
        return all(check.ok for check in self.checks)

    @property
    def failures(self) -> tuple[Check, ...]:
        return tuple(check for check in self.checks if not check.ok)

    def render(self) -> str:
        return "\n".join(check.render() for check in self.checks)

    def spoken_summary(self) -> str:
        """A sentence or two, not the whole table."""
        headline = (
            "All systems check out."
            if self.healthy
            else f"Problems with: {', '.join(check.name for check in self.failures)}."
        )
        return f"{headline} {self._counts()}".strip()

    def _counts(self) -> str:
        """Phrase the tallies for speech, not as a table row."""
        counts = {
            check.name.lower(): check.detail.split()[0]
            for check in self.checks
            if check.name in {"Projects", "Workspaces", "Applications"}
        }
        parts = [f"{value} {label}" for label, value in counts.items()]
        return f"I have {', '.join(parts)}." if parts else ""


def _check_microphone(context: ExecutionContext) -> Check:
    """Confirm an input device exists without stealing it from the listener."""
    settings = context.config.speech
    if settings.engine == "console":
        return Check("Microphone", True, "not used in console mode")

    try:
        import speech_recognition as sr

        names = sr.Microphone.list_microphone_names()
    except ImportError:
        return Check("Microphone", False, "SpeechRecognition is not installed")
    except Exception as exc:
        return Check("Microphone", False, f"could not enumerate devices ({exc})")

    if not names:
        return Check("Microphone", False, "no input devices found")

    index = settings.device_index
    if index is None:
        return Check("Microphone", True, f"{len(names)} device(s), using the default")
    if not 0 <= index < len(names):
        return Check(
            "Microphone",
            False,
            f"device_index {index} is out of range (0-{len(names) - 1})",
        )
    return Check("Microphone", True, f"device {index}: {names[index]}")


def _check_speaker(context: ExecutionContext) -> Check:
    engine = context.config.tts.engine
    if not context.config.tts.enabled:
        return Check("Speaker", True, "disabled in settings")

    if engine == "pyttsx3":
        try:
            import pyttsx3  # noqa: F401
        except ImportError:
            return Check("Speaker", False, "pyttsx3 is not installed")
        return Check("Speaker", True, "pyttsx3 (Windows SAPI5)")

    if engine == "piper":
        piper = context.config.tts.piper
        if not piper.model:
            return Check("Speaker", False, "piper is selected but no model is configured")
        if not Path(piper.model).is_file():
            return Check("Speaker", False, f"voice model not found: {piper.model}")
        if not (shutil.which(piper.executable) or Path(piper.executable).is_file()):
            return Check(
                "Speaker", False, f"piper executable not found: {piper.executable}"
            )
        return Check("Speaker", True, f"piper, model {piper.model}")

    return Check("Speaker", True, engine)


def _check_speech_engine(context: ExecutionContext) -> Check:
    speech = context.config.speech
    if speech.engine == "whisper":
        try:
            import faster_whisper  # noqa: F401
        except ImportError:
            return Check("Speech engine", False, "faster-whisper is not installed")
        whisper = speech.whisper
        return Check(
            "Speech engine",
            True,
            f"faster-whisper, model={whisper.model_size}, device={whisper.device}, "
            f"compute_type={whisper.compute_type}",
        )
    if speech.engine == "speech_recognition":
        return Check("Speech engine", True, f"{speech.engine}/{speech.recognizer}")
    return Check("Speech engine", True, speech.engine)


def _check_wake_word(context: ExecutionContext) -> Check:
    wake = context.config.wake_word
    words_detail = ", ".join(wake.words) or "(none)"
    if wake.engine == "openwakeword":
        try:
            import openwakeword  # noqa: F401
        except ImportError:
            return Check("Wake word", False, "openwakeword is not installed")
        return Check("Wake word", True, f"openWakeWord, model(s): {words_detail}")
    return Check("Wake word", True, words_detail)


def _check_ollama(context: ExecutionContext) -> Check:
    """Reachable, has the configured model, and actually answers - all three
    collapse into one HTTP round trip via ``describe_availability``."""
    from llm.ollama import OllamaClient

    ok, detail = OllamaClient(context.config.ollama).describe_availability()
    return Check("Ollama", ok, detail)


def _check_memory(context: ExecutionContext) -> Check:
    if context.memory is None:
        return Check("Memory", True, "no memory layer configured")
    try:
        summary = context.memory.diagnostics_summary()
    except Exception as exc:
        return Check("Memory", False, f"database error: {exc}")
    detail = (
        f"{summary['conversation_count']} conversation(s), "
        f"{summary['note_count']} note(s), {summary['memory_count']} fact(s), "
        f"{summary['storage_bytes'] // 1024} KB"
    )
    if not summary["indexes_ok"]:
        return Check("Memory", False, f"{detail} - missing an index")
    return Check("Memory", True, detail)


def _check_learning(context: ExecutionContext) -> Check:
    if context.learning is None:
        return Check("Learning", True, "no learning layer configured")
    try:
        summary = context.learning.diagnostics_summary()
    except Exception as exc:
        return Check("Learning", False, f"database error: {exc}")
    counts = summary["counts"]
    detail = (
        f"{summary['total']} learned "
        f"({counts['application']} application(s), {counts['project']} project(s), "
        f"{counts['folder']} folder(s), {counts['website']} website(s), "
        f"{counts['command']} command(s))"
    )
    if not summary["enabled"]:
        detail = f"disabled - {detail}"
    return Check("Learning", True, detail)


def _check_configuration(context: ExecutionContext) -> Check:
    report = validate_config(context.config)
    if report.errors:
        return Check("Configuration", False, f"{len(report.errors)} error(s)")
    if report.warnings:
        return Check("Configuration", True, f"valid, {len(report.warnings)} warning(s)")
    return Check("Configuration", True, "valid")


def collect_diagnostics(context: ExecutionContext) -> DiagnosticsReport:
    """Run every check.  Pure inspection - nothing is started or stopped."""
    config = context.config
    running = len(context.processes)

    checks: tuple[Check, ...] = (
        _check_microphone(context),
        _check_speaker(context),
        _check_speech_engine(context),
        Check("Voice engine", True, config.tts.engine),
        _check_wake_word(context),
        _check_ollama(context),
        _check_memory(context),
        _check_learning(context),
        _check_configuration(context),
        Check("Projects", True, f"{len(config.projects)} configured"),
        Check("Workspaces", True, f"{len(config.routines)} configured"),
        Check("Applications", True, f"{len(config.applications)} configured"),
        Check("Background processes", True, f"{running} running"),
    )
    return DiagnosticsReport(checks=checks)


def diagnostics(action: Action, context: ExecutionContext) -> ActionResult:
    """Generate diagnostic reports."""
    report = collect_diagnostics(context)
    context.logger.info("Diagnostics:\n%s", report.render())

    summary = report.spoken_summary()
    data: dict[str, Any] = {
        "healthy": report.healthy,
        "checks": [
            {"name": check.name, "ok": check.ok, "detail": check.detail}
            for check in report.checks
        ],
    }
    # A failed check is a finding, not a failed action: the command itself
    # worked, and the report is what the user asked to hear.
    return ActionResult.ok(action, summary, data=data, spoken=summary)
