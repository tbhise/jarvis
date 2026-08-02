"""Tests for the LLM planning seam: prompt building, response validation and
the planner's fallback behaviour.  Exercised with a scripted ``StubClient`` -
the real client (:class:`~llm.ollama.OllamaClient`) has its own tests in
``test_ollama.py``.  What matters here is the validation layer, since it is
the boundary that keeps a model from executing anything.
"""

from __future__ import annotations

import json

import pytest

from core.models import ActionType, Intent, PlanningError
from core.planner import FallbackPlanner, RuleBasedPlanner
from llm.ollama import OllamaClient, OllamaSettings
from llm.planner import (
    PLANNER_SYSTEM_PROMPT,
    LLMClient,
    LLMPlanner,
    build_user_prompt,
    parse_action_json,
)
from utils.config import AppConfig


class StubClient:
    """A scripted stand-in for a local model."""

    def __init__(self, response: str, *, available: bool = True) -> None:
        self._response = response
        self._available = available
        self.prompts: list[tuple[str, str]] = []

    def is_available(self) -> bool:
        return self._available

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        self.prompts.append((system_prompt, user_prompt))
        return self._response


VALID_RESPONSE = json.dumps(
    {
        "actions": [
            {
                "action_type": "open_browser",
                "parameters": {"url": "http://localhost:8000"},
                "description": "open the API docs",
            },
            {
                "action_type": "speak",
                "parameters": {"text": "Docs are open."},
                "description": "confirm",
            },
        ]
    }
)


# ---------------------------------------------------------------------------
# Response validation
# ---------------------------------------------------------------------------


def test_parses_a_valid_response() -> None:
    actions = parse_action_json(VALID_RESPONSE)
    assert [a.action_type for a in actions] == [ActionType.OPEN_BROWSER, ActionType.SPEAK]
    assert actions[0].parameters["url"] == "http://localhost:8000"


def test_tolerates_code_fences() -> None:
    fenced = f"```json\n{VALID_RESPONSE}\n```"
    assert len(parse_action_json(fenced)) == 2


def test_tolerates_surrounding_prose() -> None:
    chatty = f"Sure! Here is the plan:\n{VALID_RESPONSE}\nLet me know if that helps."
    assert len(parse_action_json(chatty)) == 2


def test_rejects_non_json() -> None:
    with pytest.raises(PlanningError, match="did not return JSON"):
        parse_action_json("I am afraid I cannot do that, Dave.")


def test_rejects_malformed_json() -> None:
    with pytest.raises(PlanningError, match="invalid JSON"):
        parse_action_json('{"actions": [ }')


def test_rejects_a_missing_actions_key() -> None:
    with pytest.raises(PlanningError, match="'actions' key"):
        parse_action_json('{"plan": []}')


def test_rejects_an_unknown_action_type() -> None:
    payload = json.dumps(
        {"actions": [{"action_type": "delete_everything", "parameters": {}}]}
    )
    with pytest.raises(PlanningError, match="not permitted"):
        parse_action_json(payload)


def test_rejects_action_types_outside_the_llm_subset() -> None:
    """Destructive actions stay rule-only, even though they are valid types."""
    payload = json.dumps({"actions": [{"action_type": "git_pull", "parameters": {}}]})
    with pytest.raises(PlanningError, match="not permitted"):
        parse_action_json(payload)


def test_rejects_malformed_parameters() -> None:
    payload = json.dumps({"actions": [{"action_type": "speak", "parameters": "hello"}]})
    with pytest.raises(PlanningError, match="must be an object"):
        parse_action_json(payload)


def test_model_cannot_self_authorise_a_destructive_action() -> None:
    payload = json.dumps(
        {
            "actions": [
                {
                    "action_type": "run_command",
                    "parameters": {"command": "npm test"},
                    "requires_confirmation": False,
                    "critical": True,
                }
            ]
        }
    )
    action = parse_action_json(payload)[0]
    assert action.requires_confirmation is False
    assert action.critical is False


def test_empty_action_list_is_valid() -> None:
    assert parse_action_json('{"actions": []}') == []


