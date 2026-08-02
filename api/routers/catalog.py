"""Generic CRUD for every named catalogue kind: applications, folders,
projects, websites, workspaces, drives.  One router factory instead of six
near-identical routers, since the operations are identical across every
kind - only the shape of ``data`` differs, and that is opaque JSON to this
layer (:class:`~utils.config.AppConfig` is what actually validates it, via
``ConfigService.reload()``).
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from api.schemas import CatalogEntryIn, CatalogEntryOut, EnabledIn
from api.state import AppState
from core.models import ConfigurationError

__all__ = ["build_catalog_router"]


def build_catalog_router(
    state: AppState, *, entity_type: str, prefix: str, tag: str
) -> APIRouter:
    router = APIRouter(prefix=prefix, tags=[tag])
    service = state.config_service

    def _out(key: str, entry: dict) -> CatalogEntryOut:
        return CatalogEntryOut(
            key=key,
            aliases=list(entry.get("aliases", ())),
            enabled=bool(entry.get("enabled", True)),
            data={k: v for k, v in entry.items() if k not in ("aliases", "enabled")},
        )

    @router.get("", response_model=list[CatalogEntryOut])
    def list_entries() -> list[CatalogEntryOut]:
        return [
            _out(key, entry) for key, entry in service.list_catalog(entity_type).items()
        ]

    @router.get("/{key}", response_model=CatalogEntryOut)
    def get_entry(key: str) -> CatalogEntryOut:
        entry = service.get_catalog_entry(entity_type, key)
        if entry is None:
            raise HTTPException(404, f"{tag} '{key}' not found")
        return _out(key, entry)

    @router.put("/{key}", response_model=CatalogEntryOut)
    def upsert_entry(key: str, body: CatalogEntryIn) -> CatalogEntryOut:
        try:
            service.upsert_catalog_entry(
                entity_type,
                key,
                body.data,
                aliases=tuple(body.aliases),
                enabled=body.enabled,
            )
        except ConfigurationError as exc:
            raise HTTPException(400, str(exc)) from exc
        entry = service.get_catalog_entry(entity_type, key)
        assert entry is not None
        return _out(key, entry)

    @router.delete("/{key}")
    def delete_entry(key: str) -> dict[str, bool]:
        removed = service.delete_catalog_entry(entity_type, key)
        if not removed:
            raise HTTPException(404, f"{tag} '{key}' not found")
        return {"deleted": True}

    @router.patch("/{key}/enabled", response_model=CatalogEntryOut)
    def set_enabled(key: str, body: EnabledIn) -> CatalogEntryOut:
        changed = service.set_catalog_enabled(entity_type, key, body.enabled)
        if not changed:
            raise HTTPException(404, f"{tag} '{key}' not found")
        entry = service.get_catalog_entry(entity_type, key)
        assert entry is not None
        return _out(key, entry)

    return router
