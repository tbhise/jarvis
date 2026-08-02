"""Note handlers: remember, forget, list.

The only three places that touch ``context.memory`` in response to speech -
everything else about memory (conversation logging, recency tracking) is
recorded centrally by the assistant loop itself
(:meth:`core.assistant.Assistant._finish`), the same rule reminders and
history already follow.
"""

from __future__ import annotations

from core.dispatcher import ExecutionContext
from core.models import Action, ActionResult

__all__ = ["forget_note", "list_notes", "remember_note"]


def remember_note(action: Action, context: ExecutionContext) -> ActionResult:
    """ "remember my VPS IP is 1.2.3.4"."""
    if context.memory is None:
        return ActionResult.fail(action, "No memory layer configured")

    text = action.require_str("text")
    note = context.memory.remember(text)
    return ActionResult.ok(
        action,
        f"Remembered note {note.id}",
        data={"id": note.id},
        spoken="Got it, I'll remember that.",
    )


def forget_note(action: Action, context: ExecutionContext) -> ActionResult:
    """ "forget my VPS IP"."""
    if context.memory is None:
        return ActionResult.fail(action, "No memory layer configured")

    query = action.require_str("text")
    note = context.memory.forget(query)
    if note is None:
        return ActionResult.fail(
            action,
            f"No note matched {query!r}",
            spoken=f"I don't have a note about {query}.",
        )
    return ActionResult.ok(
        action,
        f"Forgot note {note.id}",
        data={"id": note.id},
        spoken="Okay, I've forgotten that.",
    )


def list_notes(action: Action, context: ExecutionContext) -> ActionResult:
    """ "what do you remember?" / "list my memories"."""
    if context.memory is None:
        return ActionResult.fail(action, "No memory layer configured")

    notes = context.memory.list_notes(limit=10)
    if not notes:
        return ActionResult.ok(
            action, "No notes", spoken="I don't have anything remembered yet."
        )

    count = len(notes)
    noun = "thing" if count == 1 else "things"
    spoken = f"I remember {count} {noun}: " + "; ".join(n.text for n in notes) + "."
    return ActionResult.ok(
        action, f"{count} note(s)", data={"notes": [n.id for n in notes]}, spoken=spoken
    )
