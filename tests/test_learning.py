"""Tests for the Phase 6 learning layer: search/ask/remember
(:mod:`core.learning`), the planner's type-based fallback dispatch, the
Assistant's retry-after-learn loop, diagnostics and the dashboard-facing
API.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from core.assistant import Assistant
from core.config_service import ConfigService
from core.dispatcher import Dispatcher, ExecutionContext
from core.executor import AutoApproveConfirmation, ExecutionEngine
from core.feedback import TemplateFeedbackComposer
from core.learning import (
    LearningService,
    NullAsker,
    NullLearningRecorder,
    SpeakerAsker,
    _search_folder,
    _slug,
)
from core.memory import MemoryService
from core.models import Action, ActionResult, ActionType, Intent, IntentType
from core.parser import create_parser
from core.planner import RuleBasedPlanner
from speech.wakeword import TextWakeWordDetector
from tests.conftest import RecordingSpeaker, ScriptedListener
from utils.config import AppConfig


class ScriptedAsker:
    """Answers a fixed queue of questions, in order; records what was asked."""

    def __init__(self, *answers: str) -> None:
        self._queue = list(answers)
        self.questions: list[str] = []

    def ask(self, question: str) -> str:
        self.questions.append(question)
        return self._queue.pop(0) if self._queue else ""


@pytest.fixture
def config_service(config_dir: Path, workspace_root: Path) -> ConfigService:
    return ConfigService(
        db_path=workspace_root / "friday.db", config_dir=config_dir, root_dir=workspace_root
    )


@pytest.fixture
def memory(config_service: ConfigService) -> MemoryService:
    return MemoryService(config_service.connection)


def make_learning(
    config_service: ConfigService,
    memory: MemoryService,
    *answers: str,
    enabled: bool = True,
) -> tuple[LearningService, ScriptedAsker]:
    asker = ScriptedAsker(*answers)
    return LearningService(config_service, memory, asker=asker, enabled=enabled), asker


# ---------------------------------------------------------------------------
# Search helpers
# ---------------------------------------------------------------------------


def test_search_folder_finds_an_exact_match(tmp_path: Path) -> None:
    (tmp_path / "sys").mkdir()
    (tmp_path / "other").mkdir()

    found = _search_folder("sys", extra_roots=(tmp_path,), allowed_roots=())
    assert found == tmp_path / "sys"


def test_search_folder_respects_allowed_roots(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "sys").mkdir()

    found = _search_folder("sys", extra_roots=(outside,), allowed_roots=(allowed,))
    assert found is None


def test_search_folder_finds_nothing(tmp_path: Path) -> None:
    assert _search_folder("nope", extra_roots=(tmp_path,), allowed_roots=()) is None


def test_slug_normalizes_spoken_text() -> None:
    assert _slug("My VPS") == "my_vps"
    assert _slug("") == "item"


# ---------------------------------------------------------------------------
# LearningService.try_learn_target - Applications
# ---------------------------------------------------------------------------


def test_disabled_learning_never_searches_or_writes(
    config_service: ConfigService, memory: MemoryService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("core.learning._search_application", lambda spoken: "C:/notion.exe")
    learning, asker = make_learning(config_service, memory, enabled=False)

    assert learning.try_learn_target("notion") is None
    assert asker.questions == []
    assert "notion" not in config_service.config.applications


def test_empty_target_is_a_no_op(
    config_service: ConfigService, memory: MemoryService
) -> None:
    learning, _ = make_learning(config_service, memory)
    assert learning.try_learn_target("") is None


def test_learns_an_application_found_on_path(
    config_service: ConfigService, memory: MemoryService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "core.learning._search_application", lambda spoken: "C:/Notion/Notion.exe"
    )
    learning, asker = make_learning(config_service, memory, "yes")

    outcome = learning.try_learn_target("notion")

    assert outcome is not None
    assert outcome.kind == "application"
    assert outcome.key == "notion"
    assert "notion" in outcome.config.applications
    assert outcome.config.applications["notion"].executable == "C:/Notion/Notion.exe"
    assert any("notion" in q.lower() for q in asker.questions)

    facts = memory.list_facts(category="learned_application")
    assert facts and facts[0].key == "learning:application:notion"


def test_declining_the_found_application_learns_nothing(
    config_service: ConfigService, memory: MemoryService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("core.learning._search_application", lambda spoken: "C:/x.exe")
    learning, _ = make_learning(config_service, memory, "no")

    assert learning.try_learn_target("notion") is None
    assert "notion" not in config_service.config.applications


# ---------------------------------------------------------------------------
# LearningService.try_learn_target - Folders / Projects
# ---------------------------------------------------------------------------


def test_learns_a_found_folder_as_a_project(
    config_service: ConfigService, memory: MemoryService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("core.learning._search_application", lambda spoken: None)
    found = Path(config_service.db_path).parent / "notes_app"
    found.mkdir()
    monkeypatch.setattr("core.learning._search_folder", lambda *a, **k: found)
    learning, _ = make_learning(config_service, memory, "project")

    outcome = learning.try_learn_target("notes app")

    assert outcome is not None and outcome.kind == "project"
    assert outcome.config.projects[outcome.key].path == found


def test_learns_a_found_folder_as_a_plain_folder(
    config_service: ConfigService, memory: MemoryService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("core.learning._search_application", lambda spoken: None)
    found = Path(config_service.db_path).parent / "scratch"
    found.mkdir()
    monkeypatch.setattr("core.learning._search_folder", lambda *a, **k: found)
    learning, _ = make_learning(config_service, memory, "folder")

    outcome = learning.try_learn_target("scratch")

    assert outcome is not None and outcome.kind == "folder"
    assert outcome.config.folders[outcome.key].path == found


def test_declining_a_found_folder_learns_nothing(
    config_service: ConfigService, memory: MemoryService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("core.learning._search_application", lambda spoken: None)
    found = Path(config_service.db_path).parent / "scratch"
    found.mkdir()
    monkeypatch.setattr("core.learning._search_folder", lambda *a, **k: found)
    learning, _ = make_learning(config_service, memory, "never mind")

    assert learning.try_learn_target("scratch") is None


# ---------------------------------------------------------------------------
# LearningService.try_learn_target - nothing found at all
# ---------------------------------------------------------------------------


def test_nothing_found_asks_the_capability_menu_then_learns_a_website(
    config_service: ConfigService, memory: MemoryService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("core.learning._search_application", lambda spoken: None)
    monkeypatch.setattr("core.learning._search_folder", lambda *a, **k: None)
    learning, asker = make_learning(config_service, memory, "a website", "example.com")

    outcome = learning.try_learn_target("example")

    assert outcome is not None and outcome.kind == "website"
    assert outcome.config.websites["example"].url == "https://example.com"
    assert "application" in asker.questions[0] and "website" in asker.questions[0]


def test_nothing_found_and_unmatched_kind_learns_nothing(
    config_service: ConfigService, memory: MemoryService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("core.learning._search_application", lambda spoken: None)
    monkeypatch.setattr("core.learning._search_folder", lambda *a, **k: None)
    learning, _ = make_learning(config_service, memory, "never mind")

    assert learning.try_learn_target("mystery") is None


def test_nothing_found_learns_an_application_from_a_typed_path(
    config_service: ConfigService, memory: MemoryService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("core.learning._search_application", lambda spoken: None)
    monkeypatch.setattr("core.learning._search_folder", lambda *a, **k: None)
    learning, _ = make_learning(config_service, memory, "an application", "C:/Tools/x.exe")

    outcome = learning.try_learn_target("x tool")

    assert outcome is not None and outcome.kind == "application"
    assert outcome.config.applications[outcome.key].executable == "C:/Tools/x.exe"


def test_nothing_found_learns_a_folder_from_a_typed_path(
    config_service: ConfigService, memory: MemoryService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("core.learning._search_application", lambda spoken: None)
    monkeypatch.setattr("core.learning._search_folder", lambda *a, **k: None)
    real = Path(config_service.db_path).parent / "typed_folder"
    real.mkdir()
    learning, _ = make_learning(config_service, memory, "a folder", str(real))

    outcome = learning.try_learn_target("typed folder")

    assert outcome is not None and outcome.kind == "folder"
    assert outcome.config.folders[outcome.key].path == real


def test_a_typed_folder_path_outside_allowed_roots_is_rejected(
    config_service: ConfigService,
    memory: MemoryService,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    monkeypatch.setattr("core.learning._search_application", lambda spoken: None)
    monkeypatch.setattr("core.learning._search_folder", lambda *a, **k: None)
    outside = tmp_path_factory.mktemp("elsewhere")
    learning, _ = make_learning(config_service, memory, "a folder", str(outside))

    assert learning.try_learn_target("elsewhere") is None


# ---------------------------------------------------------------------------
# LearningService.try_learn_command - a phrase that matched nothing at all
# ---------------------------------------------------------------------------


def test_declines_to_learn_a_command(
    config_service: ConfigService, memory: MemoryService
) -> None:
    learning, _ = make_learning(config_service, memory, "no")
    assert learning.try_learn_command("order me a pizza") is None


def test_learns_a_command_for_an_already_known_application(
    config_service: ConfigService, memory: MemoryService
) -> None:
    # "vscode" is already configured by the shared commands.yaml fixture.
    learning, _ = make_learning(config_service, memory, "yes", "an application", "vscode")

    outcome = learning.try_learn_command("make me a sandwich")

    assert outcome is not None and outcome.kind == "command"
    names = [d.name for d in outcome.config.intents]
    assert outcome.key in names
    learned = next(d for d in outcome.config.intents if d.name == outcome.key)
    assert learned.type is IntentType.OPEN_APPLICATION
    assert learned.defaults["target"] == "vscode"
    assert "make me a sandwich" in learned.patterns


def test_learned_command_resolves_through_the_rule_planner(
    config_service: ConfigService, memory: MemoryService
) -> None:
    learning, _ = make_learning(config_service, memory, "yes", "an application", "vscode")
    outcome = learning.try_learn_command("make me a sandwich")
    assert outcome is not None

    parser = create_parser(outcome.config)
    planner = RuleBasedPlanner(outcome.config)

    intent = parser.parse("make me a sandwich")
    assert intent.type is IntentType.OPEN_APPLICATION
    plan = planner.plan(intent)
    assert plan.actions and plan.actions[0].action_type is ActionType.OPEN_APPLICATION
    assert plan.actions[0].parameters["application"] == "vscode"


def test_learns_a_command_that_also_learns_its_target(
    config_service: ConfigService, memory: MemoryService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "core.learning._search_application", lambda spoken: "C:/Notion/Notion.exe"
    )
    learning, _ = make_learning(
        config_service, memory, "yes", "an application", "notion", "yes"
    )

    outcome = learning.try_learn_command("make me a sandwich")

    assert outcome is not None
    assert "notion" in outcome.config.applications


# ---------------------------------------------------------------------------
# Dashboard / diagnostics
# ---------------------------------------------------------------------------


def test_list_events_and_forget_event(
    config_service: ConfigService, memory: MemoryService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "core.learning._search_application", lambda spoken: "C:/Notion/Notion.exe"
    )
    learning, _ = make_learning(config_service, memory, "yes")
    learning.try_learn_target("notion")

    events = learning.list_events()
    assert len(events) == 1
    assert events[0].kind == "application" and events[0].key == "notion"

    assert learning.list_events(kind="website") == []

    assert learning.forget_event("application", "notion") is True
    assert learning.list_events() == []
    assert "notion" not in config_service.config.applications
    assert learning.forget_event("application", "notion") is False


def test_diagnostics_summary_counts_by_kind(
    config_service: ConfigService, memory: MemoryService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "core.learning._search_application", lambda spoken: "C:/Notion/Notion.exe"
    )
    learning, _ = make_learning(config_service, memory, "yes")
    learning.try_learn_target("notion")

    summary = learning.diagnostics_summary()
    assert summary["enabled"] is True
    assert summary["counts"]["application"] == 1
    assert summary["counts"]["website"] == 0
    assert summary["total"] == 1


# ---------------------------------------------------------------------------
# NullLearningRecorder / SpeakerAsker / protocol conformance
# ---------------------------------------------------------------------------


def test_null_learning_recorder_learns_nothing() -> None:
    recorder = NullLearningRecorder()
    assert recorder.try_learn_target("x") is None
    assert recorder.try_learn_command("y") is None


def test_null_asker_answers_nothing() -> None:
    assert NullAsker().ask("anything?") == ""


def test_speaker_asker_says_then_listens() -> None:
    speaker = RecordingSpeaker()
    listener = ScriptedListener("yes please")
    asker = SpeakerAsker(speaker, listener)

    answer = asker.ask("Should I remember this?")

    assert speaker.said == ["Should I remember this?"]
    assert answer == "yes please"


def test_speaker_asker_answers_nothing_when_the_listener_closes() -> None:
    """A closed input stream (end of piped stdin, a dropped mic) must not
    propagate out of ``handle_command`` - see the regression this guards:
    a one-shot ``--command`` run used to crash instead of declining."""
    from core.models import ListenerClosedError

    class ClosedListener:
        def listen(self):
            raise ListenerClosedError("End of input")

    asker = SpeakerAsker(RecordingSpeaker(), ClosedListener())
    assert asker.ask("Still there?") == ""


def test_learning_service_is_a_learning_recorder(
    config_service: ConfigService, memory: MemoryService
) -> None:
    from core.learning import LearningRecorder

    learning, _ = make_learning(config_service, memory)
    assert isinstance(learning, LearningRecorder)


# ---------------------------------------------------------------------------
# RuleBasedPlanner - type based fallback dispatch
# ---------------------------------------------------------------------------


def test_planner_falls_back_to_type_when_name_has_no_handler(config: AppConfig) -> None:
    planner = RuleBasedPlanner(config)
    intent = Intent(
        name="learned_launch_vscode",
        slots={"target": "vscode"},
        transcript="launch vscode",
        type=IntentType.OPEN_APPLICATION,
    )

    plan = planner.plan(intent)

    assert plan.actions
    assert plan.actions[0].action_type is ActionType.OPEN_APPLICATION
    assert plan.actions[0].parameters["application"] == "vscode"


def test_planner_still_prefers_a_name_match_over_type(config: AppConfig) -> None:
    """A named handler always wins - the type fallback only fires when
    nothing was registered under the intent's own name."""
    planner = RuleBasedPlanner(config)
    calls: list[str] = []
    planner.register("open_application", lambda intent, cfg: calls.append("named") or [])

    intent = Intent(name="open_application", type=IntentType.OPEN_APPLICATION)
    planner.plan(intent)

    assert calls == ["named"]


