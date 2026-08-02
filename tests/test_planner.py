"""Tests for the rule based planner.

The planner must be pure: given an intent and configuration it returns actions
and performs no I/O.  These tests therefore never mock a subprocess.
"""

from __future__ import annotations

import pytest

from core.models import ActionType, Intent, Plan, PlanningError
from core.parser import RuleBasedParser
from core.planner import FallbackPlanner, RuleBasedPlanner
from utils.config import AppConfig


def plan_for(parser: RuleBasedParser, planner: RuleBasedPlanner, utterance: str) -> Plan:
    return planner.plan(parser.parse(utterance))


def types_of(plan: Plan) -> list[ActionType]:
    return [action.action_type for action in plan]


def test_open_application(planner: RuleBasedPlanner) -> None:
    """Targets arrive already typed and resolved from the parser."""
    plan = planner.plan(Intent(name="open_application", slots={"target": "vscode"}))
    assert types_of(plan) == [ActionType.OPEN_APPLICATION]
    assert plan.actions[0].parameters["application"] == "vscode"


def test_open_folder(planner: RuleBasedPlanner, config: AppConfig) -> None:
    plan = planner.plan(Intent(name="open_folder", slots={"target": "downloads"}))
    assert types_of(plan) == [ActionType.OPEN_FOLDER]
    assert plan.actions[0].parameters["path"] == str(config.folders["downloads"].path)


def test_open_project_uses_the_editor(planner: RuleBasedPlanner) -> None:
    plan = planner.plan(Intent(name="open_project", slots={"target": "backend"}))
    assert types_of(plan) == [ActionType.OPEN_FOLDER]
    assert plan.actions[0].parameters["target"] == "editor"
    # The confirmation is carried as plan metadata, not a speak action.
    assert plan.spoken_success == "Backend project has been opened."


def test_open_website_uses_the_resolved_url(planner: RuleBasedPlanner) -> None:
    plan = planner.plan(
        Intent(
            name="open_website",
            slots={"target": "youtube", "url": "https://youtube.com"},
        )
    )
    assert types_of(plan) == [ActionType.OPEN_BROWSER]
    assert plan.actions[0].parameters["url"] == "https://youtube.com"


def test_open_website_resolves_a_bare_name(planner: RuleBasedPlanner) -> None:
    """A planner-supplied intent (or a future LLM one) need not carry the URL."""
    plan = planner.plan(Intent(name="open_website", slots={"target": "github"}))
    assert plan.actions[0].parameters["url"] == "https://github.com"


def test_unresolved_open_target_raises(planner: RuleBasedPlanner) -> None:
    """Classification failed upstream, so the planner explains it to the user."""
    with pytest.raises(PlanningError, match="do not know"):
        planner.plan(Intent(name="open_target", slots={"target": "photoshop"}))


def test_workspace_plan_matches_the_specification(
    planner: RuleBasedPlanner, parser: RuleBasedParser, config: AppConfig
) -> None:
    """'start backend workspace' -> editor, folder, terminal, server, port, browser, speak."""
    plan = plan_for(parser, planner, "start backend workspace")
    assert types_of(plan) == [
        ActionType.OPEN_APPLICATION,
        ActionType.OPEN_FOLDER,
        ActionType.OPEN_TERMINAL,
        ActionType.RUN_COMMAND,
        ActionType.WAIT_FOR_PORT,
        ActionType.OPEN_BROWSER,
    ]

    backend = config.projects["backend"]
    by_type = {action.action_type: action for action in plan}
    assert by_type[ActionType.RUN_COMMAND].parameters["command"] == "npm run dev"
    assert by_type[ActionType.RUN_COMMAND].parameters["background"] is True
    assert by_type[ActionType.RUN_COMMAND].parameters["cwd"] == str(backend.path)
    assert by_type[ActionType.WAIT_FOR_PORT].parameters["port"] == 8000
    assert by_type[ActionType.OPEN_BROWSER].parameters["url"] == backend.browser
    assert "ready" in plan.spoken_success


def test_workspace_steps_are_configurable(config: AppConfig) -> None:
    from dataclasses import replace

    trimmed = replace(
        config,
        workspace=replace(
            config.workspace, open_terminal=False, open_browser=False, open_editor=False
        ),
    )
    plan = RuleBasedPlanner(trimmed).plan(
        Intent(name="start_workspace", slots={"target": "backend"})
    )
    assert types_of(plan) == [
        ActionType.OPEN_FOLDER,
        ActionType.RUN_COMMAND,
        ActionType.WAIT_FOR_PORT,
    ]


