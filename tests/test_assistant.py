"""End-to-end tests of the assistant loop.

The full pipeline runs - listener, wake word, parser, planner, dispatcher,
engine - with only the *edges* faked: a scripted listener instead of a
microphone, a recording speaker instead of a sound card, and a dispatcher whose
handlers record calls instead of launching processes.

This is the "example execution flow" from the specification, executed.
"""

from __future__ import annotations

import pytest

from core.assistant import Assistant
from core.dispatcher import Dispatcher, ExecutionContext
from core.executor import AutoApproveConfirmation, ExecutionEngine
from core.feedback import TemplateFeedbackComposer
from core.models import (
    Action,
    ActionResult,
    ActionType,
    Intent,
    ListenerClosedError,
    Plan,
)
from core.parser import create_parser
from core.planner import RuleBasedPlanner
from speech.wakeword import TextWakeWordDetector
from tests.conftest import RecordingSpeaker, ScriptedListener
from utils.config import AppConfig


class RecordingDispatcher(Dispatcher):
    """Registers a recording handler for every action type."""

    def __init__(self, speaker: RecordingSpeaker) -> None:
        super().__init__()
        self.calls: list[Action] = []
        for action_type in ActionType:
            self.register(action_type, self._record)
        self._speaker = speaker

    def _record(self, action: Action, context: ExecutionContext) -> ActionResult:
        self.calls.append(action)
        if action.action_type is ActionType.SPEAK:
            self._speaker.say(action.require_str("text"))
        return ActionResult.ok(action, action.description)

    @property
    def action_types(self) -> list[ActionType]:
        return [action.action_type for action in self.calls]


@pytest.fixture
def harness(config: AppConfig, speaker: RecordingSpeaker):
    """Builds an assistant whose only fakes are the microphone and speaker."""

    def build(*utterances: str) -> tuple[Assistant, RecordingDispatcher, ScriptedListener]:
        dispatcher = RecordingDispatcher(speaker)
        listener = ScriptedListener(*utterances)
        context = ExecutionContext(config=config, speaker=speaker)
        assistant = Assistant(
            config,
            listener=listener,
            wake_word=TextWakeWordDetector(config.wake_word),
            parser=create_parser(config),
            planner=RuleBasedPlanner(config),
            engine=ExecutionEngine(
                dispatcher, context, confirmations=AutoApproveConfirmation()
            ),
            speaker=speaker,
            feedback=TemplateFeedbackComposer(config),
        )
        return assistant, dispatcher, listener

    return build


# ---------------------------------------------------------------------------
# The specification's headline flow
# ---------------------------------------------------------------------------


def test_start_backend_workspace_end_to_end(harness, speaker: RecordingSpeaker) -> None:
    assistant, dispatcher, _ = harness()

    turn = assistant.handle_command("start backend workspace")

    assert turn.intent.name == "start_workspace"
    assert dispatcher.action_types == [
        ActionType.OPEN_APPLICATION,
        ActionType.OPEN_FOLDER,
        ActionType.OPEN_TERMINAL,
        ActionType.RUN_COMMAND,
        ActionType.WAIT_FOR_PORT,
        ActionType.OPEN_BROWSER,
    ]
    assert turn.report.succeeded
    # No trailing speak action: the assistant announces the outcome centrally.
    assert speaker.said == ["Backend workspace is ready."]


def test_wake_word_is_required(harness) -> None:
    assistant, dispatcher, _ = harness("open downloads")
    assistant.run_once()
    assert dispatcher.calls == [], "an utterance without the wake word must be ignored"


def test_wake_word_prefixed_command_runs(harness) -> None:
    assistant, dispatcher, _ = harness("jarvis open downloads")
    assistant.run_once()
    assert dispatcher.action_types == [ActionType.OPEN_FOLDER]


def test_bare_wake_word_acknowledges(harness, speaker: RecordingSpeaker) -> None:
    assistant, dispatcher, _ = harness("jarvis")
    assistant.run_once()
    assert dispatcher.calls == []
    assert speaker.said == ["Yes?"]


def test_exit_phrase_stops_the_loop(harness) -> None:
    assistant, _, _ = harness("jarvis stop listening")
    assert assistant.run_once() is False


def test_silence_keeps_listening(harness) -> None:
    assistant, dispatcher, _ = harness()
    assert assistant.run_once() is True
    assert dispatcher.calls == []


