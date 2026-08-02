"""The assistant's identity: name, wake words, greetings."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from api.schemas import AssistantIdentityIn, AssistantIdentityOut
from api.state import AppState
from core.models import ConfigurationError

__all__ = ["build_assistant_router"]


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

    return router
