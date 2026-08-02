"""LLM backed planning - the AI extension point.

The design contract is deliberately narrow: **the model never executes
anything**.  It receives the catalogue of available action types (from
:mod:`core.capabilities` - never hardcoded here) and returns JSON, which this
module validates into :class:`~core.models.Action` objects.  Anything it
invents - an unknown action type, a missing or mistyped parameter, prose
instead of JSON - is rejected before it can reach the dispatcher.  A
capability flagged ``requires_confirmation`` in the registry gets that flag
forced onto the resulting ``Action`` regardless of what the model said: the
model can request a confirmation-gated action, never waive its confirmation.

:class:`LLMPlanner` satisfies the same :class:`~core.planner.Planner` protocol
as :class:`~core.planner.RuleBasedPlanner`, so enabling it is a composition
change in ``main.py``::

    planner = FallbackPlanner(RuleBasedPlanner(config), LLMPlanner(client, config))

The rule based planner keeps every known command fast and deterministic; the
model only sees what the rules could not handle - known commands never reach
this module at all.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any, Protocol, runtime_checkable

from core import capabilities
from core.logger import get_logger
from core.memory import ContextService
from core.models import Action, ActionType, Intent, Plan, PlanningError
from utils.config import AppConfig
from utils.helpers import truncate

__all__ = [
    "LLM_ALLOWED_ACTIONS",
    "PLANNER_SYSTEM_PROMPT",
    "LLMClient",
    "LLMPlanner",
    "build_system_prompt",
    "build_user_prompt",
    "parse_action_json",
]

_LOGGER = get_logger(__name__)

#: Action types an LLM is permitted to emit - derived from the capability
#: registry, never hardcoded.  Destructive types the registry does not list
#: at all (e.g. ``git_pull``) can never be emitted, confirmation or not.
LLM_ALLOWED_ACTIONS: tuple[ActionType, ...] = capabilities.allowed_action_types()

_PROMPT_HEADER = """\
You are a planning engine for a Windows desktop assistant.

Return ONLY JSON. No prose, no markdown, no code fences.

Schema:
{"actions": [{"action_type": "<type>", "parameters": {...}, "description": "<short>"}]}

Available action types and their parameters:
"""

_PROMPT_FOOTER = """
Rules:
- Use ONLY the applications, projects, websites and workspaces listed in the context.
- Use ONLY absolute paths taken verbatim from the context. Never invent a path.
- Use ONLY commands listed as allowed. Never chain commands with &&, |, or ;.
- Prefer the smallest plan that satisfies the request.
- End every plan with a short speak action confirming what was done.
- If the request cannot be satisfied with the context provided, return
  {"actions": [{"action_type": "speak", "parameters": {"text": "<why not>"}, "description": "explain"}]}
"""


def build_system_prompt() -> str:
    """Render the system prompt from the capability registry.

    Called once, at import time, and cached as :data:`PLANNER_SYSTEM_PROMPT` -
    the registry does not change at runtime, so there is nothing to gain from
    rebuilding this on every request.
    """
    return f"{_PROMPT_HEADER}{capabilities.render_for_prompt()}\n{_PROMPT_FOOTER}"


#: Computed once; every :class:`LLMPlanner` reuses this unless a caller wants
#: something else entirely (tests, a future locale).
PLANNER_SYSTEM_PROMPT = build_system_prompt()


@runtime_checkable
class LLMClient(Protocol):
    """Minimal text-in/text-out interface to a local model."""

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        """Return the model's raw completion."""

    def is_available(self) -> bool:
        """Return ``True`` when the backend can currently serve requests."""


def build_user_prompt(
    intent: Intent, config: AppConfig, *, context_summary: str = ""
) -> str:
    """Render the machine specific context plus the user's request.

    Only names and paths already present in configuration are exposed, which
    keeps the model inside the same boundary as the rule based planner - it
    can request opening a project it can see here; it can never invent a
    path this function did not disclose.

    ``context_summary`` is the bounded, already-truncated block from
    :class:`~core.memory.ContextService` - recent commands/projects/
    conversations, never the whole database (see its docstring for the size
    cap). Empty when no :class:`ContextService` was configured.
    """
    applications = ", ".join(sorted(config.applications)) or "none"
    folders = (
        "\n".join(
            f"  - {name}: {folder.path}" for name, folder in sorted(config.folders.items())
        )
        or "  (none)"
    )
    projects = (
        "\n".join(
            f"  - {name}: path={project.path}"
            f"{f', start={project.start}' if project.start else ''}"
            f"{f', port={project.port}' if project.port else ''}"
            f"{f', browser={project.browser}' if project.browser else ''}"
            f"{f', tests={project.test_command}' if project.test_command else ''}"
            for name, project in sorted(config.projects.items())
        )
        or "  (none)"
    )
    websites = (
        "\n".join(
            f"  - {name}: {website.url}"
            for name, website in sorted(config.websites.items())
        )
        or "  (none)"
    )
    workspaces = (
        "\n".join(
            f"  - {name}: projects={list(workspace.projects)}, "
            f"applications={list(workspace.applications)}"
            for name, workspace in sorted(config.routines.items())
        )
        or "  (none)"
    )
    commands = ", ".join(config.security.allowed_commands) or "none"
    recent = f"\nRecent activity:\n{context_summary}\n" if context_summary else ""

    return (
        f"Applications: {applications}\n"
        f"Folders:\n{folders}\n"
        f"Projects:\n{projects}\n"
        f"Websites:\n{websites}\n"
        f"Workspaces:\n{workspaces}\n"
        f"Allowed commands: {commands}\n"
        f"{recent}\n"
        f"User request: {intent.transcript}\n"
    )


