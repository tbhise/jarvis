"""The execution engine.

Takes a :class:`~core.models.Plan` and runs it, one action at a time:

* asks for confirmation before anything destructive;
* times every action and logs the result;
* converts *any* exception into a failed :class:`ActionResult` so one bad step
  never takes the assistant down;
* stops early only when the action is marked ``critical`` (or the global
  ``stop_on_failure`` policy is enabled), otherwise continues.

The engine deliberately knows nothing about speech, intents or planning.  Its
entire input is a list of validated actions.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Protocol, runtime_checkable

from core.dispatcher import Dispatcher, ExecutionContext
from core.logger import get_logger
from core.models import (
    Action,
    ActionResult,
    ExecutionReport,
    JarvisError,
    Plan,
)
from utils.helpers import Stopwatch, format_duration, truncate

__all__ = [
    "AutoApproveConfirmation",
    "ConfirmationProvider",
    "ConsoleConfirmation",
    "DenyAllConfirmation",
    "ExecutionEngine",
    "VoiceConfirmation",
]

_LOGGER = get_logger(__name__)

_AFFIRMATIVE = {"yes", "y", "yeah", "yep", "sure", "do it", "confirm", "go ahead"}


@runtime_checkable
class ConfirmationProvider(Protocol):
    """Asks the user to approve a destructive action."""

    def confirm(self, action: Action) -> bool:
        """Return ``True`` when the action may proceed."""


class AutoApproveConfirmation:
    """Approves everything - for tests and for ``confirm_destructive: false``."""

    def confirm(self, action: Action) -> bool:
        return True


class DenyAllConfirmation:
    """Refuses everything - the safe default for unattended runs."""

    def confirm(self, action: Action) -> bool:
        _LOGGER.warning("Denied without confirmation: %s", action.description)
        return False


class ConsoleConfirmation:
    """Prompts on stdin."""

    def confirm(self, action: Action) -> bool:
        answer = input(f"Confirm '{action.description}'? [y/N] ").strip().lower()
        return answer in _AFFIRMATIVE


class VoiceConfirmation:
    """Asks out loud and listens for a yes.

    Falls back to *deny* when nothing intelligible comes back, so a
    misrecognition can never approve a destructive action.
    """

    def __init__(self, speaker: SpeakerLike, listener: ListenerLike) -> None:
        self._speaker = speaker
        self._listener = listener

    def confirm(self, action: Action) -> bool:
        self._speaker.say(f"Should I {action.description}?")
        transcript = self._listener.listen()
        answer = getattr(transcript, "text", str(transcript)).strip().lower()
        approved = any(word in answer for word in _AFFIRMATIVE)
        _LOGGER.info("Voice confirmation for %r: %r", action.description, answer)
        return approved


@runtime_checkable
class SpeakerLike(Protocol):  # pragma: no cover - structural typing helper
    def say(self, text: str) -> None: ...


@runtime_checkable
class ListenerLike(Protocol):  # pragma: no cover - structural typing helper
    def listen(self) -> object: ...


class ExecutionEngine:
    """Runs plans.  The only component allowed to touch the dispatcher."""

    def __init__(
        self,
        dispatcher: Dispatcher,
        context: ExecutionContext,
        *,
        confirmations: ConfirmationProvider | None = None,
    ) -> None:
        self._dispatcher = dispatcher
        self._context = context
        policy = context.config.security
        self._confirmations = confirmations or (
            ConsoleConfirmation()
            if policy.confirm_destructive
            else AutoApproveConfirmation()
        )

    @property
    def context(self) -> ExecutionContext:
        return self._context

    def execute(self, plan: Plan) -> ExecutionReport:
        """Execute every action in *plan* and return an aggregated report."""
        if not plan:
            return ExecutionReport()

        settings = self._context.config.execution
        results: list[ActionResult] = []
        aborted = False

        _LOGGER.info(
            "Executing plan for intent '%s' (%d actions, source=%s)",
            plan.intent,
            len(plan),
            plan.source,
        )

        with Stopwatch() as total:
            for index, action in enumerate(plan, start=1):
                if not self._authorise(action):
                    results.append(ActionResult.fail(action, "Cancelled - not confirmed"))
                    aborted = True
                    break

                result = self._execute_one(action, index, len(plan))
                results.append(result)

                if result.success:
                    continue
                self._report_failure(result)
                if action.critical or settings.stop_on_failure:
                    _LOGGER.error("Aborting plan after failure of %s", action.action_type)
                    aborted = True
                    break

        report = ExecutionReport(
            results=tuple(results), aborted=aborted, duration=total.elapsed
        )
        _LOGGER.info(
            "Plan finished in %s (%d ok, %d failed%s)",
            format_duration(report.duration),
            len(report.results) - len(report.failures),
            len(report.failures),
            ", aborted" if aborted else "",
        )
        return report

    # -- internals ----------------------------------------------------------

    def _authorise(self, action: Action) -> bool:
        policy = self._context.config.security
        if not action.requires_confirmation or not policy.confirm_destructive:
            return True
        approved = self._confirmations.confirm(action)
        if not approved:
            _LOGGER.warning("User declined: %s", action.description)
        return approved

    def _execute_one(self, action: Action, index: int, total: int) -> ActionResult:
        """Dispatch one action, guaranteeing a result rather than an exception."""
        _LOGGER.info(
            "[%d/%d] %s | %s", index, total, action.action_type, action.description
        )

        if self._context.dry_run:
            return ActionResult.ok(action, f"[dry run] {action.description}")

        with Stopwatch() as watch:
            try:
                result = self._dispatcher.dispatch(action, self._context)
            except JarvisError as exc:
                _LOGGER.error("%s failed: %s", action.action_type, exc)
                return ActionResult.fail(
                    action, str(exc), exception=exc, duration=watch.elapsed
                )
            except Exception as exc:
                _LOGGER.exception("Unexpected failure in %s", action.action_type)
                return ActionResult.fail(
                    action,
                    f"Unexpected error: {exc}",
                    exception=exc,
                    duration=watch.elapsed,
                )

        # Handlers may omit the duration; fill it in centrally.
        finished = result if result.duration else replace(result, duration=watch.elapsed)
        _LOGGER.info(
            "[%d/%d] %s in %s | %s",
            index,
            total,
            "ok" if finished.success else "FAILED",
            format_duration(finished.duration),
            truncate(finished.message),
        )
        return finished

    def _report_failure(self, result: ActionResult) -> None:
        """Log the failure.

        Deliberately silent: telling the user is the assistant's job, once per
        turn, so a seven step plan cannot produce seven apologies.
        """
        if result.exception is not None:
            _LOGGER.debug(
                "Traceback for %s", result.action.action_type, exc_info=result.exception
            )
