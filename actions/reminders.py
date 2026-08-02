"""Reminder handlers: create, cancel, list, acknowledge.

These are the only four places that touch ``context.reminders`` while
*responding to speech* - every one of them is a validated :class:`Action`
dispatched the same way as any other command.  A reminder *firing* on its own
schedule is different and deliberately does not live here: nobody spoke, so
there is no Action to validate.  That happens centrally in the assistant loop
(:meth:`core.assistant.Assistant._check_reminders`), which is also the only
place that speaks about it - exactly the same centralised-speech rule every
other command follows.
"""

from __future__ import annotations

from core.dispatcher import ExecutionContext
from core.models import Action, ActionResult
from core.reminders import format_interval

__all__ = ["acknowledge_reminder", "cancel_reminder", "create_reminder", "list_reminders"]


def create_reminder(action: Action, context: ExecutionContext) -> ActionResult:
    """ "remind me to drink water every hour"."""
    message = action.require_str("message")
    interval_seconds = action.get_float("interval_seconds", 0.0)

    reminder = context.reminders.create(
        message,
        interval_seconds=interval_seconds,
        retry_seconds=action.get_float(
            "retry_seconds", context.config.reminders.retry_after_seconds
        ),
    )
    interval_text = format_interval(interval_seconds)
    spoken = f"Okay, I will remind you to {message} every {interval_text}."
    return ActionResult.ok(
        action, f"Created reminder {reminder.id}", data={"id": reminder.id}, spoken=spoken
    )


def cancel_reminder(action: Action, context: ExecutionContext) -> ActionResult:
    """ "cancel my water reminder"."""
    spoken_message = action.get_str("message")
    reminder = context.reminders.find_by_message(spoken_message)

    if reminder is None:
        active = context.reminders.all()
        if not active:
            return ActionResult.fail(
                action, "No reminders to cancel", spoken="You don't have any reminders set."
            )
        return ActionResult.fail(
            action,
            f"No reminder matched {spoken_message!r}",
            spoken=f"I don't have a reminder about {spoken_message or 'that'}.",
        )

    context.reminders.cancel(reminder.id)
    return ActionResult.ok(
        action,
        f"Cancelled reminder {reminder.id}",
        data={"id": reminder.id},
        spoken=f"Okay, I won't remind you to {reminder.message} anymore.",
    )


def list_reminders(action: Action, context: ExecutionContext) -> ActionResult:
    """ "what are my reminders?"."""
    active = context.reminders.all()
    if not active:
        return ActionResult.ok(action, "No reminders", spoken="You have no reminders set.")

    descriptions = [reminder.spoken_description() for reminder in active]
    count = len(descriptions)
    noun = "reminder" if count == 1 else "reminders"
    spoken = f"You have {count} {noun}: " + "; ".join(descriptions) + "."
    return ActionResult.ok(
        action,
        f"{count} active reminder(s)",
        data={"reminders": [r.id for r in active]},
        spoken=spoken,
    )


def acknowledge_reminder(action: Action, context: ExecutionContext) -> ActionResult:
    """ "yes" (or "yes to drinking water") - clears a nagging reminder.

    With a specific reminder named, only that one is acknowledged.  A bare
    "yes" acknowledges everything currently waiting - with no way to ask
    "which one?" back, clearing the whole backlog is friendlier than nagging
    forever about reminders the user can no longer address individually.
    """
    spoken_message = action.get_str("message")
    pending = context.reminders.pending_acknowledgement()

    if not pending:
        return ActionResult.fail(
            action,
            "Nothing was waiting on acknowledgement",
            spoken="I don't have anything waiting on you right now.",
        )

    if spoken_message:
        target = context.reminders.find_by_message(spoken_message)
        targets = (target,) if target is not None and target.awaiting_ack else ()
        if not targets:
            return ActionResult.fail(
                action,
                f"No pending reminder matched {spoken_message!r}",
                spoken=f"I don't have a reminder about {spoken_message} waiting on you.",
            )
    else:
        targets = pending

    acknowledged = [
        r for r in (context.reminders.acknowledge(t.id) for t in targets) if r is not None
    ]

    if len(acknowledged) == 1:
        again_in = format_interval(acknowledged[0].interval_seconds)
        spoken = f"Got it. I'll remind you again in {again_in}."
    else:
        spoken = f"Got it, all {len(acknowledged)} acknowledged."

    return ActionResult.ok(
        action,
        f"Acknowledged {len(acknowledged)} reminder(s)",
        data={"ids": [r.id for r in acknowledged]},
        spoken=spoken,
    )
