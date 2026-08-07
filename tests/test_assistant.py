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


# ---------------------------------------------------------------------------
# Typed commands: the same pipeline, driven from somewhere other than a mic
# ---------------------------------------------------------------------------


class _RecordingLearner:
    """A learning recorder that only remembers it was asked."""

    def __init__(self) -> None:
        self.targets: list[str] = []
        self.commands: list[str] = []

    def try_learn_target(self, spoken: str):
        self.targets.append(spoken)
        return None

    def try_learn_command(self, command: str):
        self.commands.append(command)
        return None


def test_the_turn_carries_what_was_said(harness, speaker: RecordingSpeaker) -> None:
    """The reply used to be composed and thrown away; an HTTP caller needs it."""
    assistant, _, _ = harness()

    turn = assistant.handle_command("open downloads")

    assert turn.response == speaker.last
    assert turn.response, "a completed turn always says something"


def test_speak_false_returns_the_reply_without_saying_it(
    harness, speaker: RecordingSpeaker
) -> None:
    """Typing a command should not make the machine talk - but the words are
    still composed, recorded and returned."""
    assistant, _, _ = harness()

    turn = assistant.handle_command("open downloads", speak=False)

    assert speaker.said == []
    assert turn.response
    assert assistant.last_response == turn.response


def test_speak_false_still_executes_the_plan(harness) -> None:
    assistant, dispatcher, _ = harness()

    assistant.handle_command("open downloads", speak=False)

    assert dispatcher.action_types == [ActionType.OPEN_FOLDER]


def test_learn_false_never_asks_what_something_means(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    """The ask-back listens on the microphone, which only the loop thread
    owns - so the typed path must not be able to reach it."""
    learner = _RecordingLearner()
    dispatcher = RecordingDispatcher(speaker)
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
        learning=learner,
    )

    turn = assistant.handle_command("open zzznosuchthing", learn=False)

    assert learner.targets == [] and learner.commands == []
    assert not turn.plan, "an unknown target still produces no plan"

    # ...and the default is unchanged: voice turns still learn.
    assistant.handle_command("open zzznosuchthing")
    assert learner.targets or learner.commands


def test_repeat_last_still_works_while_the_turn_lock_is_held(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    """`_repeat_last` re-enters `handle_command`, which already holds the turn
    lock. With a plain Lock instead of an RLock this deadlocks - the test
    would hang rather than fail, so it is worth naming explicitly."""
    import threading

    from core.history import InMemoryCommandHistory

    dispatcher = RecordingDispatcher(speaker)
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
        history=InMemoryCommandHistory(),
    )
    assistant.handle_command("open downloads")
    dispatcher.calls.clear()

    done = threading.Event()

    def repeat() -> None:
        assistant.handle_command("repeat last command")
        done.set()

    threading.Thread(target=repeat, daemon=True).start()

    assert done.wait(timeout=10), "re-entering handle_command deadlocked"
    assert dispatcher.action_types == [ActionType.OPEN_FOLDER]


