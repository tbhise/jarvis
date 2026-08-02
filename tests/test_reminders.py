"""Tests for recurring reminders: intervals, storage, actions and the loop.

Mirrors the shape of ``test_history.py`` - protocol conformance for the three
store implementations, then the layers built on top of them (action handlers,
planner handlers, and the assistant's own polling/nagging loop).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from actions import reminders as reminder_actions
from actions.reminders import (
    acknowledge_reminder,
    cancel_reminder,
    create_reminder,
    list_reminders,
)
from core.assistant import Assistant
from core.dispatcher import Dispatcher, ExecutionContext
from core.executor import AutoApproveConfirmation, ExecutionEngine
from core.feedback import TemplateFeedbackComposer
from core.models import Action, ActionType, Intent, ParameterError, PlanningError
from core.parser import create_parser
from core.planner import (
    RuleBasedPlanner,
    handle_acknowledge_reminder,
    handle_cancel_reminder,
    handle_create_reminder,
    handle_list_reminders,
)
from core.reminders import (
    InMemoryReminderStore,
    JsonReminderStore,
    NullReminderStore,
    Reminder,
    ReminderReader,
    ReminderStore,
    create_reminder_store,
    format_interval,
    parse_interval,
)
from speech.wakeword import TextWakeWordDetector
from tests.conftest import RecordingSpeaker, ScriptedListener
from utils.config import AppConfig

MOMENT = datetime(2026, 8, 1, 9, 0, tzinfo=UTC)


def action(action_type: ActionType, **parameters: object) -> Action:
    return Action(action_type=action_type, parameters=parameters)


# ---------------------------------------------------------------------------
# Interval parsing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("hour", 3600.0),
        ("an hour", 3600.0),
        ("a hour", 3600.0),
        ("30 minutes", 1800.0),
        ("thirty minutes", None),  # word numbers only cover one..ten, twelve
        ("ten minutes", 600.0),
        ("two hours", 7200.0),
        ("three hours", 10_800.0),
        ("half an hour", 1800.0),
        ("half a day", 43_200.0),
        ("day", 86_400.0),
        ("week", 604_800.0),
        ("minute", 60.0),
        # A literal decimal never reaches this function in practice:
        # normalisation strips the "." from spoken text before the parser
        # sees it (ASR never transcribes "2.5" as punctuation either), so
        # "2 5 hours" is correctly rejected rather than silently misread.
        ("2.5 hours", None),
        ("", None),
        ("a potato", None),
        ("5 elephants", None),
        ("zero minutes", None),
    ],
)
def test_parse_interval(text: str, seconds: float | None) -> None:
    assert parse_interval(text) == seconds


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (3600, "1 hour"),
        (1800, "30 minutes"),
        (90, "1.5 minutes"),
        (45, "45 seconds"),
        (0, "0 seconds"),
        (5400, "1.5 hours"),
        (7200, "2 hours"),
        (86_400, "1 day"),
        (604_800, "1 week"),
    ],
)
def test_format_interval(seconds: float, text: str) -> None:
    assert format_interval(seconds) == text


def test_format_and_parse_round_trip() -> None:
    for seconds in (60.0, 3600.0, 7200.0, 86_400.0, 604_800.0):
        assert parse_interval(format_interval(seconds)) == seconds


# ---------------------------------------------------------------------------
# The Reminder lifecycle
# ---------------------------------------------------------------------------


def test_create_sets_due_at_one_interval_out() -> None:
    reminder = Reminder.create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0, now=MOMENT
    )
    assert reminder.due_at_time == MOMENT + timedelta(hours=1)
    assert not reminder.awaiting_ack
    assert reminder.fire_count == 0


def test_is_due() -> None:
    reminder = Reminder.create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0, now=MOMENT
    )
    assert not reminder.is_due(MOMENT + timedelta(minutes=59))
    assert reminder.is_due(MOMENT + timedelta(hours=1))
    assert reminder.is_due(MOMENT + timedelta(hours=2))


def test_fired_awaits_acknowledgement_and_reschedules_the_retry() -> None:
    reminder = Reminder.create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0, now=MOMENT
    )
    fired = reminder.fired(now=MOMENT + timedelta(hours=1))

    assert fired.awaiting_ack
    assert fired.fire_count == 1
    assert fired.due_at_time == MOMENT + timedelta(hours=1, minutes=15)
    # Not due again immediately - only after the retry window.
    assert not fired.is_due(MOMENT + timedelta(hours=1, minutes=1))
    assert fired.is_due(MOMENT + timedelta(hours=1, minutes=15))


def test_repeated_firing_increments_the_count() -> None:
    reminder = Reminder.create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0, now=MOMENT
    )
    once = reminder.fired(now=MOMENT)
    twice = once.fired(now=MOMENT + timedelta(minutes=15))
    assert twice.fire_count == 2


def test_acknowledged_clears_the_nag_and_reschedules_from_now() -> None:
    reminder = Reminder.create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0, now=MOMENT
    )
    fired = reminder.fired(now=MOMENT + timedelta(hours=1))
    ack_time = MOMENT + timedelta(hours=1, minutes=5)
    acked = fired.acknowledged(now=ack_time)

    assert not acked.awaiting_ack
    assert acked.fire_count == 0
    assert acked.due_at_time == ack_time + timedelta(hours=1)


def test_spoken_prompt() -> None:
    reminder = Reminder.create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0, now=MOMENT
    )
    assert reminder.spoken_prompt() == "Time to drink water."


def test_spoken_description_mentions_time_remaining() -> None:
    reminder = Reminder.create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0, now=MOMENT
    )
    description = reminder.spoken_description(now=MOMENT + timedelta(minutes=30))
    assert "drink water every 1 hour" in description
    assert "30 minutes" in description


def test_spoken_description_while_awaiting_acknowledgement() -> None:
    reminder = Reminder.create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0, now=MOMENT
    ).fired(now=MOMENT)
    assert "waiting for you to say yes" in reminder.spoken_description(now=MOMENT)


def test_round_trips_through_a_dict() -> None:
    original = Reminder.create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0, now=MOMENT
    )
    restored = Reminder.from_dict(original.to_dict())
    assert restored == original


def test_from_dict_rejects_malformed_records() -> None:
    assert Reminder.from_dict("not a dict") is None
    assert Reminder.from_dict({"id": "abc"}) is None  # no message
    assert Reminder.from_dict({"message": "  "}) is None  # blank message
    assert Reminder.from_dict({"message": "x"}) is None  # no id


# ---------------------------------------------------------------------------
# Store protocol conformance
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "store",
    [NullReminderStore(), InMemoryReminderStore(), JsonReminderStore(Path("x"))],
)
def test_every_store_satisfies_the_protocols(store: object) -> None:
    assert isinstance(store, ReminderStore)
    assert isinstance(store, ReminderReader)


def test_null_store_has_no_side_effects() -> None:
    store = NullReminderStore()
    reminder = store.create("drink water", interval_seconds=3600.0, retry_seconds=900.0)
    assert reminder.message == "drink water"  # still a real object to speak about
    assert store.all() == ()
    assert store.cancel(reminder.id) is False
    assert store.mark_fired(reminder.id) is None
    assert store.acknowledge(reminder.id) is None


def test_in_memory_store_create_and_cancel() -> None:
    store = InMemoryReminderStore()
    reminder = store.create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0, now=MOMENT
    )
    assert store.all() == (reminder,)
    assert store.cancel(reminder.id) is True
    assert store.all() == ()
    assert store.cancel(reminder.id) is False  # already gone


def test_in_memory_store_due_and_pending() -> None:
    store = InMemoryReminderStore()
    reminder = store.create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0, now=MOMENT
    )
    assert store.due(now=MOMENT) == ()
    assert store.due(now=MOMENT + timedelta(hours=1)) == (reminder,)

    fired = store.mark_fired(reminder.id, now=MOMENT + timedelta(hours=1))
    assert fired is not None and fired.awaiting_ack
    assert store.pending_acknowledgement() == (fired,)

    acked = store.acknowledge(reminder.id, now=MOMENT + timedelta(hours=1, minutes=1))
    assert acked is not None and not acked.awaiting_ack
    assert store.pending_acknowledgement() == ()


def test_in_memory_store_operations_on_missing_id_are_harmless() -> None:
    store = InMemoryReminderStore()
    assert store.mark_fired("nope") is None
    assert store.acknowledge("nope") is None


def test_find_by_message_matches_by_substring() -> None:
    store = InMemoryReminderStore()
    store.create("drink water", interval_seconds=3600.0, retry_seconds=900.0, now=MOMENT)
    found = store.find_by_message("water")
    assert found is not None and found.message == "drink water"


def test_find_by_message_falls_back_to_the_sole_reminder() -> None:
    store = InMemoryReminderStore()
    reminder = store.create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0, now=MOMENT
    )
    assert store.find_by_message("") == reminder


def test_find_by_message_with_no_match_and_several_reminders() -> None:
    store = InMemoryReminderStore()
    store.create("drink water", interval_seconds=3600.0, retry_seconds=900.0, now=MOMENT)
    store.create("stretch", interval_seconds=3600.0, retry_seconds=900.0, now=MOMENT)
    assert store.find_by_message("") is None
    assert store.find_by_message("something else") is None


# ---------------------------------------------------------------------------
# The JSON file store
# ---------------------------------------------------------------------------


def test_json_store_persists_across_instances(tmp_path: Path) -> None:
    path = tmp_path / "reminders.json"
    first = JsonReminderStore(path)
    reminder = first.create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0, now=MOMENT
    )

    second = JsonReminderStore(path)
    assert second.all() == (reminder,)


def test_json_store_creates_the_directory(tmp_path: Path) -> None:
    path = tmp_path / "deep" / "nested" / "reminders.json"
    JsonReminderStore(path).create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0
    )
    assert path.is_file()


def test_json_store_survives_a_corrupt_file(tmp_path: Path) -> None:
    path = tmp_path / "reminders.json"
    path.write_text("not json at all", encoding="utf-8")
    store = JsonReminderStore(path)
    assert store.all() == ()
    store.create("drink water", interval_seconds=3600.0, retry_seconds=900.0)
    assert len(store.all()) == 1


def test_json_store_skips_malformed_entries(tmp_path: Path) -> None:
    path = tmp_path / "reminders.json"
    path.write_text(
        '{"reminders": [{"id": "a", "message": "ok", "interval_seconds": 60,'
        ' "retry_seconds": 30, "created_at": "2026-01-01T00:00:00+00:00",'
        ' "due_at": "2026-01-01T00:01:00+00:00"}, {"no": "message"}, "garbage"]}',
        encoding="utf-8",
    )
    store = JsonReminderStore(path)
    assert [r.id for r in store.all()] == ["a"]


def test_json_store_mark_fired_and_acknowledge_persist(tmp_path: Path) -> None:
    path = tmp_path / "reminders.json"
    store = JsonReminderStore(path)
    reminder = store.create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0, now=MOMENT
    )
    store.mark_fired(reminder.id, now=MOMENT + timedelta(hours=1))

    reloaded = JsonReminderStore(path)
    assert reloaded.pending_acknowledgement()[0].id == reminder.id

    reloaded.acknowledge(reminder.id, now=MOMENT + timedelta(hours=1, minutes=1))
    assert JsonReminderStore(path).pending_acknowledgement() == ()


def test_json_store_unwritable_path_is_not_fatal(tmp_path: Path) -> None:
    blocker = tmp_path / "blocked"
    blocker.write_text("I am a file, not a directory", encoding="utf-8")
    JsonReminderStore(blocker / "reminders.json").create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0
    )


def test_factory(tmp_path: Path) -> None:
    assert isinstance(create_reminder_store(tmp_path), JsonReminderStore)
    assert isinstance(create_reminder_store(tmp_path, enabled=False), NullReminderStore)


# ---------------------------------------------------------------------------
# Action handlers
# ---------------------------------------------------------------------------


@pytest.fixture
def reminder_context(config: AppConfig, speaker: RecordingSpeaker) -> ExecutionContext:
    return ExecutionContext(
        config=config, speaker=speaker, reminders=InMemoryReminderStore()
    )


def test_create_reminder_action(reminder_context: ExecutionContext) -> None:
    result = create_reminder(
        action(ActionType.CREATE_REMINDER, message="drink water", interval_seconds=3600.0),
        reminder_context,
    )
    assert result.success
    assert result.spoken_success == "Okay, I will remind you to drink water every 1 hour."
    assert reminder_context.reminders.all()[0].message == "drink water"


def test_cancel_reminder_action_matches_by_message(
    reminder_context: ExecutionContext,
) -> None:
    reminder_context.reminders.create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0
    )
    result = cancel_reminder(
        action(ActionType.CANCEL_REMINDER, message="water"), reminder_context
    )
    assert result.success
    assert reminder_context.reminders.all() == ()


def test_cancel_reminder_action_with_nothing_configured(
    reminder_context: ExecutionContext,
) -> None:
    result = cancel_reminder(
        action(ActionType.CANCEL_REMINDER, message="water"), reminder_context
    )
    assert not result.success
    assert "don't have any reminders" in result.spoken_failure


def test_cancel_reminder_action_with_no_match(reminder_context: ExecutionContext) -> None:
    reminder_context.reminders.create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0
    )
    result = cancel_reminder(
        action(ActionType.CANCEL_REMINDER, message="stretch"), reminder_context
    )
    assert not result.success


def test_list_reminders_action_with_none(reminder_context: ExecutionContext) -> None:
    result = list_reminders(action(ActionType.LIST_REMINDERS), reminder_context)
    assert result.success
    assert result.spoken_success == "You have no reminders set."


def test_list_reminders_action_reads_them_all(reminder_context: ExecutionContext) -> None:
    reminder_context.reminders.create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0
    )
    reminder_context.reminders.create(
        "stretch", interval_seconds=1800.0, retry_seconds=900.0
    )
    result = list_reminders(action(ActionType.LIST_REMINDERS), reminder_context)
    assert "drink water" in result.spoken_success
    assert "stretch" in result.spoken_success


def test_acknowledge_reminder_action_with_nothing_pending(
    reminder_context: ExecutionContext,
) -> None:
    result = acknowledge_reminder(action(ActionType.ACKNOWLEDGE_REMINDER), reminder_context)
    assert not result.success


def test_acknowledge_reminder_action_clears_a_specific_reminder(
    reminder_context: ExecutionContext,
) -> None:
    reminders = reminder_context.reminders
    water = reminders.create("drink water", interval_seconds=3600.0, retry_seconds=900.0)
    reminders.mark_fired(water.id)

    result = acknowledge_reminder(
        action(ActionType.ACKNOWLEDGE_REMINDER, message="water"), reminder_context
    )
    assert result.success
    assert reminders.pending_acknowledgement() == ()


def test_acknowledge_reminder_action_with_no_message_clears_everything_pending(
    reminder_context: ExecutionContext,
) -> None:
    reminders = reminder_context.reminders
    water = reminders.create("drink water", interval_seconds=3600.0, retry_seconds=900.0)
    stretch = reminders.create("stretch", interval_seconds=1800.0, retry_seconds=900.0)
    reminders.mark_fired(water.id)
    reminders.mark_fired(stretch.id)

    result = acknowledge_reminder(action(ActionType.ACKNOWLEDGE_REMINDER), reminder_context)
    assert result.success
    assert reminders.pending_acknowledgement() == ()


def test_acknowledge_reminder_action_with_unmatched_message(
    reminder_context: ExecutionContext,
) -> None:
    reminders = reminder_context.reminders
    water = reminders.create("drink water", interval_seconds=3600.0, retry_seconds=900.0)
    reminders.mark_fired(water.id)

    result = acknowledge_reminder(
        action(ActionType.ACKNOWLEDGE_REMINDER, message="stretch"), reminder_context
    )
    assert not result.success
    assert reminders.pending_acknowledgement() != ()


def test_create_reminder_action_requires_a_message(
    reminder_context: ExecutionContext,
) -> None:
    with pytest.raises(ParameterError):
        create_reminder(
            action(ActionType.CREATE_REMINDER, interval_seconds=3600.0), reminder_context
        )


# ---------------------------------------------------------------------------
# Planner handlers
# ---------------------------------------------------------------------------


def test_handle_create_reminder(config: AppConfig) -> None:
    intent = Intent(
        name="create_reminder", slots={"message": "drink water", "interval": "hour"}
    )
    actions = handle_create_reminder(intent, config)
    assert len(actions) == 1
    assert actions[0].action_type is ActionType.CREATE_REMINDER
    assert actions[0].parameters["message"] == "drink water"
    assert actions[0].parameters["interval_seconds"] == 3600.0


def test_handle_create_reminder_without_a_message(config: AppConfig) -> None:
    intent = Intent(name="create_reminder", slots={"interval": "hour"})
    with pytest.raises(PlanningError):
        handle_create_reminder(intent, config)


def test_handle_create_reminder_with_an_unrecognised_interval(config: AppConfig) -> None:
    intent = Intent(
        name="create_reminder", slots={"message": "drink water", "interval": "a potato"}
    )
    with pytest.raises(PlanningError):
        handle_create_reminder(intent, config)


def test_handle_create_reminder_without_an_interval(config: AppConfig) -> None:
    intent = Intent(name="create_reminder", slots={"message": "drink water"})
    with pytest.raises(PlanningError):
        handle_create_reminder(intent, config)


def test_handle_cancel_reminder(config: AppConfig) -> None:
    intent = Intent(name="cancel_reminder", slots={"message": "water"})
    actions = handle_cancel_reminder(intent, config)
    assert actions[0].action_type is ActionType.CANCEL_REMINDER
    assert actions[0].parameters["message"] == "water"


def test_handle_list_reminders(config: AppConfig) -> None:
    actions = handle_list_reminders(Intent(name="list_reminders"), config)
    assert actions[0].action_type is ActionType.LIST_REMINDERS


def test_handle_acknowledge_reminder(config: AppConfig) -> None:
    actions = handle_acknowledge_reminder(Intent(name="acknowledge_reminder"), config)
    assert actions[0].action_type is ActionType.ACKNOWLEDGE_REMINDER


def test_reminder_intents_are_registered_on_the_default_planner(
    config: AppConfig,
) -> None:
    planner = RuleBasedPlanner(config)
    assert "create_reminder" in planner.supported_intents
    assert "cancel_reminder" in planner.supported_intents
    assert "list_reminders" in planner.supported_intents
    assert "acknowledge_reminder" in planner.supported_intents


def test_plan_reaches_the_reminder_handler(config: AppConfig) -> None:
    planner = RuleBasedPlanner(config)
    plan = planner.plan(
        Intent(name="create_reminder", slots={"message": "drink water", "interval": "hour"})
    )
    assert plan.actions[0].action_type is ActionType.CREATE_REMINDER


# ---------------------------------------------------------------------------
# The assistant's polling loop: firing, nagging, acknowledging
# ---------------------------------------------------------------------------


@pytest.fixture
def assistant_with_reminders(config: AppConfig, speaker: RecordingSpeaker):
    """Builds a full assistant wired to a real (in-memory) reminder store."""

    def build(*utterances: str) -> tuple[Assistant, InMemoryReminderStore]:
        store = InMemoryReminderStore()
        context = ExecutionContext(config=config, speaker=speaker, reminders=store)
        assistant = Assistant(
            config,
            listener=ScriptedListener(*utterances),
            wake_word=TextWakeWordDetector(config.wake_word),
            parser=create_parser(config),
            planner=RuleBasedPlanner(config),
            engine=ExecutionEngine(
                Dispatcher()
                .register(ActionType.CREATE_REMINDER, reminder_actions.create_reminder)
                .register(
                    ActionType.ACKNOWLEDGE_REMINDER, reminder_actions.acknowledge_reminder
                ),
                context,
                confirmations=AutoApproveConfirmation(),
            ),
            speaker=speaker,
            feedback=TemplateFeedbackComposer(config),
            reminders=store,
        )
        return assistant, store

    return build


def test_a_due_reminder_is_spoken_on_the_next_tick(
    assistant_with_reminders, speaker: RecordingSpeaker
) -> None:
    assistant, store = assistant_with_reminders()
    store.create("drink water", interval_seconds=0.0, retry_seconds=900.0)

    assistant.run_once()  # silence, but _check_reminders runs first

    assert speaker.said == ["Time to drink water."]
    assert store.pending_acknowledgement()[0].message == "drink water"


def test_a_reminder_not_yet_due_stays_silent(
    assistant_with_reminders, speaker: RecordingSpeaker
) -> None:
    assistant, store = assistant_with_reminders()
    store.create("drink water", interval_seconds=3600.0, retry_seconds=900.0)

    assistant.run_once()

    assert speaker.said == []


def test_saying_yes_acknowledges_a_firing_reminder(
    assistant_with_reminders, speaker: RecordingSpeaker
) -> None:
    assistant, store = assistant_with_reminders("jarvis yes")
    store.create("drink water", interval_seconds=0.0, retry_seconds=900.0)

    # One tick: _check_reminders fires it (due immediately), then the queued
    # "jarvis yes" is heard and acknowledges it - both within run_once().
    assistant.run_once()

    assert speaker.said[0] == "Time to drink water."
    assert "Got it" in speaker.said[1]
    assert store.pending_acknowledgement() == ()


def test_a_cancelled_reminder_between_due_and_fire_speaks_nothing() -> None:
    """``due()`` and firing are two steps; a race in between must be silent."""
    from core.assistant import Assistant as _Assistant  # local import, no fixtures needed

    store = InMemoryReminderStore()
    reminder = store.create("drink water", interval_seconds=0.0, retry_seconds=900.0)
    store.cancel(reminder.id)  # gone before _fire_reminder runs

    class DummySpeaker:
        def __init__(self) -> None:
            self.said: list[str] = []

        def say(self, text: str) -> None:
            self.said.append(text)

        def shutdown(self) -> None: ...

    # _fire_reminder only needs self._reminders and self._speaker; exercise it
    # directly rather than building a whole assistant for one edge case.
    assistant = _Assistant.__new__(_Assistant)
    assistant._reminders = store
    assistant._speaker = DummySpeaker()
    assistant._fire_reminder(reminder.id)
    assert assistant._speaker.said == []
