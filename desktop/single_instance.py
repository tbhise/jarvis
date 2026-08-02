"""One Friday at a time.

The desktop app is reachable from the Start Menu, a desktop shortcut and the
Startup folder at once, so a second launch is easy to trigger by accident.
Two instances would fight over the same SQLite database, the same API port
and the same microphone - and the second one fails in a confusing place
(a port bind deep inside uvicorn) rather than saying so.

A Windows named mutex is the conventional answer, and it is also what
``installer.iss`` checks to refuse installing over a running copy.
"""

from __future__ import annotations

import sys
from types import TracebackType

from core.logger import get_logger

__all__ = ["MUTEX_NAME", "SingleInstance"]

_LOGGER = get_logger(__name__)

#: Must match the name ``installer.iss`` passes to ``CheckForMutexes``.
MUTEX_NAME = "FridaySingleInstance"

_ERROR_ALREADY_EXISTS = 183


class SingleInstance:
    """Context manager holding the single-instance lock.

    :attr:`already_running` is the answer; acquiring never raises, because
    failing to *check* must not be the reason the app will not start. On any
    platform without the Windows API this is a no-op that always reports the
    instance as unique.
    """

    def __init__(self, name: str = MUTEX_NAME) -> None:
        self._name = name
        self._handle: int | None = None
        self.already_running = False

    def acquire(self) -> bool:
        """Take the lock.  Returns ``True`` when this is the only instance."""
        if sys.platform != "win32":  # pragma: no cover - project targets Windows
            return True
        try:
            import ctypes

            handle = ctypes.windll.kernel32.CreateMutexW(None, False, self._name)
            last_error = ctypes.windll.kernel32.GetLastError()
        except Exception:  # pragma: no cover - defensive
            _LOGGER.debug("Could not create the single-instance mutex", exc_info=True)
            return True

        self._handle = handle or None
        self.already_running = last_error == _ERROR_ALREADY_EXISTS
        return not self.already_running

    def release(self) -> None:
        """Drop the lock.  Safe to call twice, and when never acquired."""
        handle, self._handle = self._handle, None
        if handle is None or sys.platform != "win32":
            return
        try:
            import ctypes

            ctypes.windll.kernel32.ReleaseMutex(handle)
            ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:  # pragma: no cover - defensive
            _LOGGER.debug("Could not release the single-instance mutex", exc_info=True)

    def __enter__(self) -> SingleInstance:
        self.acquire()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.release()