def test_a_closed_input_stream_stops_the_loop(config: AppConfig, speaker) -> None:
    """Piped stdin must end the loop, not spin on end-of-file forever."""

    class ClosedListener:
        def start(self) -> None: ...

        def listen(self):
            raise ListenerClosedError("End of input")

        def stop(self) -> None: ...

    assistant = Assistant(
        config,
        listener=ClosedListener(),
        wake_word=TextWakeWordDetector(config.wake_word),
        parser=create_parser(config),
        planner=RuleBasedPlanner(config),
        engine=ExecutionEngine(
            Dispatcher(),
            ExecutionContext(config=config, speaker=speaker),
            confirmations=AutoApproveConfirmation(),
        ),
        speaker=speaker,
        feedback=TemplateFeedbackComposer(config),
    )

    assert assistant.run_once() is False


def test_run_forever_processes_then_stops(harness, speaker: RecordingSpeaker) -> None:
    assistant, dispatcher, listener = harness(
        "jarvis open downloads", "jarvis system status", "jarvis goodbye"
    )

    assistant.run_forever()

    assert dispatcher.action_types == [ActionType.OPEN_FOLDER, ActionType.SYSTEM_STATUS]
    assert listener.started and listener.stopped
    assert speaker.said[0] == "Online."
    assert speaker.said[-1] == "Bye."
    assert not assistant.is_running


# ---------------------------------------------------------------------------
# Failure handling
# ---------------------------------------------------------------------------


def test_unknown_command_is_spoken_not_raised(harness, speaker: RecordingSpeaker) -> None:
    assistant, dispatcher, _ = harness()

    turn = assistant.handle_command("order me a pizza")

    assert dispatcher.calls == []
    assert not turn.plan
    assert speaker.last == "Sorry, I don't know how to order me a pizza yet."


def test_planning_errors_are_explained_out_loud(harness, speaker: RecordingSpeaker) -> None:
    assistant, dispatcher, _ = harness()

    assistant.handle_command("start mainframe workspace")

    assert dispatcher.calls == []
    assert "mainframe" in speaker.last


def test_a_failing_action_does_not_stop_the_assistant(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    dispatcher = Dispatcher()
    for action_type in ActionType:
        dispatcher.register(action_type, lambda a, c: ActionResult.fail(a, "device busy"))
    context = ExecutionContext(config=config, speaker=speaker)
    assistant = Assistant(
        config,
        listener=ScriptedListener(),
        wake_word=TextWakeWordDetector(config.wake_word),
        parser=create_parser(config),
        planner=RuleBasedPlanner(config),
        engine=ExecutionEngine(
            dispatcher, context, confirmations=AutoApproveConfirmation()
        ),
        speaker=speaker,
        feedback=TemplateFeedbackComposer(config),
    )

    turn = assistant.handle_command("open downloads")

    assert not turn.report.succeeded
    # The raw handler message stays in the log; the user hears a friendly line.
    assert speaker.said == ["Sorry, I couldn't open the Downloads folder."]


# ---------------------------------------------------------------------------
# Wiring guarantees
# ---------------------------------------------------------------------------


def test_the_engine_never_sees_raw_speech(harness) -> None:
    """Only Action objects reach the dispatcher - never a transcript."""
    assistant, dispatcher, _ = harness()
    assistant.handle_command("open downloads")

    for action in dispatcher.calls:
        assert isinstance(action, Action)
        assert "open downloads" not in str(action.parameters)


def test_planner_can_be_swapped_without_touching_the_assistant(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    """The AI extension point, exercised."""

    class ScriptedPlanner:
        def plan(self, intent: Intent) -> Plan:
            return Plan.of(
                [Action(ActionType.SPEAK, {"text": "planned by a model"}, "speak")],
                intent=intent.name,
                source="llm",
            )

    dispatcher = RecordingDispatcher(speaker)
    context = ExecutionContext(config=config, speaker=speaker)
    assistant = Assistant(
        config,
        listener=ScriptedListener(),
        wake_word=TextWakeWordDetector(config.wake_word),
        parser=create_parser(config),
        planner=ScriptedPlanner(),
        engine=ExecutionEngine(
            dispatcher, context, confirmations=AutoApproveConfirmation()
        ),
        speaker=speaker,
        feedback=TemplateFeedbackComposer(config),
    )

    turn = assistant.handle_command("do something entirely novel")

    assert turn.plan.source == "llm"
    assert speaker.last == "planned by a model"


def test_close_leaves_background_processes_running(
    harness, config: AppConfig, speaker: RecordingSpeaker
) -> None:
    assistant, _, listener = harness()
    assistant.close()
    assert listener.stopped and speaker.closed
