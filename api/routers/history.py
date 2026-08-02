"""Executed command history - read only."""

from __future__ import annotations

from fastapi import APIRouter, Query

from api.schemas import HistoryEntryOut
from api.state import AppState
from core.history import HistoryEntry

__all__ = ["build_history_router"]


def _out(entry: HistoryEntry) -> HistoryEntryOut:
    return HistoryEntryOut(
        time=entry.time,
        command=entry.command,
        success=entry.success,
        intent=entry.intent,
        duration=entry.duration,
        detail=entry.detail,
    )


def build_history_router(state: AppState) -> APIRouter:
    router = APIRouter(prefix="/api/history", tags=["history"])

    @router.get("", response_model=list[HistoryEntryOut])
    def recent(limit: int = Query(default=50, ge=1, le=500)) -> list[HistoryEntryOut]:
        return [_out(entry) for entry in state.history.recent(limit)]

    @router.get("/search", response_model=list[HistoryEntryOut])
    def search(
        q: str, limit: int = Query(default=50, ge=1, le=500)
    ) -> list[HistoryEntryOut]:
        from db.repositories import HistoryRepository

        conn = state.config_service.connection
        rows = HistoryRepository(conn).search(q, limit=limit)
        entries = (HistoryEntry.from_dict(row) for row in rows)
        return [_out(entry) for entry in entries if entry is not None]

    return router
