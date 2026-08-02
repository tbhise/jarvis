"""Domain models and the exception hierarchy shared by every layer.

This module is the *shared kernel* of Jarvis: it must never import from any
other Jarvis package.  Keeping it dependency free is what allows the speech
layer, the planner and the execution engine to evolve independently while
still speaking the same language.

The data flow through the system is::

    transcript -> Intent -> Plan (list[Action]) -> ActionResult -> ExecutionReport

``Action`` is the security boundary of the whole application.  The execution
engine only ever sees validated ``Action`` objects; raw speech never reaches a
subprocess call.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

__all__ = [
    "UNKNOWN_INTENT",
    "Action",
    "ActionResult",
    "ActionType",
    "AssistantState",
    "ConfigurationError",
    "ExecutionError",
    "ExecutionReport",
    "Intent",
    "IntentType",
    "JarvisError",
    "ListenerClosedError",
    "ParameterError",
    "ParsingError",
    "Plan",
    "PlanningError",
    "SecurityViolationError",
    "SpeechError",
]


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class JarvisError(Exception):
    """Base class for every error raised by Jarvis itself."""


class ConfigurationError(JarvisError):
    """Raised when a configuration file is missing, malformed or incomplete."""


class ParsingError(JarvisError):
    """Raised when an utterance cannot be turned into an :class:`Intent`."""


class PlanningError(JarvisError):
    """Raised when an :class:`Intent` cannot be turned into a :class:`Plan`."""


class ParameterError(JarvisError):
    """Raised when an :class:`Action` is missing a required parameter."""


class SecurityViolationError(JarvisError):
    """Raised when an action would breach the configured security policy."""


class ExecutionError(JarvisError):
    """Raised when an action handler fails in an unrecoverable way."""


class SpeechError(JarvisError):
    """Raised when a speech input/output engine cannot be used."""


class ListenerClosedError(JarvisError):
    """Raised when an input source has permanently run out of input.

    Distinct from *silence*: a microphone that hears nothing simply returns an
    empty transcript and the loop continues, whereas a closed stdin (piped
    input, Ctrl+Z) means there will never be another command.
    """


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------


class ActionType(StrEnum):
    """The whitelist of things Jarvis is allowed to do.

    Nothing outside this enumeration can ever be executed, which is what makes
    an LLM planner safe to add later: the model can only emit members of this
    set, and every member has a hand written, audited handler.
    """

    OPEN_APPLICATION = "open_application"
    CLOSE_APPLICATION = "close_application"
    OPEN_FOLDER = "open_folder"
    OPEN_TERMINAL = "open_terminal"
    RUN_COMMAND = "run_command"
    RUN_TESTS = "run_tests"
    GIT_STATUS = "git_status"
    GIT_PULL = "git_pull"
    OPEN_BROWSER = "open_browser"
    WAIT_FOR_PORT = "wait_for_port"
    SYSTEM_STATUS = "system_status"
    DIAGNOSTICS = "diagnostics"
    CREATE_REMINDER = "create_reminder"
    CANCEL_REMINDER = "cancel_reminder"
    LIST_REMINDERS = "list_reminders"
    ACKNOWLEDGE_REMINDER = "acknowledge_reminder"
    REMEMBER_NOTE = "remember_note"
    FORGET_NOTE = "forget_note"
    LIST_NOTES = "list_notes"
    SPEAK = "speak"


@dataclass(frozen=True, slots=True)
class Action:
    """A single validated unit of work.

    Attributes:
        action_type: Which handler will execute this action.
        parameters: Handler specific arguments.  Always plain data (str, int,
            bool, list, dict) so that a plan can be serialised to JSON, logged
            and replayed.
        description: Human readable summary used for logging and for spoken
            progress reports.
        requires_confirmation: When true the execution engine asks the user
            before running the action (destructive operations).
        critical: When true a failure aborts the remaining plan.  Non critical
            failures are logged and execution continues.
    """

    action_type: ActionType
    parameters: Mapping[str, Any] = field(default_factory=dict)
    description: str = ""
    requires_confirmation: bool = False
    critical: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.action_type, ActionType):
            raise ParameterError(f"Unknown action type: {self.action_type!r}")

    # -- parameter access ---------------------------------------------------

    def get(self, key: str, default: Any = None) -> Any:
        """Return an optional parameter."""
        return self.parameters.get(key, default)

    def require(self, key: str) -> Any:
        """Return a mandatory parameter or raise :class:`ParameterError`."""
        if key not in self.parameters:
            raise ParameterError(
                f"Action {self.action_type} is missing required parameter {key!r}"
            )
        return self.parameters[key]

    def require_str(self, key: str) -> str:
        value = self.require(key)
        if not isinstance(value, str) or not value.strip():
            raise ParameterError(
                f"Parameter {key!r} of {self.action_type} must be a non empty string"
            )
        return value

    def get_str(self, key: str, default: str = "") -> str:
        value = self.get(key, default)
        return value if isinstance(value, str) else default

    def get_int(self, key: str, default: int | None = None) -> int | None:
        value = self.get(key, default)
        if value is None:
            return None
        try:
            return int(value)
        except (TypeError, ValueError) as exc:
            raise ParameterError(
                f"Parameter {key!r} of {self.action_type} must be an integer"
            ) from exc

    def get_float(self, key: str, default: float) -> float:
        value = self.get(key, default)
        try:
            return float(value)
        except (TypeError, ValueError) as exc:
            raise ParameterError(
                f"Parameter {key!r} of {self.action_type} must be a number"
            ) from exc

    def get_bool(self, key: str, default: bool = False) -> bool:
        value = self.get(key, default)
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "on"}
        return bool(value)

    def get_sequence(self, key: str) -> tuple[str, ...]:
        value = self.get(key, ())
        if value is None:
            return ()
        if isinstance(value, str):
            return (value,)
        if isinstance(value, Sequence):
            return tuple(str(item) for item in value)
        raise ParameterError(
            f"Parameter {key!r} of {self.action_type} must be a list of strings"
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialise the action (used for logging and future LLM round trips)."""
        return {
            "action_type": self.action_type.value,
            "parameters": dict(self.parameters),
            "description": self.description,
            "requires_confirmation": self.requires_confirmation,
            "critical": self.critical,
        }


