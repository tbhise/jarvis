"""The Voice Manager: list installed Piper voices, preview one, select one.

Selecting is an ordinary ``tts`` settings write through ``ConfigService``,
so the change reloads into the running configuration exactly like every
other settings change - no separate apply step, nothing new to persist.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException

from api.schemas import VoiceOut, VoicePreviewRequest, VoiceSelectRequest
from api.state import AppState
from core.logger import get_logger
from core.models import SpeechError
from core.voices import discover_voices

__all__ = ["build_voices_router"]

_LOGGER = get_logger(__name__)

_PREVIEW_TEXT = "Hello, this is how I sound."


def build_voices_router(state: AppState) -> APIRouter:
    router = APIRouter(prefix="/api/voices", tags=["voices"])

    @router.get("", response_model=list[VoiceOut])
    def list_voices() -> list[VoiceOut]:
        config = state.config_service.config
        selected = config.tts.piper.model
        resolved = str(Path(selected).resolve()) if selected else ""
        return [
            VoiceOut(
                path=voice.path,
                name=voice.name,
                display=voice.display,
                usable=voice.usable,
                selected=voice.path == resolved,
            )
            for voice in discover_voices(config)
        ]

    @router.put("/selected", response_model=VoiceOut)
    def select_voice(body: VoiceSelectRequest) -> VoiceOut:
        model = Path(body.path)
        if not model.is_file():
            raise HTTPException(404, f"voice not found: {body.path}")
        if not model.with_suffix(".onnx.json").is_file():
            raise HTTPException(
                400, f"{model.name} has no companion .onnx.json - Piper needs both"
            )

        # Merge into the existing tts section rather than replacing it, so
        # rate/volume/executable survive picking a voice.
        section = state.config_service.get_settings_section("tts")
        piper = {**section.get("piper", {}), "model": str(model.resolve())}
        state.config_service.set_settings_section(
            "tts", {**section, "engine": "piper", "piper": piper}
        )

        return VoiceOut(
            path=str(model.resolve()),
            name=model.stem,
            display=model.stem,
            usable=True,
            selected=True,
        )

    @router.post("/preview")
    def preview_voice(body: VoicePreviewRequest) -> dict[str, bool | str]:
        """Speak a sample line through the given voice, without selecting it."""
        from dataclasses import replace

        from speech.speak import PiperSpeaker

        model = Path(body.path)
        if not model.is_file():
            raise HTTPException(404, f"voice not found: {body.path}")

        config = state.config_service.config
        settings = replace(config.tts.piper, model=str(model.resolve()))
        try:
            PiperSpeaker(settings).say(body.text or _PREVIEW_TEXT)
        except SpeechError as exc:
            # A broken voice or a missing binary is the user's answer here,
            # not a server fault - report it as such rather than a 500.
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:  # pragma: no cover - defensive
            _LOGGER.exception("Voice preview failed")
            raise HTTPException(400, f"preview failed: {exc}") from exc

        return {"ok": True, "spoken": body.text or _PREVIEW_TEXT}

    return router
