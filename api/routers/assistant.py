"""The assistant's identity - and the way to give it a command by typing."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from api.schemas import (
    AssistantIdentityIn,
    AssistantIdentityOut,
    TurnOut,
    TypedCommandIn,
)
from api.state import AppState
from core.assistant import Turn
from core.models import ConfigurationError, JarvisError

__all__ = ["build_assistant_router"]


def _out(turn: Turn) -> TurnOut:
    """Flatten a Turn for the wire.

    ``understood``/``success`` are derived exactly as
    ``Assistant._record`` derives them, so the dashboard and the command
    history can never disagree about whether something worked.
    """
    understood = bool(turn.plan)
    failures = turn.report.failures
    return TurnOut(
        transcript=turn.transcript,
        intent=turn.intent.name,
        understood=understood,
        success=understood and turn.report.succeeded,
        response=turn.response,
        detail=failures[0].message if failures else "",
        actions=len(turn.plan),
        duration=turn.report.duration,
    )


def build_assistant_router(state: AppState) -> APIRouter:
    router = APIRouter(prefix="/api/assistant", tags=["assistant"])
    service = state.config_service

    @router.get("", response_model=AssistantIdentityOut)
    def get_identity() -> AssistantIdentityOut:
        return AssistantIdentityOut(data=service.get_assistant_identity())

    @router.put("", response_model=AssistantIdentityOut)
    def set_identity(body: AssistantIdentityIn) -> AssistantIdentityOut:
        try:
            service.set_assistant_identity(body.data)
        except ConfigurationError as exc:
            raise HTTPException(400, str(exc)) from exc
        return AssistantIdentityOut(data=service.get_assistant_identity())

    @router.get("/running")
    def running() -> dict[str, bool]:
        return {"running": state.assistant_running}

    @router.post("/command", response_model=TurnOut)
    def run_command(body: TypedCommandIn) -> TurnOut:
        """Run a typed command through the same pipeline speech uses.

        Deliberately a plain ``def``: FastAPI runs it on the threadpool, so a
        command that takes seconds does not stall the event loop or the
        dashboard's polling. It blocks until the turn is done - the reply is
        the point - and queues behind any voice turn already in flight
        (``Assistant.handle_command`` holds the turn lock).

        ``learn=False``: teaching an unknown target asks the question out loud
        and listens for the answer on the assistant's own microphone, which
        this thread does not own. ``speak=False``: you typed, so you get text
        back rather than the machine talking at you.
        """
        text = body.text.strip()
        if not text:
            raise HTTPException(422, "A command is required.")
        assistant = state.assistant
        if assistant is None:
            raise HTTPException(503, "The assistant is not running.")
        try:
            turn = assistant.handle_command(text, learn=False, speak=False)
        except JarvisError as exc:
            # Ordinary failures never raise - handle_command speaks them back
            # and returns a Turn. Reaching here means something structural.
            raise HTTPException(500, str(exc)) from exc
        return _out(turn)

    return router
