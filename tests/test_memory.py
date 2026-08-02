"""Tests for the Phase 5 memory layer: repositories, ``MemoryService`` and
``ContextService``.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from actions.memory import forget_note, remember_note
from actions.memory import list_notes as list_notes_action
from core.dispatcher import ExecutionContext
from core.history import HistoryEntry, InMemoryCommandHistory
from core.memory import ContextService, MemoryRecorder, MemoryService, NullMemoryRecorder
from core.models import Action, ActionType, Intent, ParameterError, PlanningError
from core.planner import (
    RuleBasedPlanner,
    handle_forget_note,
    handle_list_notes,
    handle_remember_note,
)
from core.reminders import InMemoryReminderStore
from db.connection import connect
from db.repositories import (
    ConversationRepository,
    MemoryRepository,
    NoteRepository,
    PreferenceRepository,
    RecentContextRepository,
)
from utils.config import AppConfig

MOMENT = datetime(2026, 8, 1, 9, 0, tzinfo=UTC)


@pytest.fixture
def conn(tmp_path: Path) -> sqlite3.Connection:
    return connect(tmp_path / "test.db")


@pytest.fixture
def memory(conn: sqlite3.Connection) -> MemoryService:
    return MemoryService(conn)


# ---------------------------------------------------------------------------
# Repositories
# ---------------------------------------------------------------------------


def test_conversation_repository_recent_and_search(conn: sqlite3.Connection) -> None:
    repo = ConversationRepository(conn)
    repo.append(
        {"time": "2026-08-01T09:00:00+00:00", "transcript": "open vscode", "response": "ok"}
    )
    repo.append(
        {
            "time": "2026-08-01T09:01:00+00:00",
            "transcript": "git status",
            "response": "clean",
        }
    )

    assert [r["transcript"] for r in repo.recent()] == ["git status", "open vscode"]
    assert [r["transcript"] for r in repo.search("vscode")] == ["open vscode"]
    assert repo.count() == 2


def test_conversation_repository_between(conn: sqlite3.Connection) -> None:
    repo = ConversationRepository(conn)
    repo.append(
        {"time": "2026-08-01T09:00:00+00:00", "transcript": "today", "response": ""}
    )
    repo.append(
        {"time": "2026-07-31T09:00:00+00:00", "transcript": "yesterday", "response": ""}
    )

    rows = repo.between("2026-08-01T00:00:00+00:00", "2026-08-02T00:00:00+00:00")
    assert [r["transcript"] for r in rows] == ["today"]


def test_note_repository_crud(conn: sqlite3.Connection) -> None:
    repo = NoteRepository(conn)
    note_id = repo.create("my VPS IP is 1.2.3.4", now="2026-08-01T09:00:00+00:00")

    assert repo.get(note_id)["text"] == "my VPS IP is 1.2.3.4"
    assert repo.list(query="vps")[0]["id"] == note_id
    assert repo.list(query="nonexistent") == []

    assert repo.update(note_id, "updated", now="2026-08-01T09:05:00+00:00")
    assert repo.get(note_id)["text"] == "updated"
    assert not repo.update(999, "x", now="2026-08-01T09:05:00+00:00")

    assert repo.count() == 1
    assert repo.delete(note_id)
    assert repo.get(note_id) is None
    assert not repo.delete(note_id)


def test_preference_repository_upsert(conn: sqlite3.Connection) -> None:
    repo = PreferenceRepository(conn)
    assert repo.get("theme") is None

    repo.set("theme", "dark", now="2026-08-01T09:00:00+00:00")
    assert repo.get("theme") == "dark"
    repo.set("theme", "light", now="2026-08-01T09:05:00+00:00")
    assert repo.get("theme") == "light"
    assert repo.all() == {"theme": "light"}

    assert repo.delete("theme")
    assert not repo.delete("theme")


def test_memory_repository_upsert_and_category_filter(conn: sqlite3.Connection) -> None:
    repo = MemoryRepository(conn)
    repo.set(
        "preferred_editor",
        "VS Code",
        category="preference",
        now="2026-08-01T09:00:00+00:00",
    )
    repo.set("vps_ip", "1.2.3.4", category="infra", now="2026-08-01T09:00:00+00:00")

    assert repo.get("preferred_editor")["value"] == "VS Code"
    assert len(repo.list()) == 2
    assert [r["key"] for r in repo.list(category="infra")] == ["vps_ip"]
    assert repo.count() == 2

    repo.set(
        "preferred_editor", "Vim", category="preference", now="2026-08-01T09:10:00+00:00"
    )
    assert repo.get("preferred_editor")["value"] == "Vim"
    assert repo.count() == 2  # updated, not duplicated

    assert repo.delete("vps_ip")
    assert repo.get("vps_ip") is None


def test_recent_context_repository(conn: sqlite3.Connection) -> None:
    repo = RecentContextRepository(conn)
    repo.touch("project", "backend", now="2026-08-01T09:00:00+00:00")
    repo.touch("project", "frontend", now="2026-08-01T09:01:00+00:00")
    repo.touch("project", "backend", now="2026-08-01T09:02:00+00:00")  # re-accessed, newer

    recent = repo.recent("project")
    assert [r["key"] for r in recent] == [
        "backend",
        "frontend",
    ]  # most recent access wins order

    between = repo.between(
        "project", "2026-08-01T00:00:00+00:00", "2026-08-02T00:00:00+00:00"
    )
    assert {r["key"] for r in between} == {"backend", "frontend"}


# ---------------------------------------------------------------------------
# MemoryService - conversations
# ---------------------------------------------------------------------------


def test_record_and_read_conversations(memory: MemoryService) -> None:
    memory.record_conversation(
        "open vscode", "VS Code has been opened.", intent="open_target"
    )
    memory.record_conversation("hello", "Yes?", intent="greeting", now=MOMENT)

    recent = memory.recent_conversations()
    assert recent[0]["transcript"] == "hello"
    assert len(recent) == 2


def test_record_conversation_ignores_blank_transcripts(memory: MemoryService) -> None:
    memory.record_conversation("   ", "should not be stored")
    assert memory.recent_conversations() == []


def test_disabled_memory_service_does_not_record(conn: sqlite3.Connection) -> None:
    memory = MemoryService(conn, enabled=False)
    memory.record_conversation("open vscode", "done")
    memory.record_context("project", "backend")

    assert memory.recent_conversations() == []
    assert memory.recent_by_kind("project") == []


def test_disabled_memory_service_still_reads(conn: sqlite3.Connection) -> None:
    MemoryService(conn).remember("a note")  # written while enabled
    disabled = MemoryService(conn, enabled=False)
    assert len(disabled.list_notes()) == 1


def test_conversations_on_a_given_day(memory: MemoryService) -> None:
    today = MOMENT
    yesterday = MOMENT - timedelta(days=1)
    memory.record_conversation("today's command", "ok", now=today)
    memory.record_conversation("yesterday's command", "ok", now=yesterday)

    assert [c["transcript"] for c in memory.conversations_on(today)] == ["today's command"]
    assert [c["transcript"] for c in memory.conversations_on(yesterday)] == [
        "yesterday's command"
    ]


def test_search_conversations(memory: MemoryService) -> None:
    memory.record_conversation("open vscode", "ok")
    memory.record_conversation("git status", "clean")
    assert [c["transcript"] for c in memory.search_conversations("git")] == ["git status"]


# ---------------------------------------------------------------------------
# MemoryService - notes
# ---------------------------------------------------------------------------


def test_remember_and_list_notes(memory: MemoryService) -> None:
    memory.remember("my VPS IP is 1.2.3.4")
    memory.remember("my preferred editor is VS Code")

    notes = memory.list_notes()
    assert len(notes) == 2
    assert memory.list_notes(query="vps")[0].text == "my VPS IP is 1.2.3.4"


def test_forget_matches_by_substring(memory: MemoryService) -> None:
    memory.remember("my VPS IP is 1.2.3.4")
    forgotten = memory.forget("vps")
    assert forgotten is not None and "VPS" in forgotten.text
    assert memory.list_notes() == []


def test_forget_falls_back_to_the_sole_note(memory: MemoryService) -> None:
    memory.remember("the only note")
    assert memory.forget("") is not None
    assert memory.list_notes() == []


def test_forget_with_no_match_and_several_notes(memory: MemoryService) -> None:
    memory.remember("first note")
    memory.remember("second note")
    assert memory.forget("nonexistent") is None
    assert memory.forget("") is None  # ambiguous - more than one note
    assert len(memory.list_notes()) == 2


def test_update_and_delete_note(memory: MemoryService) -> None:
    note = memory.remember("original")
    assert memory.update_note(note.id, "revised")
    assert memory.list_notes()[0].text == "revised"
    assert memory.delete_note(note.id)
    assert not memory.delete_note(note.id)


# ---------------------------------------------------------------------------
# MemoryService - preferences and facts
# ---------------------------------------------------------------------------


def test_preferences_round_trip(memory: MemoryService) -> None:
    assert memory.get_preference("theme") is None
    assert memory.get_preference("theme", "light") == "light"

    memory.set_preference("theme", "dark")
    assert memory.get_preference("theme") == "dark"
    assert memory.list_preferences() == {"theme": "dark"}

    assert memory.delete_preference("theme")
    assert memory.get_preference("theme") is None


def test_facts_round_trip(memory: MemoryService) -> None:
    memory.remember_fact("preferred_editor", "VS Code", category="preference")
    fact = memory.recall_fact("preferred_editor")
    assert fact is not None and fact.value == "VS Code" and fact.category == "preference"

    assert len(memory.list_facts()) == 1
    assert len(memory.list_facts(category="preference")) == 1
    assert memory.list_facts(category="other") == []

    assert memory.forget_fact("preferred_editor")
    assert memory.recall_fact("preferred_editor") is None


# ---------------------------------------------------------------------------
# MemoryService - recency and diagnostics
# ---------------------------------------------------------------------------


def test_record_context_and_recent_by_kind(memory: MemoryService) -> None:
    memory.record_context("project", "backend")
    memory.record_context("application", "vscode")

    assert [r["key"] for r in memory.recent_by_kind("project")] == ["backend"]
    assert [r["key"] for r in memory.recent_by_kind("application")] == ["vscode"]


def test_context_on_a_given_day(memory: MemoryService) -> None:
    memory.record_context("project", "backend", now=MOMENT)
    memory.record_context("project", "frontend", now=MOMENT - timedelta(days=1))

    assert memory.context_on("project", MOMENT) == ["backend"]
    assert memory.context_on("project", MOMENT - timedelta(days=1)) == ["frontend"]


def test_record_context_ignores_blank_keys(memory: MemoryService) -> None:
    memory.record_context("project", "  ")
    assert memory.recent_by_kind("project") == []


def test_diagnostics_summary(memory: MemoryService) -> None:
    memory.remember("a note")
    memory.remember_fact("k", "v")
    memory.record_conversation("hi", "hello")

    summary = memory.diagnostics_summary()
    assert summary["note_count"] == 1
    assert summary["memory_count"] == 1
    assert summary["conversation_count"] == 1
    assert summary["storage_bytes"] > 0
    assert summary["indexes_ok"] is True


# ---------------------------------------------------------------------------
# NullMemoryRecorder / MemoryRecorder protocol
# ---------------------------------------------------------------------------


def test_memory_service_satisfies_the_recorder_protocol(memory: MemoryService) -> None:
    assert isinstance(memory, MemoryRecorder)


def test_null_memory_recorder_is_a_safe_no_op() -> None:
    recorder = NullMemoryRecorder()
    recorder.record_conversation("hi", "hello")  # must not raise
    recorder.record_context("project", "backend")  # must not raise
    assert isinstance(recorder, MemoryRecorder)


# ---------------------------------------------------------------------------
# ContextService
# ---------------------------------------------------------------------------


def test_context_service_recent_commands_from_history(memory: MemoryService) -> None:
    history = InMemoryCommandHistory()
    history.record(HistoryEntry.create("open vscode", success=True))
    history.record(HistoryEntry.create("git status", success=True))

    ctx = ContextService(memory, history=history)
    assert ctx.recent_commands(5) == ["git status", "open vscode"]


def test_context_service_with_no_history_reader(memory: MemoryService) -> None:
    ctx = ContextService(memory)
    assert ctx.recent_commands() == []


def test_context_service_recent_projects_and_applications(memory: MemoryService) -> None:
    memory.record_context("project", "backend")
    memory.record_context("application", "vscode")

    ctx = ContextService(memory)
    assert ctx.recent_projects() == ["backend"]
    assert ctx.recent_applications() == ["vscode"]


def test_context_service_recent_reminders(memory: MemoryService) -> None:
    reminders = InMemoryReminderStore()
    reminders.create(
        "drink water", interval_seconds=3600.0, retry_seconds=900.0, now=MOMENT
    )

    ctx = ContextService(memory, reminders=reminders)
    assert "drink water" in ctx.recent_reminders()[0]


def test_context_service_recent_conversations(memory: MemoryService) -> None:
    memory.record_conversation("open vscode", "VS Code has been opened.")
    ctx = ContextService(memory)
    assert ctx.recent_conversations() == [("open vscode", "VS Code has been opened.")]


def test_build_context_summary_omits_empty_categories(memory: MemoryService) -> None:
    ctx = ContextService(memory)
    assert ctx.build_context_summary() == ""


def test_build_context_summary_includes_populated_categories(memory: MemoryService) -> None:
    memory.record_context("project", "backend")
    memory.record_conversation("open vscode", "done")

    ctx = ContextService(memory)
    summary = ctx.build_context_summary()
    assert "backend" in summary
    assert "open vscode" in summary


def test_build_context_summary_is_bounded(memory: MemoryService) -> None:
    for i in range(50):
        memory.record_conversation(f"command number {i}" * 5, "a fairly long response " * 5)

    ctx = ContextService(memory)
    summary = ctx.build_context_summary()
    assert len(summary) <= ContextService.MAX_SUMMARY_CHARS


# ---------------------------------------------------------------------------
# Action handlers (actions/memory.py)
# ---------------------------------------------------------------------------


def action(action_type: ActionType, **parameters: object) -> Action:
    return Action(action_type=action_type, parameters=parameters)


@pytest.fixture
def memory_context(config: AppConfig, speaker, memory: MemoryService) -> ExecutionContext:
    return ExecutionContext(config=config, speaker=speaker, memory=memory)


def test_remember_note_action(memory_context: ExecutionContext) -> None:
    result = remember_note(
        action(ActionType.REMEMBER_NOTE, text="my VPS IP is 1.2.3.4"), memory_context
    )
    assert result.success
    assert result.spoken_success == "Got it, I'll remember that."
    assert memory_context.memory.list_notes()[0].text == "my VPS IP is 1.2.3.4"


def test_remember_note_action_requires_text(memory_context: ExecutionContext) -> None:
    with pytest.raises(ParameterError):
        remember_note(action(ActionType.REMEMBER_NOTE), memory_context)


def test_forget_note_action(memory_context: ExecutionContext) -> None:
    memory_context.memory.remember("my VPS IP is 1.2.3.4")
    result = forget_note(action(ActionType.FORGET_NOTE, text="vps"), memory_context)
    assert result.success
    assert memory_context.memory.list_notes() == []


def test_forget_note_action_with_no_match(memory_context: ExecutionContext) -> None:
    result = forget_note(action(ActionType.FORGET_NOTE, text="nonexistent"), memory_context)
    assert not result.success
    assert "don't have a note" in result.spoken_failure


def test_list_notes_action_with_none(memory_context: ExecutionContext) -> None:
    result = list_notes_action(action(ActionType.LIST_NOTES), memory_context)
    assert result.success
    assert result.spoken_success == "I don't have anything remembered yet."


def test_list_notes_action_reads_them_all(memory_context: ExecutionContext) -> None:
    memory_context.memory.remember("my VPS IP is 1.2.3.4")
    result = list_notes_action(action(ActionType.LIST_NOTES), memory_context)
    assert "my VPS IP is 1.2.3.4" in result.spoken_success


def test_note_actions_fail_gracefully_with_no_memory_layer(
    config: AppConfig, speaker
) -> None:
    context = ExecutionContext(config=config, speaker=speaker)  # memory=None
    assert not remember_note(action(ActionType.REMEMBER_NOTE, text="x"), context).success
    assert not forget_note(action(ActionType.FORGET_NOTE, text="x"), context).success
    assert not list_notes_action(action(ActionType.LIST_NOTES), context).success


# ---------------------------------------------------------------------------
# Planner handlers
# ---------------------------------------------------------------------------


def test_handle_remember_note(config: AppConfig) -> None:
    intent = Intent(name="remember_note", slots={"text": "my VPS IP is 1.2.3.4"})
    actions = handle_remember_note(intent, config)
    assert actions[0].action_type is ActionType.REMEMBER_NOTE
    assert actions[0].parameters["text"] == "my VPS IP is 1.2.3.4"


def test_handle_remember_note_without_text(config: AppConfig) -> None:
    with pytest.raises(PlanningError):
        handle_remember_note(Intent(name="remember_note"), config)


def test_handle_forget_note(config: AppConfig) -> None:
    intent = Intent(name="forget_note", slots={"text": "vps"})
    actions = handle_forget_note(intent, config)
    assert actions[0].action_type is ActionType.FORGET_NOTE


def test_handle_forget_note_without_text(config: AppConfig) -> None:
    with pytest.raises(PlanningError):
        handle_forget_note(Intent(name="forget_note"), config)


def test_handle_list_notes(config: AppConfig) -> None:
    actions = handle_list_notes(Intent(name="list_notes"), config)
    assert actions[0].action_type is ActionType.LIST_NOTES


def test_note_intents_are_registered_on_the_default_planner(config: AppConfig) -> None:
    planner = RuleBasedPlanner(config)
    for name in ("remember_note", "forget_note", "list_notes"):
        assert name in planner.supported_intents


# ---------------------------------------------------------------------------
# Retrieval bound methods (memory-aware RuleBasedPlanner)
# ---------------------------------------------------------------------------


def test_activity_today_with_no_memory(config: AppConfig) -> None:
    planner = RuleBasedPlanner(config)  # no memory injected
    plan = planner.plan(Intent(name="activity_today"))
    assert "don't have any memory" in plan.actions[0].parameters["text"]


def test_activity_today_with_no_recorded_activity(
    config: AppConfig, memory: MemoryService
) -> None:
    planner = RuleBasedPlanner(config, memory=memory)
    plan = planner.plan(Intent(name="activity_today"))
    assert "don't have anything recorded" in plan.actions[0].parameters["text"]


def test_activity_today_reports_todays_commands(
    config: AppConfig, memory: MemoryService
) -> None:
    memory.record_conversation("open vscode", "done", intent="open_target")
    planner = RuleBasedPlanner(config, memory=memory)

    plan = planner.plan(Intent(name="activity_today"))

    assert "open vscode" in plan.actions[0].parameters["text"]


def test_activity_yesterday_is_a_separate_day(
    config: AppConfig, memory: MemoryService
) -> None:
    """``_handle_activity_yesterday`` reads real "now" internally, so this
    seeds data relative to the real clock rather than a fixed moment."""
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    memory.record_conversation("today's command", "ok", intent="open_target", now=now)
    memory.record_conversation(
        "yesterday's command", "ok", intent="open_target", now=now - timedelta(days=1)
    )
    planner = RuleBasedPlanner(config, memory=memory)

    today_plan = planner.plan(Intent(name="activity_today"))
    yesterday_plan = planner.plan(Intent(name="activity_yesterday"))

    assert "today's command" in today_plan.actions[0].parameters["text"]
    assert "yesterday's command" in yesterday_plan.actions[0].parameters["text"]
    assert "yesterday's command" not in today_plan.actions[0].parameters["text"]


def test_recent_projects_query_with_no_memory(config: AppConfig) -> None:
    planner = RuleBasedPlanner(config)
    plan = planner.plan(Intent(name="recent_projects_query", slots={"day": "today"}))
    assert "don't have any memory" in plan.actions[0].parameters["text"]


def test_recent_projects_query_with_nothing_opened(
    config: AppConfig, memory: MemoryService
) -> None:
    planner = RuleBasedPlanner(config, memory=memory)
    plan = planner.plan(Intent(name="recent_projects_query", slots={"day": "today"}))
    assert "don't see any project" in plan.actions[0].parameters["text"]


def test_recent_projects_query_reports_opened_projects(
    config: AppConfig, memory: MemoryService
) -> None:
    memory.record_context("project", "backend")
    planner = RuleBasedPlanner(config, memory=memory)

    plan = planner.plan(Intent(name="recent_projects_query", slots={"day": "today"}))

    assert "backend" in plan.actions[0].parameters["text"]


def test_recent_projects_query_yesterday_slot(
    config: AppConfig, memory: MemoryService
) -> None:
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    memory.record_context("project", "backend", now=now - timedelta(days=1))
    memory.record_context("project", "frontend", now=now)
    planner = RuleBasedPlanner(config, memory=memory)

    yesterday_plan = planner.plan(
        Intent(name="recent_projects_query", slots={"day": "yesterday"})
    )
    today_plan = planner.plan(Intent(name="recent_projects_query", slots={"day": "today"}))

    assert "backend" in yesterday_plan.actions[0].parameters["text"]
    assert "frontend" in today_plan.actions[0].parameters["text"]


# ---------------------------------------------------------------------------
# Assistant loop integration: conversations and recent_context are recorded
# automatically, with no per-command wiring.
# ---------------------------------------------------------------------------


def test_assistant_records_every_turn_as_a_conversation(
    config: AppConfig, memory: MemoryService
) -> None:
    from core.assistant import Assistant
    from core.dispatcher import Dispatcher, ExecutionContext
    from core.executor import AutoApproveConfirmation, ExecutionEngine
    from core.feedback import TemplateFeedbackComposer
    from core.parser import create_parser
    from speech.wakeword import TextWakeWordDetector
    from tests.conftest import RecordingSpeaker, ScriptedListener

    speaker = RecordingSpeaker()
    context = ExecutionContext(config=config, speaker=speaker, memory=memory)
    assistant = Assistant(
        config,
        listener=ScriptedListener(),
        wake_word=TextWakeWordDetector(config.wake_word),
        parser=create_parser(config),
        planner=RuleBasedPlanner(config, memory=memory),
        engine=ExecutionEngine(
            Dispatcher(), context, confirmations=AutoApproveConfirmation()
        ),
        speaker=speaker,
        feedback=TemplateFeedbackComposer(config),
        memory=memory,
    )

    assistant.handle_command("open downloads")

    recent = memory.recent_conversations()
    assert recent[0]["transcript"] == "open downloads"
    assert recent[0]["response"]  # the composed feedback was recorded too


def test_assistant_records_recent_project_context_on_success(
    config: AppConfig, memory: MemoryService
) -> None:
    from core.assistant import Assistant
    from core.dispatcher import ExecutionContext
    from core.executor import AutoApproveConfirmation, ExecutionEngine
    from core.feedback import TemplateFeedbackComposer
    from core.parser import create_parser
    from speech.wakeword import TextWakeWordDetector
    from tests.conftest import RecordingSpeaker, ScriptedListener
    from tests.test_assistant import RecordingDispatcher

    speaker = RecordingSpeaker()
    dispatcher = RecordingDispatcher(speaker)
    context = ExecutionContext(config=config, speaker=speaker, memory=memory)
    assistant = Assistant(
        config,
        listener=ScriptedListener(),
        wake_word=TextWakeWordDetector(config.wake_word),
        parser=create_parser(config),
        planner=RuleBasedPlanner(config, memory=memory),
        engine=ExecutionEngine(
            dispatcher, context, confirmations=AutoApproveConfirmation()
        ),
        speaker=speaker,
        feedback=TemplateFeedbackComposer(config),
        memory=memory,
    )

    assistant.handle_command("open backend")

    assert memory.recent_by_kind("project")[0]["key"] == "backend"


def test_assistant_does_not_record_context_for_a_failed_open(
    config: AppConfig, memory: MemoryService
) -> None:
    from core.assistant import Assistant
    from core.dispatcher import Dispatcher, ExecutionContext
    from core.executor import AutoApproveConfirmation, ExecutionEngine
    from core.feedback import TemplateFeedbackComposer
    from core.models import ActionResult, ActionType
    from core.parser import create_parser
    from speech.wakeword import TextWakeWordDetector
    from tests.conftest import RecordingSpeaker, ScriptedListener

    speaker = RecordingSpeaker()
    dispatcher = Dispatcher()
    for action_type in ActionType:
        dispatcher.register(action_type, lambda a, c: ActionResult.fail(a, "boom"))
    context = ExecutionContext(config=config, speaker=speaker, memory=memory)
    assistant = Assistant(
        config,
        listener=ScriptedListener(),
        wake_word=TextWakeWordDetector(config.wake_word),
        parser=create_parser(config),
        planner=RuleBasedPlanner(config, memory=memory),
        engine=ExecutionEngine(
            dispatcher, context, confirmations=AutoApproveConfirmation()
        ),
        speaker=speaker,
        feedback=TemplateFeedbackComposer(config),
        memory=memory,
    )

    assistant.handle_command("open backend")

    assert memory.recent_by_kind("project") == []


# ---------------------------------------------------------------------------
# LLM planner: bounded context injection
# ---------------------------------------------------------------------------


def test_llm_planner_includes_context_summary_in_the_prompt(
    config: AppConfig, memory: MemoryService
) -> None:
    from llm.planner import LLMPlanner

    memory.record_context("project", "backend")
    ctx = ContextService(memory)

    class StubClient:
        def __init__(self) -> None:
            self.prompts: list[str] = []

        def is_available(self) -> bool:
            return True

        def generate(self, system_prompt: str, user_prompt: str) -> str:
            self.prompts.append(user_prompt)
            return '{"actions": []}'

    client = StubClient()
    LLMPlanner(client, config, context=ctx).plan(Intent.unknown("do something novel"))

    assert "backend" in client.prompts[0]
    assert "Recent activity" in client.prompts[0]


def test_build_user_prompt_without_context_summary_omits_the_section(
    config: AppConfig,
) -> None:
    from llm.planner import build_user_prompt

    prompt = build_user_prompt(Intent.unknown("hi"), config)
    assert "Recent activity" not in prompt


def test_llm_planner_without_a_context_service_still_works(config: AppConfig) -> None:
    from llm.planner import LLMPlanner

    class StubClient:
        def is_available(self) -> bool:
            return True

        def generate(self, system_prompt: str, user_prompt: str) -> str:
            return '{"actions": []}'

    plan = LLMPlanner(StubClient(), config).plan(Intent.unknown("hi"))
    assert plan.source == "llm"
