"""Hide the console window in normal (tray) mode; leave it alone for
``--debug``, so the same entry point serves both a silent desktop app and a
terminal you can watch while developing.

A no-op away from Windows, since there is nothing to hide.
"""

from __future__ import annotations

import sys

from core.logger import get_logger

__all__ = ["hide_console", "show_console"]

_LOGGER = get_logger(__name__)


def _console_window():
    if sys.platform != "win32":  # pragma: no cover - project targets Windows
        return None
    import ctypes

    handle = ctypes.windll.kernel32.GetConsoleWindow()
    return handle or None


def hide_console() -> None:
    """Hide the console window this process is attached to, if any."""
    handle = _console_window()
    if handle is None:
        return
    import ctypes

    sw_hide = 0
    ctypes.windll.user32.ShowWindow(handle, sw_hide)
    _LOGGER.debug("Console window hidden")


def show_console() -> None:
    """Reveal a previously hidden console window - used by the tray's debug toggle."""
    handle = _console_window()
    if handle is None:
        return
    import ctypes

    sw_show = 5
    ctypes.windll.user32.ShowWindow(handle, sw_show)
    _LOGGER.debug("Console window shown")
