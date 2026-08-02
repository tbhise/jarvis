"""The capability registry: what the assistant can do, as data.

Every action type the LLM planner (:mod:`llm.planner`) may emit is declared
here, once - the model never sees anything this registry does not expose,
and the JSON validator never accepts anything this registry does not
describe.  Extending what the model can do is a registry edit, not a change
to the prompt builder or the validator.

Deliberately a static table rather than decorators scattered across
``actions/*.py``: the dispatcher already owns the canonical
``ActionType -> handler`` mapping (:func:`core.dispatcher.build_default_dispatcher`),
and a second, independent self-registration mechanism there would risk the
two drifting apart. This registry describes a *subset* of that whitelist -
the part safe to expose to a model - as plain data.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.models import ActionType

__all__ = [
    "CAPABILITIES",
    "Capability",
    "ParameterSpec",
    "allowed_action_types",
    "get",
    "render_for_prompt",
]

#: Parameter value shapes the validator understands.
ParameterType = str  # "string" | "integer" | "number" | "boolean"


@dataclass(frozen=True, slots=True)
class ParameterSpec:
    """One parameter a capability's action accepts."""

    name: str
    type: ParameterType
    required: bool = True
    description: str = ""
    #: When set, the value must be one of these (string parameters only).
    allowed_values: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class Capability:
    """One action type the LLM planner is permitted to emit."""

    action_type: ActionType
    description: str
    parameters: tuple[ParameterSpec, ...] = ()
    #: Forced onto the resulting Action regardless of what the model said -
    #: the model can request this capability, but can never waive the
    #: confirmation prompt it carries.
    requires_confirmation: bool = False

    def prompt_line(self) -> str:
        params = ", ".join(self._parameter_hint(p) for p in self.parameters)
        return f"  {self.action_type.value}  {{{params}}}  - {self.description}"

    @staticmethod
    def _parameter_hint(param: ParameterSpec) -> str:
        if param.allowed_values:
            shape = " | ".join(f'"{v}"' for v in param.allowed_values)
        else:
            shape = f"<{param.type}>"
        suffix = "" if param.required else " (optional)"
        return f'"{param.name}": {shape}{suffix}'


CAPABILITIES: tuple[Capability, ...] = (
    Capability(
        ActionType.OPEN_APPLICATION,
        "Launch a configured application",
        (
            ParameterSpec(
                "application", "string", description="configured application name"
            ),
        ),
    ),
    Capability(
        ActionType.CLOSE_APPLICATION,
        "Close a running application",
        (
            ParameterSpec(
                "application", "string", description="configured application name"
            ),
        ),
        requires_confirmation=True,
    ),
    Capability(
        ActionType.OPEN_FOLDER,
        "Open a folder in Explorer or an editor",
        (
            ParameterSpec(
                "path", "string", description="absolute path, taken verbatim from context"
            ),
            ParameterSpec(
                "target",
                "string",
                required=False,
                allowed_values=("explorer", "editor"),
                description="how to open it",
            ),
        ),
    ),
    Capability(
        ActionType.OPEN_TERMINAL,
        "Open a terminal at a folder",
        (ParameterSpec("cwd", "string", required=False, description="absolute path"),),
    ),
    Capability(
        ActionType.RUN_COMMAND,
        "Run an allow-listed command",
        (
            ParameterSpec("command", "string"),
            ParameterSpec("cwd", "string", required=False, description="absolute path"),
            ParameterSpec("background", "boolean", required=False),
        ),
    ),
    Capability(
        ActionType.RUN_TESTS,
        "Run a project's configured test command",
        (
            ParameterSpec("command", "string"),
            ParameterSpec("cwd", "string", required=False, description="absolute path"),
            ParameterSpec("project", "string", required=False),
        ),
    ),
    Capability(
        ActionType.GIT_STATUS,
        "Report a project's git status",
        (
            ParameterSpec("path", "string", description="absolute path"),
            ParameterSpec("project", "string", required=False),
        ),
    ),
    Capability(
        ActionType.OPEN_BROWSER,
        "Open a URL in the default browser",
        (ParameterSpec("url", "string", description="http or https URL"),),
    ),
    Capability(
        ActionType.WAIT_FOR_PORT,
        "Wait for a local port to accept connections",
        (
            ParameterSpec("port", "integer"),
            ParameterSpec("label", "string", required=False),
        ),
    ),
    Capability(ActionType.SYSTEM_STATUS, "Report CPU, memory and disk usage"),
    Capability(ActionType.DIAGNOSTICS, "Run a self diagnostic check"),
    Capability(
        ActionType.CREATE_REMINDER,
        "Create a recurring reminder",
        (
            ParameterSpec("message", "string", description="what to remind about"),
            ParameterSpec(
                "interval_seconds", "number", description="seconds between reminders"
            ),
        ),
    ),
    Capability(
        ActionType.CANCEL_REMINDER,
        "Cancel a reminder",
        (
            ParameterSpec(
                "message",
                "string",
                required=False,
                description="which reminder; omit only if exactly one exists",
            ),
        ),
    ),
    Capability(ActionType.LIST_REMINDERS, "List active reminders"),
    Capability(
        ActionType.SPEAK,
        "Say something out loud",
        (ParameterSpec("text", "string"),),
    ),
)

_BY_TYPE: dict[ActionType, Capability] = {c.action_type: c for c in CAPABILITIES}


def get(action_type: ActionType) -> Capability | None:
    """The registered capability for *action_type*, or ``None``."""
    return _BY_TYPE.get(action_type)


def allowed_action_types() -> tuple[ActionType, ...]:
    """Every action type the LLM planner may emit, in registry order."""
    return tuple(c.action_type for c in CAPABILITIES)


def render_for_prompt() -> str:
    """The capability list as it appears in the planner's system prompt."""
    return "\n".join(c.prompt_line() for c in CAPABILITIES)