def test_workspace_without_a_port_skips_the_wait(config: AppConfig) -> None:
    from dataclasses import replace

    patched = replace(
        config,
        projects={
            **config.projects,
            "backend": replace(config.projects["backend"], port=None, browser=None),
        },
    )
    plan = RuleBasedPlanner(patched).plan(
        Intent(name="start_workspace", slots={"target": "backend"})
    )
    assert ActionType.WAIT_FOR_PORT not in types_of(plan)


def test_unknown_project_raises(planner: RuleBasedPlanner) -> None:
    with pytest.raises(PlanningError, match="do not have a project"):
        planner.plan(Intent(name="start_workspace", slots={"target": "mainframe"}))


def test_missing_target_falls_back_to_the_default_project(
    planner: RuleBasedPlanner, config: AppConfig
) -> None:
    plan = planner.plan(Intent(name="git_status", slots={}))
    assert plan.actions[0].parameters["path"] == str(config.projects["backend"].path)


def test_git_pull_requires_confirmation(planner: RuleBasedPlanner) -> None:
    plan = planner.plan(Intent(name="git_pull", slots={"target": "backend"}))
    assert plan.actions[0].requires_confirmation is True


def test_close_application_requires_confirmation(planner: RuleBasedPlanner) -> None:
    plan = planner.plan(Intent(name="close_application", slots={"target": "chrome"}))
    assert plan.actions[0].action_type is ActionType.CLOSE_APPLICATION
    assert plan.actions[0].requires_confirmation is True


def test_run_tests_uses_the_configured_command(planner: RuleBasedPlanner) -> None:
    plan = planner.plan(Intent(name="run_tests", slots={"target": "backend"}))
    assert types_of(plan) == [ActionType.SPEAK, ActionType.RUN_TESTS]
    assert plan.actions[1].parameters["command"] == "npm test"


def test_run_tests_without_a_command_raises(planner: RuleBasedPlanner) -> None:
    with pytest.raises(PlanningError, match="No test command"):
        planner.plan(Intent(name="run_tests", slots={"target": "frontend"}))


def test_routine_expands_into_a_full_plan(
    parser: RuleBasedParser, planner: RuleBasedPlanner
) -> None:
    plan = plan_for(parser, planner, "start work")
    types = types_of(plan)
    assert types[0] is ActionType.SPEAK  # "Starting work." - leading narration
    assert ActionType.OPEN_APPLICATION in types  # chrome
    assert ActionType.RUN_COMMAND in types  # backend dev server
    # "All set." is now the plan's spoken outcome, not a trailing action.
    assert plan.spoken_success == "All set."


def test_unknown_intent_produces_an_empty_plan(planner: RuleBasedPlanner) -> None:
    plan = planner.plan(Intent.unknown("order me a pizza"))
    assert not plan
    assert len(plan) == 0


def test_custom_handlers_can_be_registered(planner: RuleBasedPlanner) -> None:
    from core.planner import speak

    planner.register("greet_loudly", lambda intent, config: [speak("HELLO")])
    plan = planner.plan(Intent(name="greet_loudly"))
    assert plan.actions[0].parameters["text"] == "HELLO"


def test_plan_records_its_source(planner: RuleBasedPlanner) -> None:
    plan = planner.plan(Intent(name="system_status", transcript="system status"))
    assert plan.source == "rule_based"
    assert plan.transcript == "system status"


class _EmptyPlanner:
    def plan(self, intent: Intent) -> Plan:
        return Plan.empty(intent.name)


class _StubPlanner:
    def __init__(self, plan: Plan) -> None:
        self._plan = plan

    def plan(self, intent: Intent) -> Plan:
        return self._plan


def test_fallback_planner_uses_the_second_planner(planner: RuleBasedPlanner) -> None:
    """This is the seam an LLM planner will occupy."""
    from core.planner import speak

    fallback = Plan.of([speak("from the model")], intent="unknown", source="llm")
    composed = FallbackPlanner(_EmptyPlanner(), _StubPlanner(fallback))
    assert composed.plan(Intent.unknown("do something clever")).source == "llm"


def test_fallback_planner_prefers_the_first_success(planner: RuleBasedPlanner) -> None:
    composed = FallbackPlanner(planner, _StubPlanner(Plan.of([], source="llm")))
    assert composed.plan(Intent(name="system_status")).source == "rule_based"


def test_planner_never_executes_anything(planner: RuleBasedPlanner) -> None:
    """A plan is data: it must be fully serialisable."""
    plan = planner.plan(Intent(name="start_workspace", slots={"target": "backend"}))
    for action in plan:
        payload = action.to_dict()
        assert isinstance(payload["parameters"], dict)
        assert payload["action_type"] in {item.value for item in ActionType}
