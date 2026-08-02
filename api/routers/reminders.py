"""Reminders: the live, mutable store - not part of ``AppConfig``."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from api.schemas import ReminderCreate, ReminderOut
from api.state import AppState
from core.reminders import Reminder

__all__ = ["build_reminders_router"]


def _out(reminder: Reminder) -> ReminderOut:
    return ReminderOut(
        id=reminder.id,
        message=reminder.message,
        interval_seconds=reminder.interval_seconds,
        retry_seconds=reminder.retry_seconds,
        created_at=reminder.created_at,
        due_at=reminder.due_at,
        awaiting_ack=reminder.awaiting_ack,
        fire_count=reminder.fire_count,
        spoken_description=reminder.spoken_description(),
    )


def build_reminders_router(state: AppState) -> APIRouter:
    router = APIRouter(prefix="/api/reminders", tags=["reminders"])
    store = state.reminders

    @router.get("", response_model=list[ReminderOut])
    def list_reminders() -> list[ReminderOut]:
        return [_out(r) for r in store.all()]

    @router.post("", response_model=ReminderOut)
    def create_reminder(body: ReminderCreate) -> ReminderOut:
        retry_seconds = body.retry_seconds
        if retry_seconds is None:
            retry_seconds = state.config_service.config.reminders.retry_after_seconds
        reminder = store.create(
            body.message,
            interval_seconds=body.interval_seconds,
            retry_seconds=retry_seconds,
        )
        return _out(reminder)

    @router.delete("/{reminder_id}")
    def delete_reminder(reminder_id: str) -> dict[str, bool]:
        removed = store.cancel(reminder_id)
        if not removed:
            raise HTTPException(404, f"reminder '{reminder_id}' not found")
        return {"deleted": True}

    @router.post("/{reminder_id}/acknowledge", response_model=ReminderOut)
    def acknowledge_reminder(reminder_id: str) -> ReminderOut:
        updated = store.acknowledge(reminder_id)
        if updated is None:
            raise HTTPException(404, f"reminder '{reminder_id}' not found")
        return _out(updated)

    return router
