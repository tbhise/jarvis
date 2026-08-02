"""What Friday has taught itself - the Learning dashboard page's API surface.

Read-only plus a single "forget" action: teaching happens by voice (or
``--console``), through :class:`~core.learning.LearningService`'s
search/ask/remember flow.  The dashboard reviews the result and can undo a
mistake, but does not drive the flow itself - there is no question to ask
from a web form that the voice flow does not already ask better.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from api.schemas import LearningDiagnosticsOut, LearningEventOut
from api.state import AppState
from core.learning import LearningEvent, LearningService

__all__ = ["build_learning_router"]


def _event_out(event: LearningEvent) -> LearningEventOut:
    return LearningEventOut(
        kind=event.kind, key=event.key, value=event.value, created_at=event.created_at
    )


def build_learning_router(state: AppState) -> APIRouter:
    router = APIRouter(prefix="/api/learning", tags=["learning"])
    assert state.memory is not None  # AppState.__post_init__ always builds one
    learning = LearningService(state.config_service, state.memory)

    @router.get("/events", response_model=list[LearningEventOut])
    def list_events(kind: str | None = Query(default=None)) -> list[LearningEventOut]:
        return [_event_out(e) for e in learning.list_events(kind=kind)]

    @router.delete("/events/{kind}/{key}")
    def delete_event(kind: str, key: str) -> dict[str, bool]:
        if not learning.forget_event(kind, key):
            raise HTTPException(404, f"{kind} {key!r} not found")
        return {"deleted": True}

    @router.get("/diagnostics", response_model=LearningDiagnosticsOut)
    def diagnostics() -> LearningDiagnosticsOut:
        return LearningDiagnosticsOut(**learning.diagnostics_summary())

    return router
