"""Jarvis entry point and composition root.

This is the *only* module that constructs concrete implementations.  Every
other module depends on protocols, which is what keeps the phase-2 swaps
(faster-whisper, Piper, openWakeWord, Ollama) confined to configuration plus a
line or two here.

Usage::

    python main.py                          # voice mode
    python main.py --console                # type commands instead of speaking
    python main.py --command "open backend" # run one command and exit
    python main.py --command "start backend workspace" --dry-run
    python main.py --list-commands
    python main.py --check                  # validate configuration and exit
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

# Allow `python main.py` from any working directory without installing the
# package: the project root is prepended to sys.path exactly once.
_PROJECT_ROOT = Path(__file__).resolve().parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from core.assistant import Assistant
from core.config_service import ConfigService
from core.dispatcher import ExecutionContext, build_default_dispatcher
from core.executor import (
    AutoApproveConfirmation,
    ConfirmationProvider,
    ConsoleConfirmation,
    ExecutionEngine,
)
from core.feedback import TemplateFeedbackComposer
from core.history import CommandHistory, NullCommandHistory, SqliteCommandHistory
from core.learning import LearningService, SpeakerAsker
from core.logger import configure_logging, get_logger
from core.memory import ContextService, MemoryService
from core.models import ConfigurationError, JarvisError, SpeechError
from core.parser import create_parser
from core.planner import FallbackPlanner, Planner, RuleBasedPlanner
from core.reminders import NullReminderStore, ReminderStore, SqliteReminderStore
from core.status import (
    ConsoleStatusReporter,
    SessionInfo,
    SilentStatusReporter,
    StatusReporter,
)
from core.transcript import TranscriptRelay
from core.validation import ValidationReport, validate_config
from llm.ollama import OllamaClient
from llm.planner import LLMPlanner
from speech.barge_in import EnergyActivityMonitor
from speech.listen import (
    ConsoleListener,
    Listener,
    NullListener,
    OpenWakeWordListener,
    create_listener,
)
from speech.sounds import NullSoundPlayer, SoundEvent, SoundPlayer, create_sound_player
from speech.speak import ConsoleSpeaker, InterruptibleSpeaker, Speaker, create_speaker
from speech.wakeword import create_wake_word_detector
from utils.config import AppConfig, project_root
from utils.startup import StartupError, StartupIntegration, startup_folder

_LOGGER = get_logger(__name__)

EXIT_OK = 0
EXIT_CONFIG_ERROR = 2
EXIT_RUNTIME_ERROR = 3


def build_argument_parser() -> argparse.ArgumentParser:
    # No `prog=`: argparse uses the executable's own name, so a packaged
    # Friday.exe reports itself as Friday without being told.
    parser = argparse.ArgumentParser(
        description="Local voice controlled assistant for Windows development workflows.",
    )
    parser.add_argument(
        "--config-dir",
        type=Path,
        default=None,
        help="Directory containing settings.yaml and commands.yaml, used to "
        "populate the database the first time it is created (default: ./config)",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=None,
        help="SQLite database path (default: ./data/friday.db)",
    )
    parser.add_argument(
        "--command",
        "-c",
        metavar="TEXT",
        default=None,
        help="Run a single command non-interactively and exit.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--voice",
        action="store_true",
        help="Continuous voice mode: listen for the wake word (this is the default).",
    )
    mode.add_argument(
        "--console",
        action="store_true",
        help="Type commands instead of speaking them (no microphone needed).",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Print responses instead of speaking them.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Plan and log actions without touching the system.",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Auto-approve confirmations (use with care).",
    )
    parser.add_argument(
        "--log-level",
        default=None,
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Override logging.level from settings.yaml.",
    )
    parser.add_argument(
        "--list-commands",
        action="store_true",
        help="Print the configured commands and targets, then exit.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate configuration and exit.",
    )
    startup = parser.add_mutually_exclusive_group()
    startup.add_argument(
        "--install-startup",
        dest="startup",
        action="store_const",
        const=True,
        default=None,
        help="Add the assistant to the Windows Startup folder, then exit.",
    )
    startup.add_argument(
        "--uninstall-startup",
        dest="startup",
        action="store_const",
        const=False,
        help="Remove the assistant from the Windows Startup folder, then exit.",
    )
    return parser


def build_speaker(
    config: AppConfig, *, quiet: bool, interruptible: bool = False
) -> Speaker:
    """Choose the voice output implementation.

    When barge-in is enabled the concrete speaker is wrapped rather than
    replaced, so the decorator works with pyttsx3 today and Piper later.
    """
    prefix = f"{config.assistant.display_name.lower()}>"
    if quiet:
        return ConsoleSpeaker(prefix)

    speaker = create_speaker(config.tts, prefix=prefix)
    if not (interruptible and config.speech.interrupt_on_speech):
        return speaker

    monitor = EnergyActivityMonitor(config.speech)
    if not monitor.start():
        _LOGGER.info("Barge-in requested but unavailable; speech will not be interruptible")
        return speaker
    return InterruptibleSpeaker(speaker, monitor)


def build_listener(
    config: AppConfig,
    *,
    console: bool,
    text_only: bool = False,
    on_wake: Callable[[], None] | None = None,
    on_partial: Callable[[str], None] | None = None,
) -> Listener:
    """Choose the speech input implementation.

    ``wake_word.engine: openwakeword`` wraps the transcription listener with
    :class:`OpenWakeWordListener`, which gates the microphone on audio before
    any transcription runs - the transcription listener itself is unchanged.

    ``on_wake`` fires the instant the wake word is detected, from inside that
    gate. The assistant loop cannot play the cue itself here: with
    openWakeWord, ``listen()`` only returns *after* the command has been
    captured and transcribed, so a beep played on return would arrive once
    the recording window had already closed.

    ``text_only`` is the no-audio-at-all case: no microphone to open and no
    stdin to read either, so commands can only arrive through the API. Checked
    after ``console`` because an explicit ``--console`` still means stdin.
    """
    if console:
        return ConsoleListener()
    if text_only:
        return NullListener()
    listener = create_listener(config.speech, on_partial=on_partial)
    if config.wake_word.engine == "openwakeword":
        return OpenWakeWordListener(
            config.wake_word, inner=listener, speech=config.speech, on_wake=on_wake
        )
    return listener


def build_assistant(
    config: AppConfig,
    *,
    console: bool = False,
    text_only: bool = False,
    quiet: bool = False,
    dry_run: bool = False,
    auto_approve: bool = False,
    status: StatusReporter | None = None,
    sounds: SoundPlayer | None = None,
    history: CommandHistory | None = None,
    reminders: ReminderStore | None = None,
    memory: MemoryService | None = None,
    config_service: ConfigService | None = None,
    confirmations: ConfirmationProvider | None = None,
) -> Assistant:
    """Wire the whole object graph together.

    Swapping an implementation - a different planner, a fake speaker in tests -
    means changing exactly one line in this function.

    Args:
        console: Commands are typed on stdin rather than spoken.
        text_only: There is no audio input at all. Like ``console`` in every
            respect except where the commands come from - the API rather than
            stdin - so the two share every decision below.
        confirmations: How destructive actions get approved. Defaults to
            prompting on stdin, which only a terminal can answer; a GUI or
            headless caller must pass its own (see ``desktop.app``).
    """
    typed = console or text_only
    speaker = build_speaker(config, quiet=quiet, interruptible=not typed)
    sounds = sounds or NullSoundPlayer()
    # Built before the listener and shared with the assistant: a streaming
    # recogniser publishes interim text here, the dashboard reads it.
    transcripts = TranscriptRelay()
    # The wake cue is played from inside the listener, at detection time -
    # see build_listener's docstring for why the loop cannot do it on return.
    listener = build_listener(
        config,
        console=console,
        text_only=text_only,
        on_wake=lambda: sounds.play(SoundEvent.WAKE),
        on_partial=transcripts.publish,
    )
    history = history if history is not None else NullCommandHistory()
    reminders = reminders if reminders is not None else NullReminderStore()

    # Learning (Phase 6) needs a live ConfigService (to write the catalogue
    # and reload AppConfig) plus MemoryService (the audit trail) - with
    # neither wired in, the assistant works exactly as it did before Phase 6.
    learning = (
        LearningService(
            config_service,
            memory,
            asker=SpeakerAsker(speaker, listener),
            enabled=not dry_run and config.learning.enabled,
        )
        if config_service is not None and memory is not None
        else None
    )

    # When typing, every line is meant for the assistant - but a habitual
    # "jarvis ..." prefix should still be stripped rather than parsed.
    wake_word_settings = (
        replace(config.wake_word, require_wake_word=False) if typed else config.wake_word
    )
    wake_word = create_wake_word_detector(wake_word_settings)

    context = ExecutionContext(
        config=config,
        speaker=speaker,
        reminders=reminders,
        memory=memory,
        learning=learning,
        dry_run=dry_run,
        logger=get_logger("actions"),
    )
    # ConsoleConfirmation reads stdin, so it is only the right default for a
    # terminal. A caller without one - the tray app - must inject its own or
    # the first destructive action blocks forever on a prompt nobody can see.
    confirmations = confirmations or (
        AutoApproveConfirmation() if auto_approve else ConsoleConfirmation()
    )

    # Known commands always take the rule based path; Ollama only ever sees
    # what the rules could not handle (core/planner.py::FallbackPlanner).
    rule_planner = RuleBasedPlanner(config, history=history, memory=memory)
    planner: Planner = rule_planner
    if config.ollama.enabled:
        llm_client = OllamaClient(config.ollama)
        context_service = (
            ContextService(memory, history=history, reminders=reminders) if memory else None
        )
        planner = FallbackPlanner(
            rule_planner, LLMPlanner(llm_client, config, context=context_service)
        )

    return Assistant(
        config,
        listener=listener,
        wake_word=wake_word,
        parser=create_parser(config),
        planner=planner,
        engine=ExecutionEngine(
            build_default_dispatcher(), context, confirmations=confirmations
        ),
        speaker=speaker,
        status=status or SilentStatusReporter(),
        sounds=sounds or NullSoundPlayer(),
        history=history,
        feedback=TemplateFeedbackComposer(config),
        reminders=reminders,
        memory=memory,
        learning=learning,
        # The openWakeWord gate plays the cue itself, at detection time.
        wake_cue_is_external=not typed and config.wake_word.engine == "openwakeword",
        voice_input=not text_only,
    )


def print_commands(config: AppConfig) -> None:
    """Human readable summary of everything the assistant currently knows."""
    print(f"\n{config.assistant.name} - configured commands\n")
    print("Say the wake word, then one of these phrasings:\n")
    for definition in config.intents:
        description = f"  ({definition.description})" if definition.description else ""
        print(f"  {definition.name}{description}")
        for pattern in definition.patterns:
            print(f"      {config.wake_word.words[0]} {pattern}")
        print()

    for title, names in (
        ("Applications", sorted(config.applications)),
        ("Folders", sorted(config.folders)),
        ("Drives", sorted(config.drives)),
        ("Projects", sorted(config.projects)),
        ("Websites", sorted(config.websites)),
        ("Workspaces", sorted(config.routines)),
    ):
        print(f"{title}: {', '.join(names) if names else '(none configured)'}")
    print()


def run(argv: list[str] | None = None) -> int:
    """CLI entry point.  Returns a process exit code."""
    args = build_argument_parser().parse_args(argv)

    try:
        config_service = ConfigService(db_path=args.db_path, config_dir=args.config_dir)
        config = config_service.config
    except ConfigurationError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR

    if args.log_level:
        config = replace(config, logging=replace(config.logging, level=args.log_level))
    configure_logging(config.logging)

    if args.list_commands:
        print_commands(config)
        return EXIT_OK

    if args.startup is not None:
        return _apply_startup_integration(config, enable=args.startup)

    report = validate_config(config)
    report.log()

    if args.check:
        return _print_check_summary(config, report)

    if not report.ok:
        print(f"\n{report.render()}\n", file=sys.stderr)
        print("Fix the errors above, or run --check for the full report.", file=sys.stderr)
        return EXIT_CONFIG_ERROR

    if report.warnings:
        # A one line nudge rather than the whole list: warnings are things that
        # may never matter, and reprinting them at every launch is noise.
        count = len(report.warnings)
        plural = "" if count == 1 else "s"
        print(
            f"{count} configuration warning{plural}. "
            f"Run 'python main.py --check' for details.",
            file=sys.stderr,
        )

    one_shot = bool(args.command)
    # Voice is the default; --console (or a one-off --command) opts out of it.
    typed = args.console or one_shot

    try:
        _sync_startup_integration(config)
        assistant = build_assistant(
            config,
            console=typed,
            quiet=args.quiet,
            dry_run=args.dry_run,
            auto_approve=args.yes,
            status=_build_status(config, one_shot=one_shot, typed=typed),
            sounds=NullSoundPlayer() if args.quiet else create_sound_player(config.sounds),
            history=(
                NullCommandHistory()
                if args.dry_run
                else SqliteCommandHistory(config_service.connection)
            ),
            reminders=(
                NullReminderStore()
                if args.dry_run or not config.reminders.enabled
                else SqliteReminderStore(config_service.connection)
            ),
            memory=MemoryService(config_service.connection, enabled=not args.dry_run),
            config_service=config_service,
        )
    except JarvisError as exc:
        _LOGGER.error("Startup failed: %s", exc)
        print(f"Startup failed: {exc}", file=sys.stderr)
        return EXIT_RUNTIME_ERROR

    if one_shot:
        return _run_single_command(assistant, args.command, dry_run=args.dry_run)

    return _run_interactive(assistant)


def _build_status(config: AppConfig, *, one_shot: bool, typed: bool) -> StatusReporter:
    """Presentation is decided here, where the concrete engines are known."""
    if one_shot:
        return SilentStatusReporter()

    speech = config.speech
    session = SessionInfo(
        name=config.assistant.display_name,
        wake_word=(
            config.wake_word.words[0].title() if config.wake_word.words else "(none)"
        ),
        speech_engine=(
            config.speech.recognizer.title()
            if speech.engine == "speech_recognition"
            else speech.engine
        ),
        voice_engine=config.tts.engine,
        planner="Rule Planner",
        mode="typed" if typed else "voice",
    )
    return ConsoleStatusReporter(voice=not typed, session=session)


def _print_check_summary(config: AppConfig, report: ValidationReport) -> int:
    """``--check``: report everything, then exit non-zero only on errors."""
    print(
        f"Loaded {len(config.applications)} application(s), "
        f"{len(config.folders)} folder(s), {len(config.drives)} drive(s), "
        f"{len(config.projects)} project(s), {len(config.websites)} website(s), "
        f"{len(config.routines)} workspace(s), {len(config.intents)} intent(s)."
    )
    if report.errors or report.warnings:
        print()
        print(report.render())
    if report.ok and not report.warnings:
        print("Configuration is valid.")
    return EXIT_OK if report.ok else EXIT_CONFIG_ERROR


def _sync_startup_integration(config: AppConfig) -> None:
    """Make the Startup folder match ``windows.start_with_windows``."""
    if sys.platform != "win32":  # pragma: no cover - project targets Windows
        return
    try:
        integration = StartupIntegration(
            project_root=project_root(),
            folder=startup_folder(),
            minimized=config.windows.start_minimized,
            name=config.assistant.display_name,
        )
        result = integration.sync(wanted=config.windows.start_with_windows)
    except StartupError as exc:
        # Never fatal: not launching at sign-in is a nuisance, not a failure.
        _LOGGER.warning("Could not update the Windows startup entry: %s", exc)
        return
    if result.changed:
        _LOGGER.info("%s", result.message)
        print(result.message)


def _apply_startup_integration(config: AppConfig, *, enable: bool) -> int:
    """``--install-startup`` / ``--uninstall-startup``."""
    try:
        integration = StartupIntegration(
            project_root=project_root(),
            folder=startup_folder(),
            minimized=config.windows.start_minimized,
            name=config.assistant.display_name,
        )
        result = integration.enable() if enable else integration.disable()
    except StartupError as exc:
        print(f"Could not update the Startup folder: {exc}", file=sys.stderr)
        return EXIT_RUNTIME_ERROR

    print(result.message)
    if enable:
        print("Set windows.start_with_windows: true in settings.yaml to keep it.")
    return EXIT_OK


def _run_interactive(assistant: Assistant) -> int:
    """Continuous mode.  Turns a dead microphone into advice, not a traceback."""
    try:
        assistant.run_forever()
    except SpeechError as exc:
        # Raised by Assistant.start() before the loop begins - the device could
        # not be opened at all.
        _LOGGER.error("Audio input unavailable: %s", exc)
        print(f"\nAudio input unavailable: {exc}", file=sys.stderr)
        print(
            "Try 'python main.py --console' to type commands instead, or list your "
            "microphones with:\n"
            '  python -c "import speech_recognition as sr; '
            'print(sr.Microphone.list_microphone_names())"',
            file=sys.stderr,
        )
        return EXIT_RUNTIME_ERROR
    return EXIT_OK


def _run_single_command(assistant: Assistant, command: str, *, dry_run: bool) -> int:
    """Non-interactive mode: one command, one exit code."""
    try:
        turn = assistant.handle_command(command)
    except JarvisError as exc:  # pragma: no cover - defensive
        _LOGGER.exception("Command failed")
        print(f"Failed: {exc}", file=sys.stderr)
        return EXIT_RUNTIME_ERROR
    finally:
        # close(), not shutdown(): a dev server started by this command should
        # keep running after the assistant exits.
        assistant.close()

    if dry_run and turn.plan:
        print(f"\nPlan for {turn.intent.name!r}:\n{turn.plan.describe()}\n")

    if not turn.plan:
        return EXIT_RUNTIME_ERROR
    return EXIT_OK if turn.report.succeeded else EXIT_RUNTIME_ERROR


def main() -> None:  # pragma: no cover - thin wrapper
    sys.exit(run())


if __name__ == "__main__":  # pragma: no cover
    main()
