"""Custom intent definitions - the ``intents:`` catalogue."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from api.schemas import CommandIn, CommandOut
from api.state import AppState
from core.models import ConfigurationError

__all__ = ["build_commands_router"]


def build_commands_router(state: AppState) -> APIRouter:
    router = APIRouter(prefix="/api/commands", tags=["commands"])
    service = state.config_service

    def _out(name: str, data: dict) -> CommandOut:
        return CommandOut(
            name=name,
            patterns=list(data["patterns"]),
            description=data["description"],
            defaults=dict(data["defaults"]),
            type=data.get("type"),
            enabled=bool(data["enabled"]),
        )

    @router.get("", response_model=list[CommandOut])
    def list_commands() -> list[CommandOut]:
        return [_out(name, data) for name, data in service.list_commands().items()]

    @router.put("/{name}", response_model=CommandOut)
    def upsert_command(name: str, body: CommandIn) -> CommandOut:
        try:
            service.upsert_command(
                name,
                patterns=tuple(body.patterns),
                description=body.description,
                defaults=body.defaults,
                type=body.type,
                enabled=body.enabled,
            )
        except ConfigurationError as exc:
            raise HTTPException(400, str(exc)) from exc
        return _out(name, service.list_commands()[name])

    @router.delete("/{name}")
    def delete_command(name: str) -> dict[str, bool]:
        removed = service.delete_command(name)
        if not removed:
            raise HTTPException(404, f"command '{name}' not found")
        return {"deleted": True}

    return router