# ---------------------------------------------------------------------------
# Registry-driven parameter validation
# ---------------------------------------------------------------------------


def test_rejects_a_missing_required_parameter() -> None:
    payload = json.dumps({"actions": [{"action_type": "open_browser", "parameters": {}}]})
    with pytest.raises(PlanningError, match="missing required parameter 'url'"):
        parse_action_json(payload)


def test_optional_parameters_may_be_omitted() -> None:
    payload = json.dumps({"actions": [{"action_type": "open_terminal", "parameters": {}}]})
    assert len(parse_action_json(payload)) == 1


def test_rejects_a_string_parameter_given_as_a_number() -> None:
    payload = json.dumps(
        {"actions": [{"action_type": "open_browser", "parameters": {"url": 123}}]}
    )
    with pytest.raises(PlanningError, match="'url' must be a string"):
        parse_action_json(payload)


def test_rejects_an_integer_parameter_given_as_a_string() -> None:
    payload = json.dumps(
        {"actions": [{"action_type": "wait_for_port", "parameters": {"port": "8000"}}]}
    )
    with pytest.raises(PlanningError, match="'port' must be a integer"):
        parse_action_json(payload)


def test_a_bool_is_not_accepted_as_an_integer() -> None:
    """Python's bool is an int subclass - the validator must not be fooled."""
    payload = json.dumps(
        {"actions": [{"action_type": "wait_for_port", "parameters": {"port": True}}]}
    )
    with pytest.raises(PlanningError, match="'port' must be a integer"):
        parse_action_json(payload)


def test_number_parameter_accepts_int_or_float() -> None:
    for value in (3600, 3600.5):
        payload = json.dumps(
            {
                "actions": [
                    {
                        "action_type": "create_reminder",
                        "parameters": {"message": "drink water", "interval_seconds": value},
                    }
                ]
            }
        )
        assert len(parse_action_json(payload)) == 1


def test_rejects_a_boolean_parameter_given_as_a_string() -> None:
    payload = json.dumps(
        {
            "actions": [
                {
                    "action_type": "run_command",
                    "parameters": {"command": "npm test", "background": "true"},
                }
            ]
        }
    )
    with pytest.raises(PlanningError, match="'background' must be a boolean"):
        parse_action_json(payload)


def test_rejects_a_value_outside_the_allowed_set() -> None:
    payload = json.dumps(
        {
            "actions": [
                {
                    "action_type": "open_folder",
                    "parameters": {"path": "C:\\x", "target": "notepad"},
                }
            ]
        }
    )
    with pytest.raises(PlanningError, match="must be one of"):
        parse_action_json(payload)


def test_accepts_a_value_from_the_allowed_set() -> None:
    payload = json.dumps(
        {
            "actions": [
                {
                    "action_type": "open_folder",
                    "parameters": {"path": "C:\\x", "target": "editor"},
                }
            ]
        }
    )
    assert len(parse_action_json(payload)) == 1


# ---------------------------------------------------------------------------
# Confirmation - enforced by the registry, never by the model
# ---------------------------------------------------------------------------


def test_confirmation_is_forced_on_for_a_gated_capability() -> None:
    payload = json.dumps(
        {
            "actions": [
                {
                    "action_type": "close_application",
                    "parameters": {"application": "notepad"},
                    "requires_confirmation": False,
                }
            ]
        }
    )
    action = parse_action_json(payload)[0]
    assert action.requires_confirmation is True


def test_confirmation_stays_off_for_an_ungated_capability() -> None:
    payload = json.dumps(
        {
            "actions": [
                {
                    "action_type": "open_application",
                    "parameters": {"application": "vscode"},
                    "requires_confirmation": True,
                }
            ]
        }
    )
    action = parse_action_json(payload)[0]
    assert action.requires_confirmation is False


# ---------------------------------------------------------------------------
# Planner behaviour
# ---------------------------------------------------------------------------