def test_planner_returns_empty_plan_for_a_type_with_no_matching_handler(
    config: AppConfig,
) -> None:
    planner = RuleBasedPlanner(config)
    intent = Intent(name="mystery", type=IntentType.RUN_COMMAND)
    assert not planner.plan(intent)


# ---------------------------------------------------------------------------
# Assistant integration - retry after learn, in the same turn
# ---------------------------------------------------------------------------


class RecordingDispatcher(Dispatcher):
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


def _build_assistant(
    config: AppConfig,
    speaker: RecordingSpeaker,
    *utterances: str,
    learning=None,
) -> tuple[Assistant, RecordingDispatcher]:
    dispatcher = RecordingDispatcher(speaker)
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
        learning=learning,
    )
    return assistant, dispatcher


def test_unresolved_target_is_learned_and_the_command_retried(
    config_service: ConfigService,
    memory: MemoryService,
    speaker: RecordingSpeaker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "core.learning._search_application", lambda spoken: "C:/Notion/Notion.exe"
    )
    learning, _ = make_learning(config_service, memory, "yes")
    assistant, dispatcher = _build_assistant(
        config_service.config, speaker, learning=learning
    )

    turn = assistant.handle_command("open notion")

    assert turn.report.succeeded
    assert (
        dispatcher.calls and dispatcher.calls[0].action_type is ActionType.OPEN_APPLICATION
    )
    assert any("remember" in line.lower() for line in speaker.said)


