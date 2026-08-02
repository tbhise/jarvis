"""Action dispatch: :class:`Action` -> the handler that performs it.

The dispatcher is a registry, nothing more.  It owns no business logic; it maps
an :class:`~core.models.ActionType` to exactly one :class:`ActionHandler` and
refuses anything unregistered.  That refusal is the last line of the security
model: even a compromised planner can only name action types that already have
an audited handler.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from core.logger import get_logger
from core.models import Action, ActionResult, ActionType, ExecutionError
from core.reminders import NullReminderStore, ReminderStore
from utils.config import AppConfig
from utils.helpers import ProcessRegistry

if TYPE_CHECKING:  # pragma: no cover - typing only
    from core.learning import LearningService
    from core.memory import MemoryService
    from speech.speak import Speaker

__all__ = [
    "ActionHandler",
    "Dispatcher",
    "ExecutionContext",
    "build_default_dispatcher",
]

_LOGGER = get_logger(__name__)


@dataclass(slots=True)
class ExecutionContext:
    """Everything a handler is allowed to touch.

    Passing this explicitly (instead of reaching for module level singletons)
    keeps handlers pure functions of their inputs and trivially testable.
    """

    config: AppConfig
    speaker: Speaker
    processes: ProcessRegistry = field(default_factory=ProcessRegistry)
    reminders: ReminderStore = field(default_factory=NullReminderStore)
    #: ``None`` when no memory layer is wired in (most tests) - note handlers
    #: report a friendly failure rather than raising.
    memory: MemoryService | None = None
    #: ``None`` when no learning layer is wired in - the "Learning" diagnostics
    #: check reports that rather than failing.
    learning: LearningService | None = None
    dry_run: bool = False
    logger: logging.Logger = field(default_factory=lambda: get_logger("handler"))


@runtime_checkable
class ActionHandler(Protocol):
    """Performs exactly one kind of action."""

    def __call__(self, action: Action, context: ExecutionContext) -> ActionResult:
        """Execute *action* and report the outcome (never raise for expected failures)."""


class Dispatcher:
    """Maps action types to handlers."""

    def __init__(self, handlers: Mapping[ActionType, ActionHandler] | None = None) -> None:
        self._handlers: dict[ActionType, ActionHandler] = dict(handlers or {})

    def register(self, action_type: ActionType, handler: ActionHandler) -> Dispatcher:
        """Register (or replace) the handler for *action_type*.  Chainable."""
        if action_type in self._handlers:
            _LOGGER.debug("Replacing handler for %s", action_type)
        self._handlers[action_type] = handler
        return self

    def supports(self, action_type: ActionType) -> bool:
        return action_type in self._handlers

    @property
    def registered_types(self) -> tuple[ActionType, ...]:
        return tuple(self._handlers)

    def dispatch(self, action: Action, context: ExecutionContext) -> ActionResult:
        """Route *action* to its handler.

        Raises:
            ExecutionError: If no handler is registered for the action type.
                The execution engine converts this into a failed
                :class:`ActionResult`; it is never fatal to the process.
        """
        handler = self._handlers.get(action.action_type)
        if handler is None:
            raise ExecutionError(f"No handler registered for {action.action_type}")
        return handler(action, context)


def build_default_dispatcher() -> Dispatcher:
    """Wire up every built-in handler.

    Handler modules are imported here rather than at module scope: they import
    :class:`ExecutionContext` from this module, and a local import keeps that
    dependency one directional at import time.
    """
    from actions import (
        apps,
        browser,
        diagnostics,
        folders,
        git,
        memory,
        reminders,
        speech,
        terminal,
        workspace,
    )

    return (
        Dispatcher()
        .register(ActionType.OPEN_APPLICATION, apps.open_application)
        .register(ActionType.CLOSE_APPLICATION, apps.close_application)
        .register(ActionType.SYSTEM_STATUS, apps.system_status)
        .register(ActionType.DIAGNOSTICS, diagnostics.diagnostics)
        .register(ActionType.OPEN_FOLDER, folders.open_folder)
        .register(ActionType.OPEN_TERMINAL, terminal.open_terminal)
        .register(ActionType.RUN_COMMAND, terminal.run_command)
        .register(ActionType.RUN_TESTS, terminal.run_tests)
        .register(ActionType.GIT_STATUS, git.git_status)
        .register(ActionType.GIT_PULL, git.git_pull)
        .register(ActionType.OPEN_BROWSER, browser.open_browser)
        .register(ActionType.WAIT_FOR_PORT, workspace.wait_for_port)
        .register(ActionType.SPEAK, speech.speak)
        .register(ActionType.CREATE_REMINDER, reminders.create_reminder)
        .register(ActionType.CANCEL_REMINDER, reminders.cancel_reminder)
        .register(ActionType.LIST_REMINDERS, reminders.list_reminders)
        .register(ActionType.ACKNOWLEDGE_REMINDER, reminders.acknowledge_reminder)
        .register(ActionType.REMEMBER_NOTE, memory.remember_note)
        .register(ActionType.FORGET_NOTE, memory.forget_note)
        .register(ActionType.LIST_NOTES, memory.list_notes)
    )
