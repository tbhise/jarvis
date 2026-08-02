"""Self diagnostics, reused from the voice command plus two dashboard-only
checks (database, reminder engine) that have no equivalent spoken command.
"""

from __future__ import annotations

from fastapi import APIRouter

from actions.diagnostics import Check, collect_diagnostics
from api.schemas import DiagnosticsCheckOut, DiagnosticsReportOut
from api.state import AppState
from core.dispatcher import ExecutionContext
from core.learning import LearningService
from core.logger import get_logger
from speech.speak import NullSpeaker

__all__ = ["build_diagnostics_router"]


def _database_check(state: AppState) -> Check:
    path = state.config_service.db_path
    if not path.is_file():
        return Check("Database", False, f"{path} does not exist")
    return Check("Database", True, f"{path} ({path.stat().st_size} bytes)")


def _reminder_engine_check(state: AppState) -> Check:
    config = state.config_service.config
    if not config.reminders.enabled:
        return Check("Reminder engine", True, "disabled in settings")
    active = len(state.reminders.all())
    return Check("Reminder engine", True, f"{active} active reminder(s)")


def build_diagnostics_router(state: AppState) -> APIRouter:
    router = APIRouter(prefix="/api/diagnostics", tags=["diagnostics"])

    @router.get("", response_model=DiagnosticsReportOut)
    def diagnostics() -> DiagnosticsReportOut:
        context = ExecutionContext(
            config=state.config_service.config,
            speaker=NullSpeaker(),
            memory=state.memory,
            learning=(
                LearningService(state.config_service, state.memory)
                if state.memory
                else None
            ),
            logger=get_logger("api"),
        )
        report = collect_diagnostics(context)
        checks = [*report.checks, _database_check(state), _reminder_engine_check(state)]
        return DiagnosticsReportOut(
            healthy=all(c.ok for c in checks),
            checks=[
                DiagnosticsCheckOut(name=c.name, ok=c.ok, detail=c.detail) for c in checks
            ],
        )

    return router
