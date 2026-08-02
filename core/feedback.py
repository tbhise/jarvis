"""Centralised spoken feedback.

Every command ends with the assistant saying what happened, and this module is
the only place that decides the words.  Action handlers never speak - they
return results, optionally tagging one with something worth saying - and the
assistant speaks exactly once per turn::

    Voice -> Parser -> Planner -> Executor -> ExecutionReport
                                                  |
                                             FeedbackComposer
                                                  |
                                               Speaker

Phrasing comes from templates in ``settings.yaml`` under ``feedback:``, keyed by
intent *name* first and intent *type* second, so a specific command can have its
own wording while a whole family shares a sensible default.

Precedence for the spoken line, most specific first:

1. a handler's ``spoken_success``/``spoken_failure`` - it learned something real;
2. the plan's message, set by the planner, which knows the intent and target;
3. the configured template for the intent name, then for the intent type;
4. the generic default.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from core.logger import get_logger
from core.models import ExecutionReport, Intent, IntentType, Plan
from utils.config import AppConfig

__all__ = [
    "FeedbackComposer",
    "NullFeedbackComposer",
    "TemplateFeedbackComposer",
    "TurnOutcome",
]

_LOGGER = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class TurnOutcome:
    """Everything the composer needs to describe one turn.

    Attributes:
        command: What the user asked for, normalised.
        intent: The parsed intent, already typed.
        plan: The plan that ran (empty when planning failed).
        report: The execution results (empty when nothing ran).
        reason: A planning error phrased for a human, when planning failed.
        understood: False when the command was never recognised at all.
    """

    command: str
    intent: Intent
    plan: Plan
    report: ExecutionReport
    reason: str = ""
    understood: bool = True

    @property
    def executed(self) -> bool:
        return bool(self.plan) and bool(self.report.results)

    @property
    def succeeded(self) -> bool:
        return (
            self.understood
            and not self.reason
            and bool(self.plan)
            and self.report.succeeded
        )


@runtime_checkable
class FeedbackComposer(Protocol):
    """Turns an outcome into the one line the assistant says."""

    def compose(self, outcome: TurnOutcome) -> str:
        """Return what to say, or an empty string to stay quiet."""


class NullFeedbackComposer:
    """Says nothing.  The default, so the library stays silent unless asked."""

    def compose(self, outcome: TurnOutcome) -> str:
        return ""


class TemplateFeedbackComposer:
    """Phrases outcomes from the configured templates."""

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._settings = config.feedback

    def compose(self, outcome: TurnOutcome) -> str:
        if not self._settings.enabled:
            return ""

        if not outcome.understood:
            return self._unknown(outcome)

        if outcome.reason:
            # Planning errors are already written for a human ("I do not have a
            # project called mainframe"), and they say more than a template
            # could, so they are spoken as they are.
            return self._planning_failure(outcome)

        if not outcome.report.succeeded:
            return self._failure(outcome)

        if outcome.plan.is_conversational:
            # The plan was nothing but speech; it has already answered.
            return ""

        return self._success(outcome)

    # -- the four cases -----------------------------------------------------

    def _unknown(self, outcome: TurnOutcome) -> str:
        return self._format(self._settings.unknown, outcome)

    def _planning_failure(self, outcome: TurnOutcome) -> str:
        reason = outcome.reason.strip()
        if not reason:
            return self._failure(outcome)
        return reason if reason.endswith((".", "!", "?")) else f"{reason}."

    def _success(self, outcome: TurnOutcome) -> str:
        for result in reversed(outcome.report.results):
            if result.spoken_success:
                return result.spoken_success

        if outcome.plan.spoken_success:
            return outcome.plan.spoken_success

        template = self._template(self._settings.success, outcome.intent)
        return self._format(template or self._settings.success_default, outcome)

    def _failure(self, outcome: TurnOutcome) -> str:
        for result in outcome.report.failures:
            if result.spoken_failure:
                return result.spoken_failure

        if outcome.plan.spoken_failure:
            return outcome.plan.spoken_failure

        template = self._template(self._settings.failure, outcome.intent)
        return self._format(template or self._settings.failure_default, outcome)

    # -- helpers ------------------------------------------------------------

    def _template(self, templates: dict[str, str], intent: Intent) -> str:
        """Intent name first, then intent type - specific beats general."""
        by_name = templates.get(intent.name)
        if by_name:
            return by_name
        return templates.get(intent.type.value, "")

    def _format(self, template: str, outcome: TurnOutcome) -> str:
        try:
            return template.format(
                target=self._display_target(outcome.intent),
                command=outcome.command,
                intent=outcome.intent.name,
                reason=outcome.reason,
            ).strip()
        except (KeyError, IndexError):
            # A typo in a configured template must not silence the assistant.
            _LOGGER.warning("Unusable feedback template: %r", template)
            return self._settings.failure_default

    def _display_target(self, intent: Intent) -> str:
        """The target's human name: "VS Code", not "vscode".

        Falls back to what the user actually said, then to the raw key, so a
        template never renders an empty gap.
        """
        key = intent.slot("target")
        spoken = intent.slot("spoken")

        entry = (
            {
                IntentType.OPEN_WEBSITE: self._config.websites,
                IntentType.OPEN_APPLICATION: self._config.applications,
                IntentType.OPEN_PROJECT: self._config.projects,
                IntentType.OPEN_FOLDER: self._config.folders,
                IntentType.OPEN_WORKSPACE: self._config.routines,
            }
            .get(intent.type, {})
            .get(key)
        )

        display = getattr(entry, "display_name", "") if entry is not None else ""
        return display or spoken or key or "that"
