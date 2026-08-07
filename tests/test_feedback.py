"""Tests for centralised spoken feedback.

The contract under test: **every** command ends with exactly one spoken line,
chosen in one place, and no action handler ever speaks.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from core.assistant import Assistant
from core.dispatcher import Dispatcher, ExecutionContext
from core.executor import AutoApproveConfirmation, ExecutionEngine
from core.feedback import (
    FeedbackComposer,
    NullFeedbackComposer,
    TemplateFeedbackComposer,
    TurnOutcome,
)
from core.models import (
    Action,
    ActionResult,
    ActionType,
    ExecutionReport,
    Intent,
    IntentType,
    Plan,
)
from core.parser import create_parser
from core.planner import RuleBasedPlanner
from speech.wakeword import TextWakeWordDetector
from tests.conftest import RecordingSpeaker, ScriptedListener
from utils.config import AppConfig, load_config, project_root


@pytest.fixture
def shipped(realistic_config: AppConfig) -> AppConfig:
    """The shipped configuration, re-rooted at a temporary projects tree."""
    return realistic_config


def build(
    config: AppConfig,
    speaker: RecordingSpeaker,
    *,
    fail: ActionType | bool = False,
    handler: Any = None,
) -> Assistant:
    """A real assistant whose handlers record instead of touching the OS.

    Args:
        fail: ``True`` to fail every action, or one ``ActionType`` to fail.
    """

    def default_handler(action: Action, context: ExecutionContext) -> ActionResult:
        if fail is True or action.action_type is fail:
            return ActionResult.fail(action, "the device was busy")
        if action.action_type is ActionType.SPEAK:
            context.speaker.say(action.require_str("text"))
            return ActionResult.ok(action)
        return ActionResult.ok(action, f"did {action.action_type}")

    dispatcher = Dispatcher()
    for action_type in ActionType:
        dispatcher.register(action_type, handler or default_handler)

    return Assistant(
        config,
        listener=ScriptedListener(),
        wake_word=TextWakeWordDetector(config.wake_word),
        parser=create_parser(config),
        planner=RuleBasedPlanner(config),
        engine=ExecutionEngine(
            dispatcher,
            ExecutionContext(config=config, speaker=speaker),
            confirmations=AutoApproveConfirmation(),
        ),
        speaker=speaker,
        feedback=TemplateFeedbackComposer(config),
    )


# ---------------------------------------------------------------------------
# Success - the specification's examples, end to end
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("open youtube", "YouTube has been opened."),
        ("open browser in youtube", "YouTube has been opened."),
        ("go to github", "GitHub has been opened."),
        ("open vs code", "VS Code has been opened."),
        ("open chrome", "Chrome has been opened."),
        ("open downloads", "Downloads folder has been opened."),
        ("open documents", "Documents folder has been opened."),
        ("open frontend", "Frontend project has been opened."),
        ("open sys", "Start Your Story project has been opened."),
        ("open sys in cmd", "Start Your Story project has been opened in Command Prompt."),
        ("start frontend workspace", "Frontend workspace is ready."),
        ("open terminal", "Terminal is open."),
    ],
)
def test_success_is_spoken(
    shipped: AppConfig, speaker: RecordingSpeaker, command: str, expected: str
) -> None:
    build(shipped, speaker).handle_command(command)
    assert speaker.said == [expected]


def test_a_workspace_group_speaks_once(
    shipped: AppConfig, speaker: RecordingSpeaker
) -> None:
    """Two projects, seven steps each - and one sentence at the end."""
    build(shipped, speaker).handle_command("start work")

    # "Starting your work environment." is leading narration from the group.
    assert speaker.said == [
        "Starting your work environment.",
        "Everything is up. Have a good session.",
    ]


def test_every_command_says_something(
    shipped: AppConfig, speaker: RecordingSpeaker
) -> None:
    """The headline requirement: no command executes silently."""
    commands = [
        "open youtube",
        "open chrome",
        "open downloads",
        "open frontend",
        "start frontend workspace",
        "open terminal",
        "git status",
        "system status",
        "diagnostics",
        "run tests",
    ]
    assistant = build(shipped, speaker)

    for command in commands:
        speaker.said.clear()
        assistant.handle_command(command)
        assert speaker.said, f"{command!r} produced no spoken feedback"
        assert speaker.said[-1].endswith((".", "!", "?")), (
            f"{command!r} ended with {speaker.said[-1]!r}"
        )


def test_most_commands_speak_exactly_once(
    shipped: AppConfig, speaker: RecordingSpeaker
) -> None:
    """Only commands with deliberate leading narration say more than one line."""
    assistant = build(shipped, speaker)

    for command in ("open youtube", "open downloads", "git status", "system status"):
        speaker.said.clear()
        assistant.handle_command(command)
        assert len(speaker.said) == 1, f"{command!r} spoke {speaker.said}"


def test_slow_commands_narrate_then_report(
    shipped: AppConfig, speaker: RecordingSpeaker
) -> None:
    """Tests take a while, so they announce themselves before reporting."""
    build(shipped, speaker).handle_command("run tests")

    assert len(speaker.said) == 2
    assert speaker.said[0].startswith("Running tests")
    assert speaker.said[-1] == "Tests completed successfully."


# ---------------------------------------------------------------------------
# Handlers that know better keep their message
# ---------------------------------------------------------------------------


def test_a_handler_message_is_reused(shipped: AppConfig, speaker: RecordingSpeaker) -> None:
    """ "If an action already returns a meaningful success message, reuse it."""

    def handler(action: Action, context: ExecutionContext) -> ActionResult:
        return ActionResult.ok(
            action, "log line", spoken="backend is clean on branch main."
        )

    build(shipped, speaker, handler=handler).handle_command("git status")

    assert speaker.said == ["backend is clean on branch main."]