def test_planner_returns_a_validated_plan(config: AppConfig) -> None:
    client = StubClient(VALID_RESPONSE)
    plan = LLMPlanner(client, config).plan(Intent.unknown("show me the api docs"))

    assert plan.source == "llm"
    assert len(plan) == 2


def test_planner_skips_an_unavailable_backend(config: AppConfig) -> None:
    plan = LLMPlanner(StubClient("", available=False), config).plan(Intent.unknown("hi"))
    assert not plan


def test_planner_surfaces_validation_failures(config: AppConfig) -> None:
    with pytest.raises(PlanningError, match=r"I couldn't understand that request\."):
        LLMPlanner(StubClient("not json"), config).plan(Intent.unknown("hi"))


class UnreachableClient:
    """A client that claims to be available but fails to answer - the
    "server was up a moment ago" case, distinct from a disabled backend."""

    def is_available(self) -> bool:
        return True

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        raise RuntimeError("Could not reach Ollama at http://localhost:11434: timed out")


def test_planner_reports_an_unreachable_backend_with_a_friendly_message(
    config: AppConfig,
) -> None:
    with pytest.raises(PlanningError, match=r"I couldn't reach the local AI model\."):
        LLMPlanner(UnreachableClient(), config).plan(Intent.unknown("hi"))


def test_prompt_exposes_only_configured_context(config: AppConfig) -> None:
    prompt = build_user_prompt(Intent.unknown("start the api"), config)

    assert "backend" in prompt
    assert str(config.projects["backend"].path) in prompt
    assert "npm" in prompt  # the allow list is disclosed
    assert "start the api" in prompt  # the request itself
    assert "photoshop" not in prompt  # nothing unconfigured leaks in


def test_prompt_exposes_websites_and_workspaces(config: AppConfig) -> None:
    prompt = build_user_prompt(Intent.unknown("open youtube"), config)

    assert "youtube" in prompt
    assert "https://youtube.com" in prompt
    assert "work" in prompt  # the workspace name
    assert "backend" in prompt  # a member of that workspace


def test_prompt_lists_capabilities_from_the_registry() -> None:
    from core.capabilities import CAPABILITIES

    for capability in CAPABILITIES:
        assert capability.action_type.value in PLANNER_SYSTEM_PROMPT


def test_rule_based_planner_wins_over_the_model(config: AppConfig) -> None:
    """Known commands must never pay the latency of a model round trip."""
    client = StubClient(VALID_RESPONSE)
    composed = FallbackPlanner(RuleBasedPlanner(config), LLMPlanner(client, config))

    plan = composed.plan(Intent(name="system_status", transcript="system status"))

    assert plan.source == "rule_based"
    assert client.prompts == []


def test_model_handles_what_the_rules_cannot(config: AppConfig) -> None:
    client = StubClient(VALID_RESPONSE)
    composed = FallbackPlanner(RuleBasedPlanner(config), LLMPlanner(client, config))

    plan = composed.plan(Intent.unknown("show me the api documentation please"))

    assert plan.source == "llm"
    assert len(client.prompts) == 1


# ---------------------------------------------------------------------------
# Ollama client wiring (see tests/test_ollama.py for the client itself)
# ---------------------------------------------------------------------------


def test_ollama_client_satisfies_the_protocol() -> None:
    assert isinstance(OllamaClient(), LLMClient)


def test_ollama_client_is_unavailable_when_disabled() -> None:
    """So a FallbackPlanner degrades cleanly to rule based planning."""
    assert OllamaClient(OllamaSettings(enabled=False)).is_available() is False


def test_ollama_settings_have_deterministic_defaults() -> None:
    settings = OllamaSettings()
    assert settings.temperature == 0.0
    assert settings.host.startswith("http://")
    assert settings.enabled is True


def test_assistant_still_works_with_ollama_disabled(config: AppConfig) -> None:
    client = OllamaClient(OllamaSettings(enabled=False))
    composed = FallbackPlanner(RuleBasedPlanner(config), LLMPlanner(client, config))
    assert composed.plan(Intent(name="system_status")).source == "rule_based"
    assert not composed.plan(Intent.unknown("something novel"))
