"""The ``speak`` action handler.

Kept as an action (rather than a special case inside the engine) so that plans
remain a complete, serialisable description of everything the assistant does -
including what it says and when.
"""

from __future__ import annotations

from core.dispatcher import ExecutionContext
from core.models import Action, ActionResult

__all__ = ["speak"]


def speak(action: Action, context: ExecutionContext) -> ActionResult:
    """Voice a line of text through the configured speaker."""
    text = action.require_str("text")
    context.speaker.say(text)
    return ActionResult.ok(action, text, data={"text": text})
