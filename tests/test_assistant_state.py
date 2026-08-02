"""Tests for the v1.0 polish: AssistantState tracking and the wake-word beep.

Same harness style as ``test_assistant.py`` - the full pipeline runs, with
only the microphone and speaker faked.
"""

from __future__ import annotations

import pytest

from core.assistant import Assistant
from core.dispatcher import Dispatcher, ExecutionContext
from core.executor import AutoApproveConfirmation, ExecutionEngine
from core.feedback import TemplateFeedbackComposer
from core.models import Action, ActionResult, ActionType, AssistantState
from core.parser import create_parser
from core.planner import RuleBasedPlanner
from speech.sounds import SoundEvent
from speech.wakeword import TextWakeWordDetector
from tests.conftest import RecordingSpeaker, ScriptedListener
from utils.config import AppConfig


class RecordingSoundPlayer:
    def __init__(self) -> None:
        self.played: list[SoundEvent] = []

    def play(self, event: SoundEvent) -> None:
        self.played.append(event)


class StateSnapshottingDispatcher(Dispatcher):
    """Records what ``assistant.state`` reads *during* each action - the
    only way to observe a transient state from outside the loop."""

    def __init__(self, speaker: RecordingSpeaker) -> None:
        super().__init__()
        self.calls: list[Action] = []
        self.state_during_dispatch: list[AssistantState] = []
        self._speaker = speaker
        self.assistant: Assistant | None = None
        for action_type in ActionType:
            self.register(action_type, self._record)

    def _record(self, action: Action, context: ExecutionContext) -> ActionResult:
        self.calls.append(action)
        if self.assistant is not None:
            self.state_during_dispatch.append(self.assistant.state)
        if action.action_type is ActionType.SPEAK:
            self._speaker.say(action.require_str("text"))
        return ActionResult.ok(action, action.description)


def _build(config, speaker, *utterances, transcripts=None):
    """A minimal assistant for tests that only need the loop, not a dispatcher."""
    dispatcher = StateSnapshottingDispatcher(speaker)
    context = ExecutionContext(config=config, speaker=speaker)
    assistant = Assistant(
        config,
        listener=ScriptedListener(*utterances),
        wake_word=TextWakeWordDetector(config.wake_word),
        parser=create_parser(config),
        planner=RuleBasedPlanner(config),
        engine=ExecutionEngine(
            dispatcher, context, confirmations=AutoApproveConfirmation()
        ),
        speaker=speaker,
        feedback=TemplateFeedbackComposer(config),
        transcripts=transcripts,
    )
    dispatcher.assistant = assistant
    return assistant


@pytest.fixture
def harness(config: AppConfig, speaker: RecordingSpeaker):
    def build(
        *utterances: str, sounds: RecordingSoundPlayer | None = None
    ) -> tuple[Assistant, StateSnapshottingDispatcher, ScriptedListener]:
        dispatcher = StateSnapshottingDispatcher(speaker)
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
            sounds=sounds,
            feedback=TemplateFeedbackComposer(config),
        )
        dispatcher.assistant = assistant
        return assistant, dispatcher, listener

    return build


# ---------------------------------------------------------------------------
# AssistantState
# ---------------------------------------------------------------------------


def test_state_starts_offline_before_start_is_called(harness) -> None:
    assistant, _, _ = harness()
    assert assistant.state is AssistantState.OFFLINE


def test_state_is_idle_after_start(harness) -> None:
    assistant, _, _ = harness()
    assistant.start()
    assert assistant.state is AssistantState.IDLE
    assistant.close()


def test_state_is_offline_after_shutdown(harness) -> None:
    assistant, _, _ = harness()
    assistant.start()
    assistant.shutdown()
    assert assistant.state is AssistantState.OFFLINE


