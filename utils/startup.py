"""Optional "start with Windows" integration.

A small launcher script is written into the per-user Startup folder, which
Windows runs at sign-in.  A ``.cmd`` file is used rather than a ``.lnk``
shortcut deliberately: shortcuts need COM (``pywin32``) to create, while a
batch file needs nothing, is readable, and is just as easy to remove.

Nothing here runs unless ``windows.start_with_windows`` is enabled, and only
the file Jarvis itself created is ever touched.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from core.logger import get_logger
from core.models import JarvisError

__all__ = [
    "DEFAULT_LAUNCHER_STEM",
    "StartupIntegration",
    "StartupResult",
    "startup_folder",
]

_LOGGER = get_logger(__name__)

#: Fallback launcher name when configuration names nobody.
DEFAULT_LAUNCHER_STEM = "Assistant"

#: Marker identifying a launcher we wrote.  Deliberately constant and free of
#: any assistant name, so renaming the assistant does not orphan the old file:
#: :meth:`StartupIntegration.disable` finds it by marker, not by filename.
_MARKER = ":: Managed launcher - safe to delete to disable autostart"

_TEMPLATE = """\
@echo off
{marker}
cd /d "{project_root}"
start "" {executable} "{entry_point}"
"""


class StartupError(JarvisError):
    """Raised when the Startup folder cannot be read or written."""


@dataclass(frozen=True, slots=True)
class StartupResult:
    """What :class:`StartupIntegration` did."""

    changed: bool
    enabled: bool
    path: Path
    message: str


def startup_folder() -> Path:
    """The current user's Startup folder.

    Uses ``%APPDATA%`` so it works for any user without touching the registry
    or needing administrator rights.
    """
    appdata = os.environ.get("APPDATA")
    if not appdata:  # pragma: no cover - always set on Windows
        raise StartupError("APPDATA is not set; cannot locate the Startup folder")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


@dataclass(frozen=True, slots=True)
class StartupIntegration:
    """Creates and removes the Startup launcher.

    Args:
        project_root: Where ``main.py`` lives.
        folder: Startup folder; injected so tests never touch the real one.
        minimized: Launch with ``pythonw`` (no console window) when true.
    """

    project_root: Path
    folder: Path
    minimized: bool = True
    #: The assistant's display name; the launcher is named after it.
    name: str = DEFAULT_LAUNCHER_STEM
    #: What Windows should launch at sign-in.  Defaults to the CLI
    #: (``main.py``); the desktop tray app passes ``friday_app.py`` instead.
    entry_point: Path | None = None

    @property
    def launcher_path(self) -> Path:
        stem = "".join(
            char for char in self.name if char.isalnum() or char in " -_"
        ).strip()
        return self.folder / f"{stem or DEFAULT_LAUNCHER_STEM}.cmd"

    def _managed_launchers(self) -> list[Path]:
        """Every launcher in the folder that we wrote.

        Found by marker rather than by name, so a launcher written under a
        previous assistant name is still recognised and removed.
        """
        if not self.folder.is_dir():
            return []
        found = []
        for path in sorted(self.folder.glob("*.cmd")):
            try:
                if _MARKER in path.read_text(encoding="utf-8"):
                    found.append(path)
            except OSError:  # pragma: no cover - unreadable file
                continue
        return found

    @property
    def is_enabled(self) -> bool:
        """Whether a launcher of ours is currently installed, under any name."""
        return bool(self._managed_launchers())

    def _executable(self) -> str:
        """``pythonw.exe`` when minimised, so no console window appears."""
        interpreter = Path(sys.executable)
        if not self.minimized:
            return f'"{interpreter}"'
        windowless = interpreter.with_name("pythonw.exe")
        return f'"{windowless if windowless.exists() else interpreter}"'

    def enable(self) -> StartupResult:
        """Install the launcher, or report that it is already installed."""
        path = self.launcher_path
        if self.is_enabled:
            return StartupResult(False, True, path, "Already starting with Windows.")

        content = _TEMPLATE.format(
            marker=_MARKER,
            project_root=self.project_root,
            executable=self._executable(),
            entry_point=self.entry_point or (self.project_root / "main.py"),
        )
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        except OSError as exc:
            raise StartupError(f"Could not write {path}: {exc}") from exc

        _LOGGER.info("Installed the Windows startup launcher at %s", path)
        return StartupResult(
            True, True, path, f"{self.name} will start with Windows ({path})."
        )

    def disable(self) -> StartupResult:
        """Remove our launchers, leaving anyone else's alone."""
        path = self.launcher_path
        managed = self._managed_launchers()

        if not managed:
            if path.exists():
                _LOGGER.warning("Leaving %s alone - we did not create it", path)
                return StartupResult(
                    False, False, path, f"Left {path.name} alone; it is not ours."
                )
            return StartupResult(False, False, path, "Not starting with Windows.")

        for launcher in managed:
            try:
                launcher.unlink()
            except OSError as exc:
                raise StartupError(f"Could not remove {launcher}: {exc}") from exc
            _LOGGER.info("Removed the Windows startup launcher at %s", launcher)

        return StartupResult(
            True, False, path, f"{self.name} will no longer start with Windows."
        )

    def sync(self, *, wanted: bool) -> StartupResult:
        """Make the installed state match configuration."""
        return self.enable() if wanted else self.disable()
