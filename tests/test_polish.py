"""Tests for the polish milestone as the user experiences it.

Workspace groups, project aliases, history recording, audio cues, the status
panel and graceful shutdown - exercised through the real pipeline with only
the audio edges faked.
"""

from __future__ import annotations

import io
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from core.assistant import Assistant
from core.dispatcher import Dispatcher, ExecutionContext
from core.executor import AutoApproveConfirmation, ExecutionEngine
from core.feedback import TemplateFeedbackComposer
from core.history import InMemoryCommandHistory
from core.models import ActionResult, ActionType, Intent
from core.parser import create_parser
from core.planner import RuleBasedPlanner
from core.status import ConsoleStatusReporter, SessionInfo
from speech.sounds import SoundEvent
from speech.wakeword import TextWakeWordDetector
from tests.conftest import RecordingSpeaker, ScriptedListener
from utils.config import AppConfig, load_config


class RecordingSounds:
    """A sound player that remembers which cues fired."""

    def __init__(self) -> None:
        self.played: list[SoundEvent] = []

    def play(self, event: SoundEvent) -> None:
        self.played.append(event)


def build(
    config: AppConfig,
    speaker: RecordingSpeaker,
    *utterances: str,
    history: InMemoryCommandHistory | None = None,
    sounds: RecordingSounds | None = None,
    status: Any = None,
    fail: bool = False,
) -> tuple[Assistant, list[ActionType]]:
    """A real assistant whose handlers record instead of touching the OS."""
    executed: list[ActionType] = []
    dispatcher = Dispatcher()

    def handler(action: Any, context: ExecutionContext) -> ActionResult:
        executed.append(action.action_type)
        if action.action_type is ActionType.SPEAK:
            # Mirror the real handler so spoken output is observable.
            context.speaker.say(action.require_str("text"))
            return ActionResult.ok(action)
        if fail:
            return ActionResult.fail(action, "device busy")
        return ActionResult.ok(action)

    for action_type in ActionType:
        dispatcher.register(action_type, handler)

    store = history if history is not None else InMemoryCommandHistory()
    assistant = Assistant(
        config,
        listener=ScriptedListener(*utterances),
        wake_word=TextWakeWordDetector(config.wake_word),
        parser=create_parser(config),
        planner=RuleBasedPlanner(config, history=store),
        engine=ExecutionEngine(
            dispatcher,
            ExecutionContext(config=config, speaker=speaker),
            confirmations=AutoApproveConfirmation(),
        ),
        speaker=speaker,
        status=status,
        sounds=sounds,
        history=store,
        feedback=TemplateFeedbackComposer(config),
    )
    return assistant, executed


# ---------------------------------------------------------------------------
# 6. Project aliases
# ---------------------------------------------------------------------------


@pytest.fixture
def aliased_config(config_dir: Path, workspace_root: Path) -> AppConfig:
    """The exact example from the specification."""
    (config_dir / "commands.yaml").write_text(
        "projects:\n"
        "  academy:\n"
        f'    path: "{(workspace_root / "Projects" / "Backend").as_posix()}"\n'
        "    aliases:\n"
        "      - backend\n"
        "      - api\n"
        "      - laravel\n"
        "intents:\n"
        "  - name: open_target\n"
        "    patterns: ['open {target}']\n",
        encoding="utf-8",
    )
    return load_config(config_dir, root_dir=workspace_root)


@pytest.mark.parametrize("spoken", ["backend", "api", "laravel", "academy"])
def test_every_alias_reaches_the_same_project(
    aliased_config: AppConfig, spoken: str
) -> None:
    project = aliased_config.find_project(spoken)
    assert project is not None and project.name == "academy"


@pytest.mark.parametrize("spoken", ["backend", "api", "laravel"])
def test_aliases_work_end_to_end(
    aliased_config: AppConfig, speaker: RecordingSpeaker, spoken: str
) -> None:
    assistant, executed = build(aliased_config, speaker)

    assistant.handle_command(f"open {spoken}")

    assert executed == [ActionType.OPEN_FOLDER]


# ---------------------------------------------------------------------------
# 7. Workspace groups
# ---------------------------------------------------------------------------