def _extract_json(raw: str) -> str:
    """Strip code fences and surrounding prose from a model response."""
    text = raw.strip()
    if text.startswith("```"):
        text = text.split("```")[1] if "```" in text[3:] else text[3:]
        text = text.removeprefix("json").strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise PlanningError(f"Model did not return JSON: {truncate(raw, 120)}")
    return text[start : end + 1]


def _validate_type(value: Any, expected: str) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    return True  # pragma: no cover - unreachable with a closed ParameterType set


def _validate_parameters(
    index: int, capability: capabilities.Capability, parameters: dict[str, Any]
) -> None:
    """Enforce the registry's parameter contract: present, typed, allowed."""
    for spec in capability.parameters:
        if spec.name not in parameters:
            if spec.required:
                raise PlanningError(
                    f"actions[{index}]: missing required parameter {spec.name!r}"
                )
            continue
        value = parameters[spec.name]
        if not _validate_type(value, spec.type):
            raise PlanningError(
                f"actions[{index}]: parameter {spec.name!r} must be a {spec.type}"
            )
        if spec.allowed_values and value not in spec.allowed_values:
            allowed = ", ".join(spec.allowed_values)
            raise PlanningError(
                f"actions[{index}]: parameter {spec.name!r} must be one of {allowed}"
            )


def parse_action_json(
    raw: str, *, allowed: Iterable[ActionType] = LLM_ALLOWED_ACTIONS
) -> list[Action]:
    """Validate a model response into actions.

    This is the trust boundary.  Every field is checked against the
    capability registry; anything unexpected raises :class:`PlanningError`
    rather than being passed along.

    Raises:
        PlanningError: On malformed JSON, an unknown or disallowed action
            type, a missing/mistyped/disallowed parameter, or a bad shape.
    """
    try:
        payload: Any = json.loads(_extract_json(raw))
    except json.JSONDecodeError as exc:
        raise PlanningError(f"Model returned invalid JSON: {exc}") from exc

    if not isinstance(payload, dict) or "actions" not in payload:
        raise PlanningError("Model response must be an object with an 'actions' key")

    entries = payload["actions"]
    if not isinstance(entries, list):
        raise PlanningError("'actions' must be a list")

    permitted = {item.value for item in allowed}
    actions: list[Action] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise PlanningError(f"actions[{index}] must be an object")

        raw_type = entry.get("action_type")
        if not isinstance(raw_type, str) or raw_type not in permitted:
            raise PlanningError(
                f"actions[{index}]: action type {raw_type!r} is not permitted"
            )
        action_type = ActionType(raw_type)

        parameters = entry.get("parameters", {})
        if not isinstance(parameters, dict):
            raise PlanningError(f"actions[{index}]: 'parameters' must be an object")
        if any(not isinstance(key, str) for key in parameters):
            raise PlanningError(f"actions[{index}]: parameter names must be strings")

        capability = capabilities.get(action_type)
        if capability is not None:
            _validate_parameters(index, capability, parameters)

        description = entry.get("description", "")
        actions.append(
            Action(
                action_type=action_type,
                parameters=parameters,
                description=str(description) or f"LLM action {raw_type}",
                # Forced from the registry, never from the model: a model can
                # request a confirmation-gated capability, never waive its
                # confirmation, and can never mark anything critical.
                requires_confirmation=(
                    capability.requires_confirmation if capability is not None else False
                ),
                critical=False,
            )
        )
    return actions


class LLMPlanner:
    """Planner that asks a local model for a plan, then validates the answer."""

    def __init__(
        self,
        client: LLMClient,
        config: AppConfig,
        *,
        system_prompt: str = PLANNER_SYSTEM_PROMPT,
        context: ContextService | None = None,
    ) -> None:
        self._client = client
        self._config = config
        self._system_prompt = system_prompt
        self._context = context

    def refresh_config(self, config: AppConfig) -> None:
        """Pick up a config reloaded after a catalogue write (core.learning).
        See ``core.planner.RuleBasedPlanner.refresh_config``."""
        self._config = config

    def plan(self, intent: Intent) -> Plan:
        """Return a validated plan, or an empty plan when the model cannot help.

        Two distinct failure modes are given two distinct friendly messages
        (both surfaced to the user via the same path a rule planner's
        ``PlanningError`` already takes): the model was unreachable, or the
        model answered but its answer did not survive validation.  A
        *disabled* backend is not a failure at all - :meth:`LLMClient.is_available`
        returning ``False`` for that reason falls through silently, exactly
        like having no LLM planner configured.
        """
        if not self._client.is_available():
            _LOGGER.debug("LLM backend unavailable, skipping")
            return Plan.empty(intent.name)

        context_summary = self._context.build_context_summary() if self._context else ""
        user_prompt = build_user_prompt(
            intent, self._config, context_summary=context_summary
        )
        _LOGGER.debug("Asking the model to plan: %s", truncate(intent.transcript))

        try:
            raw = self._client.generate(self._system_prompt, user_prompt)
        except Exception as exc:
            _LOGGER.warning("Ollama request failed: %s", exc)
            raise PlanningError("I couldn't reach the local AI model.") from exc

        try:
            actions = parse_action_json(raw)
        except PlanningError as exc:
            _LOGGER.warning("Model response failed validation: %s", exc)
            raise PlanningError("I couldn't understand that request.") from exc

        _LOGGER.info("Model produced %d action(s)", len(actions))
        return Plan.of(
            actions, intent=intent.name, source="llm", transcript=intent.transcript
        )
