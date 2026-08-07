"""What the API needs access to.  Built once by the composition root
(``desktop/app.py`` or a test), then closed over by every router factory -
no global singletons, so each test builds its own isolated app.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from core.config_service import ConfigService
from core.history import CommandHistory, NullCommandHistory
from core.memory import MemoryService
from core.reminders import NullReminderStore, ReminderStore
from core.status import RecordingStatusReporter

if TYPE_CHECKING:  # pragma: no cover - typing only
    from core.assistant import Assistant

__all__ = ["AppState"]


@dataclass
class AppState:
    """Shared handles.  ``assistant_running`` is set by the desktop composition
    root once the voice loop's background thread actually starts; the API can
    be constructed (and tested) with no assistant running at all."""

    config_service: ConfigService
    history: CommandHistory = field(default_factory=NullCommandHistory)
    reminders: ReminderStore = field(default_factory=NullReminderStore)
    #: Defaults to a real service on the shared connection - memory reads
    #: (search, list) are always available even with no assistant running.
    memory: MemoryService | None = None
    assistant_running: bool = False
    #: The live voice loop, once its thread has built one - so shutdown can
    #: stop it cleanly.  ``None`` whenever no assistant is running (including
    #: every API-only test).
    assistant: Assistant | None = None
    #: Whether the dashboard window is currently on screen - set by the
    #: desktop composition root as the window is shown/hidden/minimised.
    #: The floating overlay uses this to stay out of the way when the
    #: dashboard is already showing the same live state.
    dashboard_visible: bool = False
    #: What the assistant has heard lately and what it decided about each -
    #: including the utterances it ignored, which reach the user through no
    #: other path in a windowed app. Written by the voice loop's status
    #: reporter, published by ``/api/home``.
    voice_log: RecordingStatusReporter = field(default_factory=RecordingStatusReporter)

    def __post_init__(self) -> None:
        if self.memory is None:
            self.memory = MemoryService(self.config_service.connection)