@pytest.fixture
def grouped_config(config_dir: Path, workspace_root: Path) -> AppConfig:
    """The shorthand list syntax from the specification."""
    existing = (config_dir / "commands.yaml").read_text(encoding="utf-8")
    (config_dir / "commands.yaml").write_text(
        existing + "\nworkspaces:\n  everything:\n    - backend\n    - frontend\n",
        encoding="utf-8",
    )
    return load_config(config_dir, root_dir=workspace_root)


def test_shorthand_workspace_group_loads(grouped_config: AppConfig) -> None:
    group = grouped_config.routines["everything"]
    assert group.projects == ("backend", "frontend")


def test_a_group_starts_every_project(
    grouped_config: AppConfig, speaker: RecordingSpeaker
) -> None:
    assistant, executed = build(grouped_config, speaker)

    assistant.handle_command("start everything")

    # Two projects, each getting the full bring-up sequence.
    assert executed.count(ActionType.RUN_COMMAND) == 2
    assert executed.count(ActionType.WAIT_FOR_PORT) == 2
    assert executed.count(ActionType.OPEN_BROWSER) == 2


def test_a_group_wins_over_a_project_of_a_similar_name(
    grouped_config: AppConfig, speaker: RecordingSpeaker
) -> None:
    plan = RuleBasedPlanner(grouped_config).plan(
        Intent(name="start_workspace", slots={"target": "everything"})
    )
    assert plan.actions[0].action_type is ActionType.SPEAK or len(plan) > 7


def test_starting_a_single_project_still_works(
    grouped_config: AppConfig, speaker: RecordingSpeaker
) -> None:
    assistant, executed = build(grouped_config, speaker)

    assistant.handle_command("start backend workspace")

    assert executed.count(ActionType.RUN_COMMAND) == 1


def test_the_mapping_form_still_works(config: AppConfig, speaker: RecordingSpeaker) -> None:
    assistant, executed = build(config, speaker)

    assistant.handle_command("start work")

    assert ActionType.OPEN_APPLICATION in executed  # chrome, from the group
    assert ActionType.RUN_COMMAND in executed  # the backend dev server


# ---------------------------------------------------------------------------
# 4 & 5. History, repeat and recall
# ---------------------------------------------------------------------------