# ---------------------------------------------------------------------------
# Intents
# ---------------------------------------------------------------------------

UNKNOWN_INTENT = "unknown"


class IntentType(StrEnum):
    """What *kind* of thing an utterance asks for.

    The parser's job is to answer this question.  "open youtube" and
    "open downloads" share a phrasing but are different kinds of request, and
    deciding which is which belongs to parsing - not to the planner, and
    certainly not to a single ``target`` string carried around untyped.
    """

    OPEN_APPLICATION = "open_application"
    OPEN_FOLDER = "open_folder"
    OPEN_DRIVE = "open_drive"
    OPEN_PROJECT = "open_project"
    OPEN_WORKSPACE = "open_workspace"
    OPEN_WEBSITE = "open_website"
    RUN_COMMAND = "run_command"
    GIT_COMMAND = "git_command"
    SYSTEM_COMMAND = "system_command"
    UNKNOWN = "unknown"


class AssistantState(StrEnum):
    """What the assistant is doing right now - exposed to the dashboard
    (``/api/home``) so the Orb can react to the real pipeline instead of a
    guess. Set by :class:`~core.assistant.Assistant` at the existing stage
    boundaries it already reports to :class:`~core.status.StatusReporter`;
    this adds a value, not a new stage.
    """

    #: Not running at all - no assistant thread, or it has not started yet.
    OFFLINE = "offline"
    #: Running, waiting for the wake word (or for the next typed line).
    IDLE = "idle"
    #: Capturing an utterance - waiting for the wake word counts as this too,
    #: since a blocking ``Listener.listen()`` call cannot be split further
    #: without changing the listener protocol.
    LISTENING = "listening"
    #: Parsing and planning what a command means.
    THINKING = "thinking"
    #: Running the planned actions.
    EXECUTING = "executing"
    #: Speaking the outcome.
    SPEAKING = "speaking"


@dataclass(frozen=True, slots=True)
class Intent:
    """The structured meaning of an utterance.

    Attributes:
        name: Intent identifier declared in ``commands.yaml``; also the key the
            planner uses to find a handler.
        type: The typed classification.  For the polymorphic "open X" family
            this is decided by resolving X against the configured catalogue,
            which is what stops "open browser in youtube" being parsed as one
            opaque target.
        slots: Values captured from the utterance (e.g. ``{"target": "backend"}``).
            After classification ``target`` holds the *canonical* key, not the
            spoken words.
        transcript: The normalised text the intent was parsed from.
        confidence: 0.0 - 1.0 score used to pick between competing patterns and
            to decide whether to fall back to the LLM planner.
    """

    name: str
    slots: Mapping[str, str] = field(default_factory=dict)
    transcript: str = ""
    confidence: float = 1.0
    type: IntentType = IntentType.UNKNOWN

    @property
    def is_known(self) -> bool:
        return self.name != UNKNOWN_INTENT

    def slot(self, key: str, default: str = "") -> str:
        value = self.slots.get(key, default)
        return value.strip() if isinstance(value, str) else default

    @classmethod
    def unknown(cls, transcript: str) -> Intent:
        return cls(
            name=UNKNOWN_INTENT,
            transcript=transcript,
            confidence=0.0,
            type=IntentType.UNKNOWN,
        )


