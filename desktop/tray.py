"""The Windows system tray icon.

Menu construction (:func:`build_menu`) is a pure function of a
:class:`TrayCallbacks` bundle so it can be unit tested without ever starting
the real OS tray icon loop, which only makes sense inside an interactive
desktop session.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass

import pystray
from PIL import Image

from core.branding import PRODUCT_NAME, VERSION, build_app_icon, build_state_icon
from core.logger import get_logger

__all__ = ["TrayApp", "TrayCallbacks", "build_icon_image", "build_menu"]

_LOGGER = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class TrayCallbacks:
    """What each menu item does.  Supplied by the desktop composition root."""

    on_open_dashboard: Callable[[], None]
    on_reload: Callable[[], None]
    on_exit: Callable[[], None]
    #: Optional: shows the About dialog.  Omitted by callers that do not
    #: have a window to show it in.
    on_about: Callable[[], None] | None = None


def build_icon_image(size: int = 64, *, letter: str = "F") -> Image.Image:
    """The tray glyph: the Friday orb, generated rather than shipped.

    ``letter`` is accepted for backwards compatibility with callers that
    predate the branded icon; the orb carries the identity now, so it is
    ignored rather than stamped over the artwork.
    """
    return build_app_icon(size)


def build_menu(callbacks: TrayCallbacks) -> pystray.Menu:
    """The tray menu.

    "Open Dashboard" is the default item, so a plain left click (not only a
    right click) brings the window back - the behaviour people expect from a
    tray app they minimised.
    """
    items = [
        pystray.MenuItem(
            "Open Dashboard",
            lambda icon, item: callbacks.on_open_dashboard(),
            default=True,
        ),
        pystray.MenuItem("Reload configuration", lambda icon, item: callbacks.on_reload()),
    ]

    if callbacks.on_about is not None:
        items += [
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                f"About {PRODUCT_NAME} {VERSION}", lambda icon, item: callbacks.on_about()
            ),
        ]

    items += [
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Exit", lambda icon, item: callbacks.on_exit()),
    ]
    return pystray.Menu(*items)


class TrayApp:
    """Owns the :class:`pystray.Icon`."""

    def __init__(self, *, title: str, callbacks: TrayCallbacks) -> None:
        # The tooltip carries the version, so "which build is this?" is
        # answerable from a hover without opening the dashboard.
        self._icon = pystray.Icon(
            title,
            build_icon_image(),
            f"{title} {VERSION}",
            menu=build_menu(callbacks),
        )
        self._thread: threading.Thread | None = None

    def run(self) -> None:
        """Block the calling thread pumping tray events.  Call from main()."""
        self._icon.run()

    def run_in_background(self) -> None:
        """Start the tray on a daemon thread instead - lets the main thread
        run something else blocking (the dashboard window's own event loop)."""
        self._thread = threading.Thread(target=self._icon.run, daemon=True, name="tray")
        self._thread.start()

    def set_state(self, state: str, *, frame: int = 0, error: bool = False) -> None:
        """Swap the tray glyph to reflect what the assistant is doing right now.

        Best-effort: a glyph update must never take the tray down.
        """
        try:
            self._icon.icon = build_state_icon(state, frame=frame, error=error)
        except Exception:  # pragma: no cover - platform dependent
            _LOGGER.debug("Could not update tray icon", exc_info=True)

    def notify(self, title: str, message: str) -> None:
        """Best-effort desktop notification; never fatal if unsupported."""
        try:
            self._icon.notify(message, title)
        except (NotImplementedError, OSError):
            _LOGGER.info("Notification (%s): %s", title, message)

    def stop(self) -> None:
        """Remove the icon and let the tray thread finish.

        Guarded on both counts: shutdown can be reached from the tray thread
        itself (the Exit menu item), and stopping an icon that never started
        raises rather than no-opping.
        """
        try:
            self._icon.stop()
        except Exception:  # pragma: no cover - platform dependent
            _LOGGER.debug("Tray icon was already stopped", exc_info=True)

        thread = self._thread
        self._thread = None
        # Never join our own thread - the Exit menu item runs on it.
        if (
            thread is not None
            and thread.is_alive()
            and thread is not threading.current_thread()
        ):
            thread.join(timeout=2.0)
