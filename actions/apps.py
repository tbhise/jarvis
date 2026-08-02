"""Handlers for applications and processes.

Also hosts :func:`resolve_executable`, the single place where a configured
executable name becomes a real path on disk.  Resolution order:

1. an absolute path, used as-is;
2. ``PATH`` lookup (with and without the ``.exe`` suffix);
3. the per-application ``search_paths`` from ``commands.yaml``.

Nothing is ever guessed from a hardcoded install directory in code.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from core.dispatcher import ExecutionContext
from core.models import Action, ActionResult, ExecutionError, SecurityViolationError
from utils.config import ApplicationConfig
from utils.helpers import expand_path, is_within_roots

__all__ = [
    "close_application",
    "open_application",
    "resolve_executable",
    "spawn_detached",
    "system_status",
]

#: Windows creation flags, resolved defensively so the module imports anywhere.
CREATE_NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def resolve_executable(application: ApplicationConfig) -> str:
    """Return an absolute path to the application's executable.

    Raises:
        ExecutionError: When the executable cannot be found anywhere.
    """
    candidate = Path(application.executable).expanduser()

    if candidate.is_absolute():
        if candidate.exists():
            return str(candidate)
        raise ExecutionError(
            f"{application.name}: configured path does not exist: {candidate}"
        )

    for name in (application.executable, candidate.stem):
        found = shutil.which(name)
        if found:
            return found

    for root in application.search_paths:
        probe = root / application.executable
        if probe.exists():
            return str(probe)

    raise ExecutionError(
        f"Could not find {application.executable!r} for '{application.name}'. "
        f"Add its folder to search_paths in commands.yaml."
    )


def spawn_detached(
    argv: list[str],
    *,
    cwd: str | None = None,
    new_console: bool = False,
) -> subprocess.Popen[bytes]:
    """Start a process without blocking the assistant.

    ``shell=False`` always: the argument vector is passed through verbatim, so
    nothing in it is ever interpreted by a shell.
    """
    creationflags = 0
    if sys.platform == "win32":
        creationflags = CREATE_NEW_CONSOLE if new_console else CREATE_NO_WINDOW
    try:
        return subprocess.Popen(  # noqa: S603 - argv is validated, shell is off
            argv,
            cwd=cwd,
            shell=False,
            creationflags=creationflags,
            stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError as exc:
        raise ExecutionError(f"Executable not found: {argv[0]}") from exc
    except OSError as exc:
        raise ExecutionError(f"Could not start {argv[0]}: {exc}") from exc


def _lookup(action: Action, context: ExecutionContext) -> ApplicationConfig:
    name = action.require_str("application")
    application = context.config.applications.get(name) or context.config.find_application(
        name
    )
    if application is None:
        raise ExecutionError(f"Unknown application: {name}")
    return application


def _validated_arguments(action: Action, context: ExecutionContext) -> list[str]:
    """Path-like arguments must stay inside the configured roots."""
    roots = context.config.security.allowed_path_roots
    arguments: list[str] = []
    for raw in action.get_sequence("arguments"):
        looks_like_path = any(marker in raw for marker in (":\\", ":/", "/", "\\"))
        if looks_like_path and not is_within_roots(expand_path(raw), roots):
            raise SecurityViolationError(
                f"Refusing to pass a path outside the allowed roots: {raw}"
            )
        arguments.append(raw)
    return arguments


def open_application(action: Action, context: ExecutionContext) -> ActionResult:
    """Launch a configured application, optionally with arguments."""
    application = _lookup(action, context)
    executable = resolve_executable(application)
    argv = [executable, *application.arguments, *_validated_arguments(action, context)]

    context.logger.debug("Launching %s", argv)
    process = spawn_detached(argv)
    context.processes.register(f"app:{application.name}", process)
    # No `spoken=`: the assistant phrases this one from the intent, which is
    # how "open vs code" becomes "VS Code has been opened."
    return ActionResult.ok(
        action,
        f"Opened {application.display_name}.",
        data={"pid": process.pid, "executable": executable},
    )


def close_application(action: Action, context: ExecutionContext) -> ActionResult:
    """Terminate every process matching the application's process name.

    Destructive, so the planner marks it ``requires_confirmation``.
    """
    application = _lookup(action, context)
    target = (application.process_name or Path(application.executable).name).lower()

    try:
        import psutil
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise ExecutionError("psutil is required to close applications") from exc

    terminated: list[int] = []
    for process in psutil.process_iter(["name", "pid"]):
        try:
            name = (process.info.get("name") or "").lower()
            if name != target:
                continue
            process.terminate()
            terminated.append(int(process.info["pid"]))
        except (psutil.NoSuchProcess, psutil.AccessDenied):  # pragma: no cover
            continue

    if not terminated:
        return ActionResult.fail(
            action,
            f"{application.display_name} is not running.",
            spoken=f"{application.display_name} was not running.",
        )

    psutil.wait_procs(
        [psutil.Process(pid) for pid in terminated if psutil.pid_exists(pid)], timeout=5
    )
    message = f"Closed {application.display_name}."
    return ActionResult.ok(action, message, data={"pids": terminated})


def system_status(action: Action, context: ExecutionContext) -> ActionResult:
    """Report CPU, memory and disk usage out loud."""
    try:
        import psutil
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise ExecutionError("psutil is required for system status") from exc

    cpu = psutil.cpu_percent(interval=0.3)
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage(str(Path(context.config.root_dir.anchor or "/")))

    message = (
        f"CPU at {cpu:.0f} percent. "
        f"Memory at {memory.percent:.0f} percent, "
        f"{memory.available / 1_073_741_824:.1f} gigabytes free. "
        f"Disk {disk.percent:.0f} percent used."
    )
    # The reading *is* the answer, so it becomes what the assistant says.
    return ActionResult.ok(
        action,
        message,
        data={"cpu": cpu, "memory_percent": memory.percent, "disk_percent": disk.percent},
        spoken=message,
    )