def test_state_is_executing_while_an_action_dispatches(harness) -> None:
    """The only way to observe a transient state is from inside a hook the
    pipeline calls synchronously - here, the dispatcher."""
    assistant, dispatcher, _ = harness()

    assistant.handle_command("open downloads")

    assert dispatcher.state_during_dispatch
    assert all(s is AssistantState.EXECUTING for s in dispatcher.state_during_dispatch)


def test_state_returns_to_idle_after_a_turn_completes(harness) -> None:
    assistant, _, _ = harness()
    assistant.handle_command("open downloads")
    assert assistant.state is AssistantState.IDLE


def test_state_returns_to_idle_after_a_failed_turn(harness) -> None:
    assistant, _, _ = harness()
    assistant.handle_command("start mainframe workspace")  # unresolvable target
    assert assistant.state is AssistantState.IDLE


def test_state_returns_to_idle_after_an_unknown_command(harness) -> None:
    assistant, _, _ = harness()
    assistant.handle_command("order me a pizza")
    assert assistant.state is AssistantState.IDLE


def test_run_once_leaves_state_idle_when_nothing_was_heard(harness) -> None:
    assistant, _, _ = harness("")
    assistant.run_once()
    assert assistant.state is AssistantState.IDLE


def test_run_once_leaves_state_idle_when_the_wake_word_is_absent(harness) -> None:
    assistant, dispatcher, _ = harness("open downloads")  # no "jarvis" prefix
    assistant.run_once()
    assert assistant.state is AssistantState.IDLE
    assert dispatcher.calls == []


def test_run_once_leaves_state_idle_after_a_bare_wake_word(harness) -> None:
    assistant, _, _ = harness("jarvis")
    assistant.run_once()
    assert assistant.state is AssistantState.IDLE


# ---------------------------------------------------------------------------
# Wake word beep
# ---------------------------------------------------------------------------


def test_wake_beep_plays_when_the_wake_word_is_heard(harness) -> None:
    sounds = RecordingSoundPlayer()
    assistant, _, _ = harness("jarvis open downloads", sounds=sounds)

    assistant.run_once()

    assert SoundEvent.WAKE in sounds.played


def test_wake_beep_plays_for_a_bare_wake_word_too(harness) -> None:
    sounds = RecordingSoundPlayer()
    assistant, _, _ = harness("jarvis", sounds=sounds)

    assistant.run_once()

    assert SoundEvent.WAKE in sounds.played


def test_wake_beep_does_not_play_when_the_wake_word_is_absent(harness) -> None:
    sounds = RecordingSoundPlayer()
    assistant, _, _ = harness("open downloads", sounds=sounds)

    assistant.run_once()

    assert SoundEvent.WAKE not in sounds.played


def test_wake_beep_plays_before_the_command_executes(harness) -> None:
    """ "Wake word -> beep -> start listening" - the beep must be the first
    thing that happens, strictly before any action runs."""
    order: list[str] = []

    class OrderTrackingSoundPlayer(RecordingSoundPlayer):
        def play(self, event: SoundEvent) -> None:
            super().play(event)
            order.append(f"sound:{event}")

    assistant, dispatcher, _ = harness(
        "jarvis open downloads", sounds=OrderTrackingSoundPlayer()
    )
    original_record = dispatcher._record

    def tracking_record(action, context):
        order.append(f"action:{action.action_type}")
        return original_record(action, context)

    dispatcher._record = tracking_record  # type: ignore[method-assign]
    for action_type in ActionType:
        dispatcher.register(action_type, dispatcher._record)

    assistant.run_once()

    assert order[0] == "sound:wake"
    assert any(item.startswith("action:") for item in order[1:])


# ---------------------------------------------------------------------------
# Conversation mode
# ---------------------------------------------------------------------------


def _talkative(config: AppConfig, **overrides):
    from dataclasses import replace

    return replace(config, wake_word=replace(config.wake_word, **overrides))


