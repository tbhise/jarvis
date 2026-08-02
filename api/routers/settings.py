"""Settings sections (speech, tts, security, ...) and backup export/import."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException

from api.schemas import (
    ExportRequest,
    ImportRequest,
    MessageOut,
    SettingsSectionIn,
    SettingsSectionOut,
)
from api.state import AppState
from core.models import ConfigurationError

__all__ = ["build_settings_router"]

#: Sections editable through the API - matches db.migration._SETTINGS_SECTIONS.
_SECTIONS = (
    "speech",
    "tts",
    "wake_word",
    "logging",
    "security",
    "execution",
    "workspace",
    "sounds",
    "feedback",
    "windows",
    "reminders",
    "ollama",
)


def build_settings_router(state: AppState) -> APIRouter:
    router = APIRouter(prefix="/api/settings", tags=["settings"])
    service = state.config_service

    @router.get("", response_model=list[SettingsSectionOut])
    def list_sections() -> list[SettingsSectionOut]:
        return [
            SettingsSectionOut(section=name, data=service.get_settings_section(name))
            for name in _SECTIONS
        ]

    @router.get("/{section}", response_model=SettingsSectionOut)
    def get_section(section: str) -> SettingsSectionOut:
        if section not in _SECTIONS:
            raise HTTPException(404, f"unknown settings section '{section}'")
        return SettingsSectionOut(
            section=section, data=service.get_settings_section(section)
        )

    @router.put("/{section}", response_model=SettingsSectionOut)
    def set_section(section: str, body: SettingsSectionIn) -> SettingsSectionOut:
        if section not in _SECTIONS:
            raise HTTPException(404, f"unknown settings section '{section}'")
        try:
            service.set_settings_section(section, body.data)
        except ConfigurationError as exc:
            raise HTTPException(400, str(exc)) from exc
        return SettingsSectionOut(
            section=section, data=service.get_settings_section(section)
        )

    @router.post("/export", response_model=MessageOut)
    def export_config(body: ExportRequest) -> MessageOut:
        service.export_to_yaml(Path(body.target_dir))
        return MessageOut(message=f"Exported to {body.target_dir}")

    @router.post("/import", response_model=MessageOut)
    def import_config(body: ImportRequest) -> MessageOut:
        try:
            service.import_from_yaml(Path(body.source_dir))
        except ConfigurationError as exc:
            raise HTTPException(400, str(exc)) from exc
        return MessageOut(message=f"Imported from {body.source_dir}")

    return router