def test_a_handler_failure_message_is_reused(
    shipped: AppConfig, speaker: RecordingSpeaker
) -> None:
    def handler(action: Action, context: ExecutionContext) -> ActionResult:
        return ActionResult.fail(action, "log line", spoken="Tests failed. 3 failed.")

    build(shipped, speaker, handler=handler).handle_command("run tests")

    assert speaker.said == ["Tests failed. 3 failed."]


def test_a_plain_message_is_not_spoken(
    shipped: AppConfig, speaker: RecordingSpeaker
) -> None:
    """``message`` is for logs; only ``spoken`` reaches the user."""

    def handler(action: Action, context: ExecutionContext) -> ActionResult:
        return ActionResult.ok(action, "Opened Downloads.")

    build(shipped, speaker, handler=handler).handle_command("open downloads")

    assert speaker.said == ["Downloads folder has been opened."]


# ---------------------------------------------------------------------------
# Failure
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("open youtube", "Sorry, I couldn't open YouTube."),
        ("open vs code", "Sorry, I couldn't open VS Code."),
        ("open downloads", "Sorry, I couldn't open the Downloads folder."),
        ("open frontend", "Sorry, I couldn't open the Frontend project."),
        ("start frontend workspace", "Sorry, I couldn't start the Frontend workspace."),
        ("open terminal", "Sorry, I couldn't open a terminal."),
    ],
)
def test_failure_is_spoken_kindly(
    shipped: AppConfig, speaker: RecordingSpeaker, command: str, expected: str
) -> None:
    build(shipped, speaker, fail=True).handle_command(command)
    assert speaker.said == [expected]


def test_failure_wording_is_never_robotic(
    shipped: AppConfig, speaker: RecordingSpeaker
) -> None:
    assistant = build(shipped, speaker, fail=True)

    for command in ("open youtube", "open downloads", "git status", "system status"):
        speaker.said.clear()
        assistant.handle_command(command)
        spoken = speaker.said[-1]
        assert spoken.startswith("Sorry")
        assert "Execution failed" not in spoken
        assert "ActionResult" not in spoken


def test_one_failed_step_produces_one_apology(
    shipped: AppConfig, speaker: RecordingSpeaker
) -> None:
    """A seven step plan must not apologise seven times."""
    build(shipped, speaker, fail=True).handle_command("start frontend workspace")
    assert speaker.said == ["Sorry, I couldn't start the Frontend workspace."]


def test_a_failure_late_in_a_plan_is_reported(
    shipped: AppConfig, speaker: RecordingSpeaker
) -> None:
    build(shipped, speaker, fail=ActionType.OPEN_TERMINAL).handle_command(
        "start frontend workspace"
    )
    assert speaker.said == ["Sorry, I couldn't start the Frontend workspace."]


# ---------------------------------------------------------------------------
# Unknown and unresolvable commands
# ---------------------------------------------------------------------------


def test_unknown_target(shipped: AppConfig, speaker: RecordingSpeaker) -> None:
    """The specification's example."""
    build(shipped, speaker).handle_command("open quantum computer")
    assert speaker.said == ["Sorry, I don't know how to open quantum computer yet."]


def test_unknown_command(shipped: AppConfig, speaker: RecordingSpeaker) -> None:
    build(shipped, speaker).handle_command("order me a pizza")
    assert speaker.said == ["Sorry, I don't know how to order me a pizza yet."]


def test_an_invalid_project_is_explained(
    shipped: AppConfig, speaker: RecordingSpeaker
) -> None:
    """Planning errors are already human sentences, so they are kept."""
    build(shipped, speaker).handle_command("start mainframe workspace")

    spoken = speaker.said[-1]
    assert "mainframe" in spoken
    assert spoken.endswith(".")


