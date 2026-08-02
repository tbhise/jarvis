"""Handlers that open folders, in File Explorer or in the editor."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from actions.apps import resolve_executable, spawn_detached
from core.dispatcher import ExecutionContext
from core.models import Action, ActionResult, ExecutionError, SecurityViolationError
from utils.helpers import expand_path, is_within_roots

__all__ = ["open_folder", "resolve_folder"]

EXPLORER = "explorer.exe"


def resolve_folder(raw_path: str, context: ExecutionContext) -> Path:
    """Expand, verify and authorise a folder path.

    Raises:
        SecurityViolationError: When the path escapes ``allowed_path_roots``.
        ExecutionError: When the folder does not exist.
    """
    path = expand_path(raw_path, context.config.root_dir)
    if not is_within_roots(path, context.config.security.allowed_path_roots):
        raise SecurityViolationError(f"Path is outside the allowed roots: {path}")
    if not path.exists():
        raise ExecutionError(f"That folder does not exist: {path}")
    if not path.is_dir():
        raise ExecutionError(f"That is not a folder: {path}")
    return path


def open_folder(action: Action, context: ExecutionContext) -> ActionResult:
    """Open a folder, optionally in a named application.

    With no ``application`` parameter this is File Explorer.  Otherwise the
    application's configured ``open_with`` mode decides *how* it receives the
    folder, which is what lets one action serve editors, shells and Explorer
    alike without any per-application branching here.
    """
    path = resolve_folder(action.require_str("path"), context)
    application = action.get_str("application")

    # `target: editor` is the older spelling; it means "the configured editor".
    if not application and action.get_str("target", "explorer").lower() == "editor":
        application = context.config.workspace.editor

    if application:
        return _open_in_application(action, context, path, application)
    return _open_in_explorer(action, path)


def _open_in_explorer(action: Action, path: Path) -> ActionResult:
    if sys.platform != "win32":  # pragma: no cover - project targets Windows
        raise ExecutionError("Opening File Explorer is supported on Windows only")

    # explorer.exe exits with a non-zero code even on success, so fire and
    # forget rather than inspecting the return code.
    subprocess.Popen(  # noqa: S603 - fixed executable, single validated argument
        [EXPLORER, str(path)],
        shell=False,
        stdin=subprocess.DEVNULL,
    )
    return ActionResult.ok(action, f"Opened {path.name}.", data={"path": str(path)})


def _open_in_application(
    action: Action, context: ExecutionContext, path: Path, name: str
) -> ActionResult:
    """Hand *path* to an application the way that application expects it.

    ``arguments`` appends the path to the command line - what editors and
    Explorer want.  ``working_directory`` starts the process *in* the folder
    with no arguments - what shells and terminals want.  The mode comes from
    configuration, so supporting a new tool never means editing this function.
    """
    application = context.config.applications.get(name) or context.config.find_application(
        name
    )
    if application is None:
        raise ExecutionError(f"'{name}' is not configured in commands.yaml")

    executable = resolve_executable(application)
    argv = [executable, *application.arguments]
    working_directory: str | None = None

    if application.open_with == "working_directory":
        working_directory = str(path)
    else:
        argv.append(str(path))

    process = spawn_detached(
        argv,
        cwd=working_directory,
        # A shell with nowhere to draw itself is no use, so give it a console.
        new_console=application.open_with == "working_directory",
    )
    context.processes.register(f"{application.name}:{path.name}", process)
    return ActionResult.ok(
        action,
        f"Opened {path.name} in {application.display_name}.",
        data={"path": str(path), "pid": process.pid, "application": application.name},
    )