# ---------------------------------------------------------------------------
# Plans
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Plan:
    """An ordered, immutable sequence of actions produced by a planner.

    ``spoken_success``/``spoken_failure`` let the *planner* - which knows the
    intent and its target - phrase the outcome once for the whole plan, rather
    than each action announcing itself.
    """

    actions: tuple[Action, ...] = ()
    intent: str = UNKNOWN_INTENT
    source: str = "rule_based"
    transcript: str = ""
    spoken_success: str = ""
    spoken_failure: str = ""

    def __iter__(self) -> Iterator[Action]:
        return iter(self.actions)

    def __len__(self) -> int:
        return len(self.actions)

    def __bool__(self) -> bool:
        return bool(self.actions)

    @classmethod
    def of(
        cls,
        actions: Sequence[Action],
        *,
        intent: str = UNKNOWN_INTENT,
        source: str = "rule_based",
        transcript: str = "",
        spoken_success: str = "",
        spoken_failure: str = "",
    ) -> Plan:
        return cls(
            actions=tuple(actions),
            intent=intent,
            source=source,
            transcript=transcript,
            spoken_success=spoken_success,
            spoken_failure=spoken_failure,
        )

    @property
    def is_conversational(self) -> bool:
        """True when the plan does nothing but talk.

        "hello" or "what did I just run?" answer themselves, so adding a
        generic "Done." afterwards would be noise.
        """
        return bool(self.actions) and all(
            action.action_type is ActionType.SPEAK for action in self.actions
        )

    @classmethod
    def empty(cls, intent: str = UNKNOWN_INTENT) -> Plan:
        return cls(actions=(), intent=intent)

    def describe(self) -> str:
        """One line per action - used by ``--dry-run`` and the debug log."""
        return "\n".join(
            f"  {index}. {action.action_type}: {action.description}"
            for index, action in enumerate(self.actions, start=1)
        )


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ActionResult:
    """The outcome of executing exactly one :class:`Action`.

    ``message`` is for logs and the console.  ``spoken_success`` and
    ``spoken_failure`` are the *optional* metadata a handler sets when it has
    learned something worth saying out loud - a git branch, a test tally, a
    system reading.  Handlers never speak; the assistant does, and only these
    fields influence what it says.
    """

    action: Action
    success: bool
    message: str = ""
    duration: float = 0.0
    exception: BaseException | None = None
    data: Mapping[str, Any] = field(default_factory=dict)
    spoken_success: str = ""
    spoken_failure: str = ""

    @classmethod
    def ok(
        cls,
        action: Action,
        message: str = "",
        *,
        duration: float = 0.0,
        data: Mapping[str, Any] | None = None,
        spoken: str = "",
    ) -> ActionResult:
        """
        Args:
            spoken: What the assistant should say instead of the generic
                phrasing for this intent.  Set it only when the handler learned
                something the user actually wants to hear.
        """
        return cls(
            action=action,
            success=True,
            message=message,
            duration=duration,
            data=data or {},
            spoken_success=spoken,
        )

    @classmethod
    def fail(
        cls,
        action: Action,
        message: str,
        *,
        exception: BaseException | None = None,
        duration: float = 0.0,
        data: Mapping[str, Any] | None = None,
        spoken: str = "",
    ) -> ActionResult:
        """
        Args:
            spoken: A specific spoken explanation of the failure.  Leave it
                empty to let the assistant phrase it from the intent.
        """
        return cls(
            action=action,
            success=False,
            message=message,
            duration=duration,
            exception=exception,
            data=data or {},
            spoken_failure=spoken,
        )


@dataclass(frozen=True, slots=True)
class ExecutionReport:
    """Aggregated results for a whole plan."""

    results: tuple[ActionResult, ...] = ()
    aborted: bool = False
    duration: float = 0.0

    @property
    def succeeded(self) -> bool:
        return all(result.success for result in self.results) and not self.aborted

    @property
    def failures(self) -> tuple[ActionResult, ...]:
        return tuple(result for result in self.results if not result.success)

    def __len__(self) -> int:
        return len(self.results)

    def __iter__(self) -> Iterator[ActionResult]:
        return iter(self.results)
