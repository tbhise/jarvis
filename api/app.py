"""FastAPI application factory.

The only place routers are wired to state.  Everything is local: CORS is
open because the dashboard is a local pywebview window / dev server, never a
public deployment.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from api.routers.assistant import build_assistant_router
from api.routers.catalog import build_catalog_router
from api.routers.commands import build_commands_router
from api.routers.diagnostics import build_diagnostics_router
from api.routers.history import build_history_router
from api.routers.home import build_home_router
from api.routers.learning import build_learning_router
from api.routers.memory import build_memory_router
from api.routers.reminders import build_reminders_router
from api.routers.settings import build_settings_router
from api.routers.voices import build_voices_router
from api.state import AppState
from core.branding import PRODUCT_NAME, VERSION
from utils.config import project_root

__all__ = ["create_app"]

_PLACEHOLDER_HTML = """\
<!doctype html><html><head><title>Friday</title></head>
<body style="font-family: sans-serif; background:#0b0f19; color:#e5e7eb; \
display:flex; align-items:center; justify-content:center; height:100vh; margin:0;">
  <div>
    <h1>Friday backend is running.</h1>
    <p>The dashboard has not been built yet - run the dashboard's build step,
       or open <a href="/api/docs" style="color:#60a5fa;">/api/docs</a> to
       browse the API.</p>
  </div>
</body></html>
"""

#: entity_type -> (URL prefix, tag).
_CATALOG_KINDS = (
    ("application", "/api/applications", "applications"),
    ("folder", "/api/folders", "folders"),
    ("project", "/api/projects", "projects"),
    ("website", "/api/websites", "websites"),
    ("workspace", "/api/workspaces", "workspaces"),
    ("drive", "/api/drives", "drives"),
)


def create_app(state: AppState) -> FastAPI:
    app = FastAPI(
        title=PRODUCT_NAME,
        version=VERSION,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(build_home_router(state))
    app.include_router(build_assistant_router(state))
    app.include_router(build_settings_router(state))
    app.include_router(build_commands_router(state))
    app.include_router(build_reminders_router(state))
    app.include_router(build_history_router(state))
    app.include_router(build_diagnostics_router(state))
    app.include_router(build_memory_router(state))
    app.include_router(build_learning_router(state))
    app.include_router(build_voices_router(state))
    for entity_type, prefix, tag in _CATALOG_KINDS:
        app.include_router(
            build_catalog_router(state, entity_type=entity_type, prefix=prefix, tag=tag)
        )

    @app.get("/api/health")
    def health() -> dict[str, bool]:
        return {"ok": True}

    _mount_dashboard(app)
    return app


def _mount_dashboard(app: FastAPI) -> None:
    """Serve the built dashboard at ``/``, or a placeholder page if it has
    not been built yet - the API is fully usable either way."""
    dist = project_root() / "dashboard" / "dist"
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True), name="dashboard")
        return

    @app.get("/", response_class=HTMLResponse)
    def placeholder() -> str:
        return _PLACEHOLDER_HTML