def test_a_follow_up_needs_no_wake_word_after_a_successful_command(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    talkative = _talkative(config, conversation_mode=True, conversation_timeout=8.0)
    dispatcher = StateSnapshottingDispatcher(speaker)
    context = ExecutionContext(config=talkative, speaker=speaker)
    assistant = Assistant(
        talkative,
        listener=ScriptedListener("jarvis open downloads", "open downloads"),
        wake_word=TextWakeWordDetector(talkative.wake_word),
        parser=create_parser(talkative),
        planner=RuleBasedPlanner(talkative),
        engine=ExecutionEngine(
            dispatcher, context, confirmations=AutoApproveConfirmation()
        ),
        speaker=speaker,
        feedback=TemplateFeedbackComposer(talkative),
    )

    assistant.run_once()  # with the wake word
    assert assistant.in_conversation
    assistant.run_once()  # without it

    assert len(dispatcher.calls) == 2


def test_no_conversation_window_opens_after_a_failed_command(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    talkative = _talkative(config, conversation_mode=True, conversation_timeout=8.0)
    dispatcher = StateSnapshottingDispatcher(speaker)
    context = ExecutionContext(config=talkative, speaker=speaker)
    assistant = Assistant(
        talkative,
        listener=ScriptedListener("jarvis start mainframe workspace"),
        wake_word=TextWakeWordDetector(talkative.wake_word),
        parser=create_parser(talkative),
        planner=RuleBasedPlanner(talkative),
        engine=ExecutionEngine(
            dispatcher, context, confirmations=AutoApproveConfirmation()
        ),
        speaker=speaker,
        feedback=TemplateFeedbackComposer(talkative),
    )

    assistant.run_once()
    assert not assistant.in_conversation


def test_conversation_mode_can_be_disabled(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    quiet = _talkative(config, conversation_mode=False)
    dispatcher = StateSnapshottingDispatcher(speaker)
    context = ExecutionContext(config=quiet, speaker=speaker)
    assistant = Assistant(
        quiet,
        listener=ScriptedListener("jarvis open downloads", "open downloads"),
        wake_word=TextWakeWordDetector(quiet.wake_word),
        parser=create_parser(quiet),
        planner=RuleBasedPlanner(quiet),
        engine=ExecutionEngine(
            dispatcher, context, confirmations=AutoApproveConfirmation()
        ),
        speaker=speaker,
        feedback=TemplateFeedbackComposer(quiet),
    )

    assistant.run_once()
    assert not assistant.in_conversation
    assistant.run_once()  # ignored - no wake word, no conversation window
    assert len(dispatcher.calls) == 1


def test_cancel_leaves_conversation_mode_without_ending_the_session(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    talkative = _talkative(config, conversation_mode=True, conversation_timeout=8.0)
    dispatcher = StateSnapshottingDispatcher(speaker)
    context = ExecutionContext(config=talkative, speaker=speaker)
    assistant = Assistant(
        talkative,
        listener=ScriptedListener("jarvis open downloads", "cancel"),
        wake_word=TextWakeWordDetector(talkative.wake_word),
        parser=create_parser(talkative),
        planner=RuleBasedPlanner(talkative),
        engine=ExecutionEngine(
            dispatcher, context, confirmations=AutoApproveConfirmation()
        ),
        speaker=speaker,
        feedback=TemplateFeedbackComposer(talkative),
    )

    assistant.run_once()
    assert assistant.in_conversation

    assert assistant.run_once() is True  # still running, just not conversing
    assert not assistant.in_conversation
    assert len(dispatcher.calls) == 1


def test_an_exit_phrase_still_ends_the_session_from_conversation_mode(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    talkative = _talkative(config, conversation_mode=True, conversation_timeout=8.0)
    dispatcher = StateSnapshottingDispatcher(speaker)
    context = ExecutionContext(config=talkative, speaker=speaker)
    assistant = Assistant(
        talkative,
        listener=ScriptedListener("jarvis open downloads", "goodbye"),
        wake_word=TextWakeWordDetector(talkative.wake_word),
        parser=create_parser(talkative),
        planner=RuleBasedPlanner(talkative),
        engine=ExecutionEngine(
            dispatcher, context, confirmations=AutoApproveConfirmation()
        ),
        speaker=speaker,
        feedback=TemplateFeedbackComposer(talkative),
    )

    assistant.run_once()
    assert assistant.run_once() is False
    assert not assistant.in_conversation


def test_the_conversation_window_expires(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    """A tiny timeout is the honest way to test expiry - no clock patching."""
    talkative = _talkative(config, conversation_mode=True, conversation_timeout=0.05)
    dispatcher = StateSnapshottingDispatcher(speaker)
    context = ExecutionContext(config=talkative, speaker=speaker)
    assistant = Assistant(
        talkative,
        listener=ScriptedListener("jarvis open downloads", "open downloads"),
        wake_word=TextWakeWordDetector(talkative.wake_word),
        parser=create_parser(talkative),
        planner=RuleBasedPlanner(talkative),
        engine=ExecutionEngine(
            dispatcher, context, confirmations=AutoApproveConfirmation()
        ),
        speaker=speaker,
        feedback=TemplateFeedbackComposer(talkative),
    )

    assistant.run_once()
    assert assistant.in_conversation

    import time as _time

    _time.sleep(0.12)
    assert not assistant.in_conversation

    assistant.run_once()  # follow-up arrives too late; ignored
    assert len(dispatcher.calls) == 1


def test_entering_conversation_mode_beeps_once_not_per_follow_up(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    talkative = _talkative(config, conversation_mode=True, conversation_timeout=8.0)
    sounds = RecordingSoundPlayer()
    dispatcher = StateSnapshottingDispatcher(speaker)
    context = ExecutionContext(config=talkative, speaker=speaker)
    assistant = Assistant(
        talkative,
        listener=ScriptedListener("jarvis open downloads", "open downloads"),
        wake_word=TextWakeWordDetector(talkative.wake_word),
        parser=create_parser(talkative),
        planner=RuleBasedPlanner(talkative),
        engine=ExecutionEngine(
            dispatcher, context, confirmations=AutoApproveConfirmation()
        ),
        speaker=speaker,
        sounds=sounds,
        feedback=TemplateFeedbackComposer(talkative),
    )

    assistant.run_once()
    # One for the wake word, one for the conversation window opening.
    assert sounds.played.count(SoundEvent.WAKE) == 2

    assistant.run_once()
    # The follow-up neither re-triggers the wake beep nor re-announces the
    # window it is already inside.
    assert sounds.played.count(SoundEvent.WAKE) == 2


# ---------------------------------------------------------------------------
# Interim transcripts (streaming plumbing)
# ---------------------------------------------------------------------------


def test_partial_transcript_is_empty_without_a_streaming_recogniser(harness) -> None:
    assistant, _, _ = harness()
    assert assistant.partial_transcript == ""


def test_partial_transcript_is_readable_while_a_phrase_is_in_flight(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    """What a streaming backend would do: publish interim text mid-capture."""
    from core.transcript import TranscriptRelay

    relay = TranscriptRelay()
    assistant = _build(config, speaker, transcripts=relay)

    relay.publish("what is lara")

    assert assistant.partial_transcript == "what is lara"


def test_the_final_transcript_supersedes_the_partial(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    from core.transcript import TranscriptRelay

    relay = TranscriptRelay()
    assistant = _build(config, speaker, "jarvis open downloads", transcripts=relay)
    relay.publish("open down")

    assistant.run_once()

    assert assistant.partial_transcript == ""
    assert assistant.last_transcript == "jarvis open downloads"


def test_a_stale_partial_is_cleared_even_when_nothing_was_heard(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    """Silence must not leave half a sentence on the dashboard."""
    from core.transcript import TranscriptRelay

    relay = TranscriptRelay()
    assistant = _build(config, speaker, "", transcripts=relay)
    relay.publish("half a sentence")

    assistant.run_once()

    assert assistant.partial_transcript == ""
