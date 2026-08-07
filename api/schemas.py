"""Pydantic request/response models.  No behaviour lives here - only shape."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class CatalogEntryIn(BaseModel):
    data: dict[str, Any] = Field(default_factory=dict)
    aliases: list[str] = Field(default_factory=list)
    enabled: bool = True


class CatalogEntryOut(BaseModel):
    key: str
    data: dict[str, Any]
    aliases: list[str]
    enabled: bool


class EnabledIn(BaseModel):
    enabled: bool


class CommandIn(BaseModel):
    patterns: list[str]
    description: str = ""
    defaults: dict[str, str] = Field(default_factory=dict)
    type: str | None = None
    enabled: bool = True


class CommandOut(BaseModel):
    name: str
    patterns: list[str]
    description: str
    defaults: dict[str, str]
    type: str | None
    enabled: bool


class SettingsSectionOut(BaseModel):
    section: str
    data: dict[str, Any]


class SettingsSectionIn(BaseModel):
    data: dict[str, Any]


class AssistantIdentityOut(BaseModel):
    data: dict[str, Any]


class AssistantIdentityIn(BaseModel):
    data: dict[str, Any]


class ReminderCreate(BaseModel):
    message: str
    interval_seconds: float = Field(gt=0)
    retry_seconds: float | None = Field(default=None, gt=0)


class ReminderOut(BaseModel):
    id: str
    message: str
    interval_seconds: float
    retry_seconds: float
    created_at: str
    due_at: str
    awaiting_ack: bool
    fire_count: int
    spoken_description: str


class HistoryEntryOut(BaseModel):
    time: str
    command: str
    success: bool
    intent: str
    duration: float
    detail: str


class DiagnosticsCheckOut(BaseModel):
    name: str
    ok: bool
    detail: str


class DiagnosticsReportOut(BaseModel):
    healthy: bool
    checks: list[DiagnosticsCheckOut]


class TypedCommandIn(BaseModel):
    """A command typed into the dashboard rather than spoken."""

    #: Whitespace-only is rejected by the router so the message is ours.
    text: str = Field(min_length=1, max_length=500)


class TurnOut(BaseModel):
    """One completed turn, as ``core.assistant.Turn`` reports it.

    Returned with 200 even when the command failed: a command that ran and
    did not work is a result, not a transport error.
    """

    #: The command as the assistant received it.
    transcript: str
    intent: str
    #: A plan was produced - i.e. the command was understood at all.
    understood: bool
    #: Understood *and* every action succeeded.
    success: bool
    #: What the assistant said, or would have said had it been speaking.
    response: str
    #: The first failure message; "" when nothing failed.
    detail: str
    #: How many actions the plan contained.
    actions: int
    duration: float


class VoiceEventOut(BaseModel):
    """One utterance and the verdict the assistant reached about it."""

    #: heard | ignored | command | warning. `ignored` is the interesting one -
    #: it means the words were understood but not addressed to the assistant.
    kind: str
    text: str
    time: str


class HomeStatusOut(BaseModel):
    assistant_name: str
    running: bool
    #: idle | listening | thinking | executing | speaking | offline - see
    #: core.models.AssistantState. Drives the dashboard Orb in real time.
    state: str
    #: True while follow-up commands are accepted without the wake word.
    conversation: bool
    #: The last utterance transcribed ("" before anything is heard), set once
    #: per turn when decoding completes.
    transcript: str
    #: Interim text while a streaming recogniser is mid-phrase; "" otherwise,
    #: and superseded by `transcript` when the phrase completes.
    partial: str
    #: The last thing the assistant said back, spoken or typed; "" before the
    #: first exchange.
    response: str
    #: False when there is no microphone and commands must be typed. A mode,
    #: not a state - a text-only assistant still reports `executing` while it
    #: works. The dashboard uses this to say "text only" rather than showing a
    #: microphone that will never hear anything.
    voice_input: bool
    voice_engine: str
    speech_engine: str
    planner: str
    cpu_percent: float
    ram_percent: float
    recent_commands: list[HistoryEntryOut]
    #: Recent utterances with their verdicts, newest last - including the ones
    #: that were heard and then ignored, which appear nowhere else.
    voice_log: list[VoiceEventOut]
    upcoming_reminders: list[ReminderOut]
    #: True while the dashboard window is on screen - the floating overlay
    #: hides itself rather than duplicate what the dashboard already shows.
    dashboard_visible: bool


class ExportRequest(BaseModel):
    target_dir: str


class ImportRequest(BaseModel):
    source_dir: str


class MessageOut(BaseModel):
    message: str


class NoteOut(BaseModel):
    id: int
    text: str
    created_at: str
    updated_at: str


class NoteIn(BaseModel):
    text: str


class ConversationOut(BaseModel):
    time: str
    transcript: str
    response: str
    intent: str


class PreferenceIn(BaseModel):
    value: str


class PreferenceOut(BaseModel):
    key: str
    value: str


class FactIn(BaseModel):
    value: str
    category: str = "general"


class FactOut(BaseModel):
    key: str
    value: str
    category: str
    created_at: str
    updated_at: str


class MemoryDiagnosticsOut(BaseModel):
    conversation_count: int
    note_count: int
    memory_count: int
    storage_bytes: int
    indexes_ok: bool


class LearningEventOut(BaseModel):
    kind: str
    key: str
    value: str
    created_at: str


class LearningDiagnosticsOut(BaseModel):
    enabled: bool
    counts: dict[str, int]
    total: int


class VoiceOut(BaseModel):
    path: str
    name: str
    display: str
    #: False when the companion .onnx.json is missing - Piper needs both.
    usable: bool
    selected: bool


class VoiceSelectRequest(BaseModel):
    path: str


class VoicePreviewRequest(BaseModel):
    path: str
    text: str = ""
