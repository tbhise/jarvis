"""The dashboard window: a pywebview shell pointed at the local API/dashboard.

Created once and hidden/shown rather than destroyed and recreated, so
"Open Dashboard" from the tray is instant and state (scroll position, the
current page) survives closing the window.

Window geometry is persisted through a pair of callbacks rather than by
reaching for a store directly - the composition root wires those to
:class:`~core.memory.MemoryService` preferences, and this module stays
testable without a database.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any

import webview

from core.branding import PRODUCT_NAME, about_text
from core.logger import get_logger

__all__ = [
    "MIN_HEIGHT",
    "MIN_WIDTH",
    "WindowGeometry",
    "create_dashboard_window",
    "create_overlay_window",
    "parse_geometry",
    "show_about",
]

_LOGGER = get_logger(__name__)

#: Below this the sidebar and the content column stop coexisting comfortably.
MIN_WIDTH = 960
MIN_HEIGHT = 640

_DEFAULT_WIDTH = 1360
_DEFAULT_HEIGHT = 860


@dataclass(frozen=True, slots=True)
class WindowGeometry:
    """A remembered window size.

    Position is deliberately *not* persisted: a saved x/y can restore the
    window onto a monitor that is no longer attached, leaving it invisible
    with no obvious way back.
    """

    width: int = _DEFAULT_WIDTH
    height: int = _DEFAULT_HEIGHT

    def clamped(self) -> WindowGeometry:
        """Never restore a window too small to use."""
        return WindowGeometry(
            width=max(MIN_WIDTH, int(self.width)),
            height=max(MIN_HEIGHT, int(self.height)),
        )

    def to_json(self) -> str:
        return json.dumps(asdict(self))


def parse_geometry(raw: str | None) -> WindowGeometry:
    """Read back what :meth:`WindowGeometry.to_json` wrote.

    Anything unreadable - absent, truncated, hand-edited, written by a future
    version - falls back to the default size rather than failing to open a
    window at all.
    """
    if not raw:
        return WindowGeometry()
    try:
        data = json.loads(raw)
        return WindowGeometry(
            width=int(data["width"]), height=int(data["height"])
        ).clamped()
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        _LOGGER.debug("Ignoring unreadable window geometry: %r", raw)
        return WindowGeometry()


def create_dashboard_window(
    url: str,
    *,
    title: str = PRODUCT_NAME,
    start_hidden: bool = True,
    geometry: WindowGeometry | None = None,
    on_geometry_change: Callable[[WindowGeometry], None] | None = None,
    on_visibility_change: Callable[[bool], None] | None = None,
    hide_on_close: Callable[[], bool] | None = None,
) -> Any:
    """Create the (initially hidden) dashboard window.

    Closing it via the OS chrome hides it instead of destroying it, so the
    tray's "Open Dashboard" can bring the same window back rather than
    re-creating a fresh webview (and losing whatever page was open).

    ``hide_on_close`` gates that behaviour and MUST return ``False`` once
    the app is genuinely shutting down. pywebview implements
    ``window.destroy()`` as a plain window close, so a handler that always
    cancels the close also cancels ``destroy()`` - the main window never
    closes, ``webview.start()`` never returns, and the process survives the
    tray's Exit as an invisible background task.

    ``on_visibility_change`` fires ``True``/``False`` as the window is
    shown, minimised, restored or hidden - the floating overlay uses this
    (via ``AppState.dashboard_visible``) to stay out of the way while the
    dashboard is already on screen showing the same live state.
    """
    size = (geometry or WindowGeometry()).clamped()

    window = webview.create_window(
        title,
        url,
        width=size.width,
        height=size.height,
        min_size=(MIN_WIDTH, MIN_HEIGHT),
        hidden=start_hidden,
        # Matches the dashboard's --bg-base, so there is no white flash
        # between the window appearing and the first paint.
        background_color="#070B16",
    )

    def _remember_size(width: int, height: int) -> None:
        try:
            on_geometry_change(WindowGeometry(width=int(width), height=int(height)))  # type: ignore[misc]
        except Exception:  # pragma: no cover - persistence is never fatal
            _LOGGER.debug("Could not persist window geometry", exc_info=True)

    def _notify_visibility(visible: bool) -> None:
        if on_visibility_change is None:
            return
        try:
            on_visibility_change(visible)
        except Exception:  # pragma: no cover - never worth taking the app down
            _LOGGER.debug("Visibility callback failed", exc_info=True)

    def _on_closing() -> bool:
        # True cancels the close. During shutdown it must not, or destroy()
        # is cancelled along with it and the process never exits.
        if hide_on_close is not None and not hide_on_close():
            _LOGGER.debug("Dashboard window closing for shutdown")
            return True
        _LOGGER.debug("Dashboard window closed; hiding instead of destroying")
        window.hide()
        _notify_visibility(False)
        return False  # cancel the destroy

    window.events.closing += _on_closing
    if on_geometry_change is not None:
        window.events.resized += _remember_size
    if on_visibility_change is not None:
        window.events.shown += lambda: _notify_visibility(True)
        window.events.minimized += lambda: _notify_visibility(False)
        window.events.restored += lambda: _notify_visibility(True)
        _notify_visibility(not start_hidden)

    return window


def create_overlay_window(url: str, *, title: str = f"{PRODUCT_NAME} overlay") -> Any:
    """The floating voice overlay: a small, frameless, always-on-top window.

    A second window rather than a mode of the dashboard window - it needs to
    float above other apps independently of whether the dashboard is open or
    closed.

    Starts hidden and stays hidden until something is actually happening:
    ``transparent=True`` is requested for when it *is* shown, but WebView2
    (pywebview's Windows backend) does not reliably honour it - a page that
    is merely empty/opacity-0 can still paint as a solid rectangle. Real
    ``window.show()``/``window.hide()`` calls from the desktop composition
    root (see ``_start_state_sync`` in ``desktop/app.py``) are what actually
    keep it off screen while idle; the page's own fade logic underneath is a
    second layer, not the only one.

    True OS-level click-through (letting clicks pass to whatever is behind
    it even while content is drawn) is not something pywebview exposes on
    Windows either; the overlay stays out of the way by being small,
    undraggable and only shown around an actual turn instead.
    """
    return webview.create_window(
        title,
        url,
        width=400,
        height=120,
        frameless=True,
        easy_drag=False,
        on_top=True,
        transparent=True,
        # Fallback for when transparency is not honoured - an intentional
        # dark HUD panel rather than a stray white/black rectangle.
        background_color="#070B16",
        resizable=False,
        hidden=True,
    )


def show_about(window: Any, assistant_name: str = PRODUCT_NAME) -> None:
    """Show the About dialog.

    Best effort: a tray app must not die because a dialog could not open, so
    an unavailable dialog degrades to a log line.
    """
    body = about_text(assistant_name)
    try:
        window.create_confirmation_dialog(f"About {PRODUCT_NAME}", body)
    except Exception:  # pragma: no cover - platform/backend dependent
        _LOGGER.info("About:\n%s", body)