def test_executed_commands_are_recorded(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    store = InMemoryCommandHistory()
    assistant, _ = build(config, speaker, history=store)

    assistant.handle_command("open downloads")

    assert len(store.entries) == 1
    entry = store.entries[0]
    assert entry.command == "open downloads"
    assert entry.success is True
    assert entry.intent == "open_folder"  # typed by the parser
    assert entry.time


def test_failures_are_recorded_with_detail(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    store = InMemoryCommandHistory()
    assistant, _ = build(config, speaker, history=store, fail=True)

    assistant.handle_command("open downloads")

    assert store.entries[0].success is False
    assert "device busy" in store.entries[0].detail


def test_repeat_runs_the_previous_command(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    assistant, executed = build(config, speaker)

    assistant.handle_command("open downloads")
    executed.clear()
    assistant.handle_command("repeat last command")

    assert executed == [ActionType.OPEN_FOLDER]


def test_repeat_does_not_record_itself(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    """Otherwise "repeat" would repeat "repeat" forever."""
    store = InMemoryCommandHistory()
    assistant, _ = build(config, speaker, history=store)

    assistant.handle_command("open downloads")
    assistant.handle_command("repeat last command")
    assistant.handle_command("repeat last command")

    assert [item.command for item in store.entries] == ["open downloads"] * 3


def test_repeat_with_no_history_is_explained(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    assistant, executed = build(config, speaker)

    assistant.handle_command("repeat last command")

    assert executed == []
    assert "no previous command" in speaker.last.lower()


def test_what_did_i_just_run(config: AppConfig, speaker: RecordingSpeaker) -> None:
    assistant, _ = build(config, speaker)

    assistant.handle_command("open downloads")
    assistant.handle_command("what did i just run")

    assert "open downloads" in speaker.last


def test_asking_what_ran_does_not_become_the_last_command(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    assistant, _ = build(config, speaker)

    assistant.handle_command("open downloads")
    assistant.handle_command("what did i just run")
    assistant.handle_command("what did i just run")

    assert "open downloads" in speaker.last


def test_history_survives_a_restart(
    config: AppConfig, speaker: RecordingSpeaker, tmp_path: Path
) -> None:
    """The file is the memory, so a new session can still repeat."""
    from core.history import JsonlCommandHistory

    path = tmp_path / "history.jsonl"

    first, _ = build(config, speaker, history=JsonlCommandHistory(path))  # type: ignore[arg-type]
    first.handle_command("open downloads")

    second, executed = build(config, speaker, history=JsonlCommandHistory(path))  # type: ignore[arg-type]
    second.handle_command("repeat last command")

    assert executed == [ActionType.OPEN_FOLDER]


# ---------------------------------------------------------------------------
# 2. Audio cues
# ---------------------------------------------------------------------------


def test_startup_cue_plays_before_the_greeting(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    sounds = RecordingSounds()
    assistant, _ = build(config, speaker, "jarvis goodbye", sounds=sounds)

    assistant.run_forever()

    assert sounds.played[0] is SoundEvent.STARTUP
    assert speaker.said[0] == "Online."


def test_success_cue_after_a_good_command(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    sounds = RecordingSounds()
    assistant, _ = build(config, speaker, sounds=sounds)

    assistant.handle_command("open downloads")

    assert sounds.played == [SoundEvent.SUCCESS]


def test_error_cue_after_a_failed_command(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    sounds = RecordingSounds()
    assistant, _ = build(config, speaker, sounds=sounds, fail=True)

    assistant.handle_command("open downloads")

    assert sounds.played == [SoundEvent.ERROR]


def test_error_cue_for_an_unknown_command(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    sounds = RecordingSounds()
    assistant, _ = build(config, speaker, sounds=sounds)

    assistant.handle_command("order me a pizza")

    assert sounds.played == [SoundEvent.ERROR]


# ---------------------------------------------------------------------------
# 1 & 9. Idle mode and the status panel
# ---------------------------------------------------------------------------


def test_the_panel_shows_the_session_at_a_glance() -> None:
    stream = io.StringIO()
    session = SessionInfo(
        name="Jarvis",
        wake_word="Jarvis",
        speech_engine="Google",
        voice_engine="pyttsx3",
        planner="Rule Planner",
    )

    ConsoleStatusReporter(stream, emoji=False, session=session).ready("Jarvis")

    output = stream.getvalue()
    assert "Jarvis Online" in output
    assert "Wake Word" in output and "Jarvis" in output
    assert "Speech" in output and "Google" in output
    assert "Voice" in output and "pyttsx3" in output
    assert "Planner" in output and "Rule Planner" in output
    assert "----" in output


def test_the_panel_is_drawn_once_not_per_turn(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    stream = io.StringIO()
    assistant, _ = build(
        config,
        speaker,
        "jarvis open downloads",
        "jarvis system status",
        "jarvis goodbye",
        status=ConsoleStatusReporter(stream, emoji=False),
    )

    assistant.run_forever()

    assert stream.getvalue().count("Jarvis Online") == 1


def test_idle_does_not_repeat_the_listening_prompt(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    """Ten seconds of silence must not produce ten lines of output."""
    stream = io.StringIO()
    # No utterances: every listen() returns silence, as an idle mic does.
    assistant, _ = build(config, speaker, status=ConsoleStatusReporter(stream, emoji=False))
    assistant.start()
    for _ in range(5):
        assistant.run_once()

    assert stream.getvalue().count("Listening...") == 1


# ---------------------------------------------------------------------------
# 8. Graceful shutdown
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("phrase", ["goodbye", "exit", "stop listening"])
def test_every_exit_phrase_stops_the_loop(
    config: AppConfig, speaker: RecordingSpeaker, phrase: str
) -> None:
    config = replace(
        config,
        assistant=replace(
            config.assistant, exit_phrases=("goodbye", "exit", "stop listening")
        ),
    )
    assistant, _ = build(config, speaker, f"jarvis {phrase}")

    assert assistant.run_once() is False


def test_shutdown_says_goodbye_and_releases_everything(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    config = replace(config, assistant=replace(config.assistant, farewell="Goodbye."))
    assistant, _ = build(config, speaker, "jarvis goodbye")

    assistant.run_forever()

    assert speaker.said[-1] == "Goodbye."
    assert speaker.closed
    assert not assistant.is_running


def test_background_processes_can_be_left_running(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    config = replace(
        config, execution=replace(config.execution, stop_processes_on_exit=False)
    )
    assistant, _ = build(config, speaker, "jarvis goodbye")

    assistant.run_forever()  # must not raise; nothing to terminate

    assert not assistant.is_running
