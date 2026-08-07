"""The dashboard landing page: a snapshot of everything at a glance."""

from __future__ import annotations

import psutil
from fastapi import APIRouter

from api.routers.history import _out as history_out
from api.routers.reminders import _out as reminder_out
from api.schemas import HomeStatusOut, VoiceEventOut
from api.state import AppState
from core.models import AssistantState

__all__ = ["build_home_router"]


def build_home_router(state: AppState) -> APIRouter:
    router = APIRouter(prefix="/api/home", tags=["home"])

    @router.get("", response_model=HomeStatusOut)
    def status() -> HomeStatusOut:
        config = state.config_service.config
        speech = config.speech
        speech_engine = (
            speech.recognizer.title()
            if speech.engine == "speech_recognition"
            else speech.engine
        )
        upcoming = sorted(state.reminders.all(), key=lambda r: r.due_at)[:5]
        # No assistant thread (API-only mode, or it has not started yet) is
        # the same thing the dashboard should show as "offline".
        assistant_state = (
            state.assistant.state if state.assistant else AssistantState.OFFLINE
        )

        return HomeStatusOut(
            assistant_name=config.assistant.display_name,
            running=state.assistant_running,
            state=assistant_state.value,
            transcript=state.assistant.last_transcript if state.assistant else "",
            partial=state.assistant.partial_transcript if state.assistant else "",
            response=state.assistant.last_response if state.assistant else "",
            # No assistant means nothing can be heard *or* typed, so False is
            # the honest answer either way.
            voice_input=bool(state.assistant and state.assistant.voice_input),
            conversation=bool(state.assistant and state.assistant.in_conversation),
            voice_engine=config.tts.engine,
            speech_engine=speech_engine,
            planner="Rule Planner",
            # interval=None samples since the previous call instead of
            # sleeping: at the dashboard's poll rate a blocking 0.1s here cost
            # the API thread a ~14% duty cycle doing nothing but waiting.
            cpu_percent=psutil.cpu_percent(interval=None),
            ram_percent=psutil.virtual_memory().percent,
            recent_commands=[history_out(e) for e in state.history.recent(5)],
            voice_log=[
                VoiceEventOut(kind=event.kind, text=event.text, time=event.at.isoformat())
                for event in state.voice_log.recent()
            ],
            upcoming_reminders=[reminder_out(r) for r in upcoming],
            dashboard_visible=state.dashboard_visible,
        )

    return router