def test_unresolved_target_declined_falls_back_to_the_plain_reply(
    config_service: ConfigService,
    memory: MemoryService,
    speaker: RecordingSpeaker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("core.learning._search_application", lambda spoken: None)
    monkeypatch.setattr("core.learning._search_folder", lambda *a, **k: None)
    learning, _ = make_learning(config_service, memory, "never mind")
    assistant, dispatcher = _build_assistant(
        config_service.config, speaker, learning=learning
    )

    turn = assistant.handle_command("open notion")

    assert not turn.plan
    assert dispatcher.calls == []
    assert "notion" in speaker.last.lower()


def test_unknown_phrase_is_learned_as_a_command_and_retried(
    config_service: ConfigService,
    memory: MemoryService,
    speaker: RecordingSpeaker,
) -> None:
    learning, _ = make_learning(config_service, memory, "yes", "an application", "vscode")
    assistant, dispatcher = _build_assistant(
        config_service.config, speaker, learning=learning
    )

    turn = assistant.handle_command("make me a sandwich")

    assert turn.report.succeeded
    assert (
        dispatcher.calls and dispatcher.calls[0].action_type is ActionType.OPEN_APPLICATION
    )
    assert dispatcher.calls[0].parameters["application"] == "vscode"


def test_a_closed_listener_declines_instead_of_crashing_the_turn(
    config_service: ConfigService, memory: MemoryService, speaker: RecordingSpeaker
) -> None:
    """Regression test: a one-shot ``--command`` run with no more piped
    stdin used to raise ``ListenerClosedError`` out of ``handle_command``
    instead of declining gracefully - see ``SpeakerAsker.ask``."""
    from core.models import ListenerClosedError

    class ClosedListener:
        def listen(self):
            raise ListenerClosedError("End of input")

    learning = LearningService(
        config_service, memory, asker=SpeakerAsker(speaker, ClosedListener())
    )
    assistant, dispatcher = _build_assistant(
        config_service.config, speaker, learning=learning
    )

    turn = assistant.handle_command("order me a pizza")

    assert not turn.plan
    assert dispatcher.calls == []


def test_no_learning_layer_behaves_exactly_as_before_phase_6(
    config: AppConfig, speaker: RecordingSpeaker
) -> None:
    assistant, dispatcher = _build_assistant(config, speaker, learning=None)

    turn = assistant.handle_command("open notarealthing")

    assert not turn.plan
    assert dispatcher.calls == []


# ---------------------------------------------------------------------------
# main.py wiring
# ---------------------------------------------------------------------------


def test_build_assistant_wires_learning_when_config_service_and_memory_given(
    config_service: ConfigService, memory: MemoryService
) -> None:
    from main import build_assistant

    assistant = build_assistant(
        config_service.config,
        console=True,
        quiet=True,
        memory=memory,
        config_service=config_service,
    )
    assert not isinstance(assistant._learning, NullLearningRecorder)


def test_build_assistant_defaults_to_no_learning_layer(config: AppConfig) -> None:
    from main import build_assistant

    assistant = build_assistant(config, console=True, quiet=True)
    assert isinstance(assistant._learning, NullLearningRecorder)