def test_a_missing_test_command_is_explained(
    shipped: AppConfig, speaker: RecordingSpeaker
) -> None:
    without_tests = replace(
        shipped,
        projects={
            **shipped.projects,
            "frontend": replace(shipped.projects["frontend"], test_command=None),
        },
    )
    build(without_tests, speaker).handle_command("run tests for frontend")
    assert "test command" in speaker.said[-1].lower()


# ---------------------------------------------------------------------------
# Conversational plans answer themselves
# ---------------------------------------------------------------------------


def test_a_greeting_is_not_followed_by_done(
    shipped: AppConfig, speaker: RecordingSpeaker
) -> None:
    build(shipped, speaker).handle_command("hello")
    assert speaker.said == ["Yes?"]


def test_a_history_question_is_not_followed_by_done(
    shipped: AppConfig, speaker: RecordingSpeaker
) -> None:
    build(shipped, speaker).handle_command("what did i just run")
    assert len(speaker.said) == 1
    assert "Done." not in speaker.said


def test_a_conversational_plan_still_reports_failure(
    shipped: AppConfig, speaker: RecordingSpeaker
) -> None:
    build(shipped, speaker, fail=True).handle_command("hello")
    assert speaker.said == ["Sorry, that didn't work."]


# ---------------------------------------------------------------------------
# Handlers must not speak
# ---------------------------------------------------------------------------


def test_no_handler_calls_the_speaker() -> None:
    """A grep-level guard: only the speak action may touch the speaker."""
    actions = project_root() / "actions"
    offenders = [
        path.name
        for path in actions.glob("*.py")
        if path.name != "speech.py" and "speaker.say" in path.read_text(encoding="utf-8")
    ]
    assert offenders == [], f"these handlers speak directly: {offenders}"


def test_the_execution_engine_does_not_speak() -> None:
    source = (project_root() / "core" / "executor.py").read_text(encoding="utf-8")
    # The only permitted use is asking for confirmation before something
    # destructive, which is a question rather than feedback.
    speaking = [
        line.strip()
        for line in source.splitlines()
        if "speaker.say" in line and "Should I" not in line
    ]
    assert speaking == []


# ---------------------------------------------------------------------------
# The composer in isolation
# ---------------------------------------------------------------------------


def outcome(
    config: AppConfig,
    *,
    intent: Intent,
    actions: tuple[Action, ...] = (),
    results: tuple[ActionResult, ...] = (),
    plan_success: str = "",
    plan_failure: str = "",
    reason: str = "",
    understood: bool = True,
    command: str = "do something",
) -> TurnOutcome:
    plan = Plan.of(
        actions or [Action(ActionType.OPEN_BROWSER, {"url": "x"}, "open")],
        intent=intent.name,
        spoken_success=plan_success,
        spoken_failure=plan_failure,
    )
    return TurnOutcome(
        command=command,
        intent=intent,
        plan=plan,
        report=ExecutionReport(results=results),
        reason=reason,
        understood=understood,
    )


def ok_result(spoken: str = "") -> ActionResult:
    action = Action(ActionType.OPEN_BROWSER, {"url": "x"}, "open")
    return ActionResult.ok(action, "log", spoken=spoken)


def failed_result(spoken: str = "") -> ActionResult:
    action = Action(ActionType.OPEN_BROWSER, {"url": "x"}, "open")
    return ActionResult.fail(action, "log", spoken=spoken)


def test_null_composer_is_silent(shipped: AppConfig) -> None:
    assert isinstance(NullFeedbackComposer(), FeedbackComposer)
    intent = Intent(name="open_website", type=IntentType.OPEN_WEBSITE)
    assert NullFeedbackComposer().compose(outcome(shipped, intent=intent)) == ""


def test_precedence_result_beats_plan(shipped: AppConfig) -> None:
    intent = Intent(name="open_website", type=IntentType.OPEN_WEBSITE)
    composed = TemplateFeedbackComposer(shipped).compose(
        outcome(
            shipped,
            intent=intent,
            results=(ok_result("from the handler"),),
            plan_success="from the plan",
        )
    )
    assert composed == "from the handler"


def test_precedence_plan_beats_template(shipped: AppConfig) -> None:
    intent = Intent(
        name="open_website", type=IntentType.OPEN_WEBSITE, slots={"target": "youtube"}
    )
    composed = TemplateFeedbackComposer(shipped).compose(
        outcome(
            shipped, intent=intent, results=(ok_result(),), plan_success="from the plan"
        )
    )
    assert composed == "from the plan"


def test_precedence_falls_through_to_the_template(shipped: AppConfig) -> None:
    intent = Intent(
        name="open_website", type=IntentType.OPEN_WEBSITE, slots={"target": "youtube"}
    )
    composed = TemplateFeedbackComposer(shipped).compose(
        outcome(shipped, intent=intent, results=(ok_result(),))
    )
    assert composed == "YouTube has been opened."


