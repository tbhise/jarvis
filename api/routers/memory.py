"""Notes, conversations, preferences and facts - the memory layer's API
surface.  Every route goes through :class:`~core.memory.MemoryService`;
nothing here touches SQLite directly.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from api.schemas import (
    ConversationOut,
    FactIn,
    FactOut,
    MemoryDiagnosticsOut,
    NoteIn,
    NoteOut,
    PreferenceIn,
    PreferenceOut,
)
from api.state import AppState
from core.memory import Fact, Note

__all__ = ["build_memory_router"]


def _note_out(note: Note) -> NoteOut:
    return NoteOut(
        id=note.id, text=note.text, created_at=note.created_at, updated_at=note.updated_at
    )


def _fact_out(fact: Fact) -> FactOut:
    return FactOut(
        key=fact.key,
        value=fact.value,
        category=fact.category,
        created_at=fact.created_at,
        updated_at=fact.updated_at,
    )


def build_memory_router(state: AppState) -> APIRouter:
    router = APIRouter(prefix="/api/memory", tags=["memory"])
    memory = state.memory
    assert memory is not None  # AppState.__post_init__ always builds one

    # -- notes ------------------------------------------------------------

    @router.get("/notes", response_model=list[NoteOut])
    def list_notes(q: str | None = Query(default=None)) -> list[NoteOut]:
        return [_note_out(n) for n in memory.list_notes(query=q)]

    @router.post("/notes", response_model=NoteOut)
    def create_note(body: NoteIn) -> NoteOut:
        return _note_out(memory.remember(body.text))

    @router.put("/notes/{note_id}", response_model=NoteOut)
    def update_note(note_id: int, body: NoteIn) -> NoteOut:
        if not memory.update_note(note_id, body.text):
            raise HTTPException(404, f"note {note_id} not found")
        note = next((n for n in memory.list_notes() if n.id == note_id), None)
        assert note is not None
        return _note_out(note)

    @router.delete("/notes/{note_id}")
    def delete_note(note_id: int) -> dict[str, bool]:
        if not memory.delete_note(note_id):
            raise HTTPException(404, f"note {note_id} not found")
        return {"deleted": True}

    # -- conversations (read only - a log, not something you edit) --------

    @router.get("/conversations", response_model=list[ConversationOut])
    def list_conversations(
        q: str | None = Query(default=None), limit: int = Query(default=50, ge=1, le=500)
    ) -> list[ConversationOut]:
        rows = (
            memory.search_conversations(q, limit=limit)
            if q
            else memory.recent_conversations(limit)
        )
        return [ConversationOut(**row) for row in rows]

    # -- preferences --------------------------------------------------------

    @router.get("/preferences", response_model=list[PreferenceOut])
    def list_preferences() -> list[PreferenceOut]:
        return [PreferenceOut(key=k, value=v) for k, v in memory.list_preferences().items()]

    @router.put("/preferences/{key}", response_model=PreferenceOut)
    def set_preference(key: str, body: PreferenceIn) -> PreferenceOut:
        memory.set_preference(key, body.value)
        return PreferenceOut(key=key, value=body.value)

    @router.delete("/preferences/{key}")
    def delete_preference(key: str) -> dict[str, bool]:
        if not memory.delete_preference(key):
            raise HTTPException(404, f"preference {key!r} not found")
        return {"deleted": True}

    # -- facts ("memories") --------------------------------------------------

    @router.get("/facts", response_model=list[FactOut])
    def list_facts(category: str | None = Query(default=None)) -> list[FactOut]:
        return [_fact_out(f) for f in memory.list_facts(category=category)]

    @router.put("/facts/{key}", response_model=FactOut)
    def set_fact(key: str, body: FactIn) -> FactOut:
        return _fact_out(memory.remember_fact(key, body.value, category=body.category))

    @router.delete("/facts/{key}")
    def delete_fact(key: str) -> dict[str, bool]:
        if not memory.forget_fact(key):
            raise HTTPException(404, f"fact {key!r} not found")
        return {"deleted": True}

    # -- diagnostics ----------------------------------------------------------

    @router.get("/diagnostics", response_model=MemoryDiagnosticsOut)
    def diagnostics() -> MemoryDiagnosticsOut:
        return MemoryDiagnosticsOut(**memory.diagnostics_summary())

    return router