def test_two_threads_never_run_a_turn_at_the_same_time(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    """A typed command arrives on the API thread while the loop thread may be
    mid-turn. Both drive the speaker and the execution engine, so they must
    take it in turns."""
    import threading
    import time

    overlaps: list[str] = []
    in_flight = threading.Lock()

    class _SlowDispatcher(RecordingDispatcher):
        def _record(self, action: Action, context: ExecutionContext) -> ActionResult:
            if not in_flight.acquire(blocking=False):
                overlaps.append(action.description)
            else:
                # Wide enough that unsynchronised threads would collide.
                time.sleep(0.05)
                in_flight.release()
            return super()._record(action, context)

    dispatcher = _SlowDispatcher(speaker)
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

    threads = [
        threading.Thread(target=assistant.handle_command, args=("open downloads",))
        for _ in range(4)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)

    assert not any(t.is_alive() for t in threads), "a turn never finished"
    assert overlaps == [], f"turns overlapped: {overlaps}"
    assert len(dispatcher.calls) == 4


def _speaking_assistant(config: AppConfig, speaker: RecordingSpeaker):
    """An assistant whose SPEAK actions go through the real handler.

    The shared harness registers its own recording handler for every action
    type, which talks to the speaker directly - that would hide whether the
    *context* speaker was muted, which is the thing under test here.
    """
    from actions.speech import speak as speak_handler

    class _TalkingPlanner:
        """Plans a single SPEAK action - a plan that answers for itself."""

        def plan(self, intent: Intent) -> Plan:
            return Plan.of(
                [Action(ActionType.SPEAK, {"text": "planned by a model"}, "speak")],
                intent=intent.name,
                source="llm",
            )

    dispatcher = Dispatcher()
    dispatcher.register(ActionType.SPEAK, speak_handler)
    context = ExecutionContext(config=config, speaker=speaker)
    return Assistant(
        config,
        listener=ScriptedListener(),
        wake_word=TextWakeWordDetector(config.wake_word),
        parser=create_parser(config),
        planner=_TalkingPlanner(),
        engine=ExecutionEngine(
            dispatcher, context, confirmations=AutoApproveConfirmation()
        ),
        speaker=speaker,
        feedback=TemplateFeedbackComposer(config),
    )


def test_speak_false_also_silences_the_plans_own_speech(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    """A conversational plan answers through a SPEAK action rather than the
    `_finish` funnel, so muting the funnel alone is not enough."""
    assistant = _speaking_assistant(config, speaker)

    assistant.handle_command("anything", speak=False)

    assert speaker.said == [], "a typed command must not make the machine talk"


def test_a_conversational_answer_comes_back_as_the_response(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    """The feedback composer returns "" for a plan that answers itself, so the
    reply has to be recovered from what the plan said - otherwise a typed
    question gets an empty answer."""
    assistant = _speaking_assistant(config, speaker)

    turn = assistant.handle_command("anything", speak=False)

    assert turn.plan.is_conversational
    assert turn.response == "planned by a model"


def test_the_speaker_is_restored_after_a_silent_turn(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    """The mute is scoped to one turn; the next spoken turn must be audible."""
    assistant = _speaking_assistant(config, speaker)

    assistant.handle_command("anything", speak=False)
    assistant.handle_command("anything")

    assert speaker.said == ["planned by a model"]


# ---------------------------------------------------------------------------
# Not being heard: the failure modes that used to be silent
# ---------------------------------------------------------------------------


def _assistant_hearing(
    config: AppConfig,
    speaker: RecordingSpeaker,
    *utterances: str,
    wake_cue_is_external: bool = False,
) -> Assistant:
    """Like the `harness` fixture, but lets the audio-gate flag be set."""
    context = ExecutionContext(config=config, speaker=speaker)
    return Assistant(
        config,
        listener=ScriptedListener(*utterances),
        wake_word=TextWakeWordDetector(config.wake_word),
        parser=create_parser(config),
        planner=RuleBasedPlanner(config),
        engine=ExecutionEngine(
            RecordingDispatcher(speaker), context, confirmations=AutoApproveConfirmation()
        ),
        speaker=speaker,
        feedback=TemplateFeedbackComposer(config),
        wake_cue_is_external=wake_cue_is_external,
    )


def test_a_wake_word_with_nothing_after_it_is_reported(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    """An audio-gated listener only returns once the wake word has fired, so
    an empty transcript is a failed turn, not silence. It used to return with
    no log line and no reply - the user just stood there waiting."""
    assistant = _assistant_hearing(config, speaker, wake_cue_is_external=True)

    assistant.run_once()

    assert speaker.said == [config.assistant.not_understood_response]
    assert assistant.in_conversation, "we asked them to try again; do not make them re-wake"


def test_silence_is_still_silence_when_the_wake_word_is_text_matched(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    """Without an audio gate the loop hears every passing moment, so an empty
    transcript really does mean nobody spoke - saying "I didn't catch that"
    every few seconds would be intolerable."""
    assistant = _assistant_hearing(config, speaker, wake_cue_is_external=False)

    assistant.run_once()

    assert speaker.said == []


def test_answering_the_wake_word_keeps_listening(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    """Saying "Yes?" is a promise. Without opening the conversation window the
    follow-up arrives with no wake word in it and is thrown away, which breaks
    saying the name, waiting for the acknowledgement, then giving the command.
    """
    assistant = _assistant_hearing(config, speaker, "jarvis")

    assistant.run_once()

    assert speaker.said == ["Yes?"]
    assert assistant.in_conversation, "the follow-up would have been ignored"