def test_an_intent_name_template_beats_its_type(shipped: AppConfig) -> None:
    intent = Intent(name="open_terminal", type=IntentType.RUN_COMMAND)
    composed = TemplateFeedbackComposer(shipped).compose(
        outcome(shipped, intent=intent, results=(ok_result(),))
    )
    assert composed == "Terminal is open."


def test_an_unmatched_intent_gets_the_generic_default(shipped: AppConfig) -> None:
    intent = Intent(name="something_new", type=IntentType.UNKNOWN)
    composed = TemplateFeedbackComposer(shipped).compose(
        outcome(shipped, intent=intent, results=(ok_result(),))
    )
    assert composed == "Done."


def test_failure_precedence(shipped: AppConfig) -> None:
    intent = Intent(
        name="open_website", type=IntentType.OPEN_WEBSITE, slots={"target": "youtube"}
    )
    composer = TemplateFeedbackComposer(shipped)

    from_handler = composer.compose(
        outcome(shipped, intent=intent, results=(failed_result("handler says no"),))
    )
    from_plan = composer.compose(
        outcome(
            shipped,
            intent=intent,
            results=(failed_result(),),
            plan_failure="plan says no",
        )
    )
    from_template = composer.compose(
        outcome(shipped, intent=intent, results=(failed_result(),))
    )

    assert from_handler == "handler says no"
    assert from_plan == "plan says no"
    assert from_template == "Sorry, I couldn't open YouTube."


def test_display_names_are_used(shipped: AppConfig) -> None:
    """ "vscode" is a config key; "VS Code" is what a person says."""
    intent = Intent(
        name="open_application",
        type=IntentType.OPEN_APPLICATION,
        slots={"target": "vscode"},
    )
    composed = TemplateFeedbackComposer(shipped).compose(
        outcome(shipped, intent=intent, results=(ok_result(),))
    )
    assert composed == "VS Code has been opened."


def test_an_unconfigured_target_falls_back_to_what_was_said(
    shipped: AppConfig,
) -> None:
    intent = Intent(
        name="open_website",
        type=IntentType.OPEN_WEBSITE,
        slots={"target": "example.com", "spoken": "example.com"},
    )
    composed = TemplateFeedbackComposer(shipped).compose(
        outcome(shipped, intent=intent, results=(ok_result(),))
    )
    assert composed == "example.com has been opened."


def test_feedback_can_be_switched_off(shipped: AppConfig) -> None:
    muted = replace(shipped, feedback=replace(shipped.feedback, enabled=False))
    intent = Intent(name="open_website", type=IntentType.OPEN_WEBSITE)

    assert TemplateFeedbackComposer(muted).compose(outcome(muted, intent=intent)) == ""


def test_a_broken_template_does_not_silence_the_assistant(shipped: AppConfig) -> None:
    """A typo in configuration must degrade, not mute."""
    broken = replace(
        shipped,
        feedback=replace(shipped.feedback, success={"open_website": "{nonsense}"}),
    )
    intent = Intent(name="open_website", type=IntentType.OPEN_WEBSITE)

    composed = TemplateFeedbackComposer(broken).compose(
        outcome(broken, intent=intent, results=(ok_result(),))
    )

    assert composed  # something was said
    assert "{nonsense}" not in composed


def test_templates_are_configurable(config_dir: Path, workspace_root: Path) -> None:
    settings = (config_dir / "settings.yaml").read_text(encoding="utf-8")
    (config_dir / "settings.yaml").write_text(
        settings + '\nfeedback:\n  success:\n    open_folder: "Opened {target}, boss."\n',
        encoding="utf-8",
    )
    custom = load_config(config_dir, root_dir=workspace_root)
    intent = Intent(
        name="open_folder", type=IntentType.OPEN_FOLDER, slots={"target": "downloads"}
    )

    composed = TemplateFeedbackComposer(custom).compose(
        outcome(custom, intent=intent, results=(ok_result(),))
    )

    assert composed == "Opened Downloads, boss."


def test_unknown_template_uses_the_command(shipped: AppConfig) -> None:
    intent = Intent.unknown("open quantum computer")
    composed = TemplateFeedbackComposer(shipped).compose(
        outcome(
            shipped,
            intent=intent,
            command="open quantum computer",
            understood=False,
        )
    )
    assert composed == "Sorry, I don't know how to open quantum computer yet."


def test_speech_still_goes_through_the_configured_speaker(
    shipped: AppConfig, speaker: RecordingSpeaker
) -> None:
    """Barge-in wraps the speaker, so feedback must not bypass it."""
    build(shipped, speaker).handle_command("open youtube")
    assert speaker.said == ["YouTube has been opened."]
    assert speaker.stops == 0
