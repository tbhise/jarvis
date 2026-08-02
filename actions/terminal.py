"""Terminal and command handlers - the most security sensitive module.

Rules enforced here, without exception:

* ``shell=False`` everywhere.  No ``os.system``, no ``eval``, no shell string
  interpolation.
* Only commands whose executable appears in ``security.allowed_commands`` may
  run.  Everything else raises :class:`SecurityViolationError`.
* Shell metacharacters in a command string are rejected outright, even though
  ``shell=False`` would render them harmless - defence in depth against a
  future refactor.
* Working directories must resolve inside ``security.allowed_path_roots``.

Command strings originate in ``commands.yaml`` (``start``/``test_command``) or
from a planner - never directly from a transcript.
"""

from __future__ import annotations

import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from actions.folders import resolve_folder
from core.dispatcher import ExecutionContext
from core.models import Action, ActionResult, ExecutionError, SecurityViolationError
from utils.config import SecuritySettings
from utils.helpers import truncate

__all__ = ["CommandValidator", "open_terminal", "run_command", "run_tests"]

#: Characters that would be meaningful to a shell.  Their presence signals a
#: command that was never meant to run through ``subprocess`` with a list argv.
SHELL_METACHARACTERS = frozenset("&|;<>`$\n\r\t")

_TERMINALS: dict[str, tuple[str, ...]] = {
    "windows_terminal": ("wt.exe",),
    "powershell": ("powershell.exe",),
    "pwsh": ("pwsh.exe",),
    "cmd": ("cmd.exe",),
}


@dataclass(frozen=True, slots=True)
class CommandValidator:
    """Turns a command string into a safe argument vector."""

    security: SecuritySettings

    def validate(self, command: str) -> list[str]:
        """Parse and authorise *command*.

        Returns:
            The argument vector, with ``argv[0]`` resolved to a real
            executable when it can be found on ``PATH``.

        Raises:
            SecurityViolationError: On shell metacharacters or a command that
                is not on the allow list.
            ExecutionError: When the command string is empty or unparsable.
        """
        text = command.strip()
        if not text:
            raise ExecutionError("Empty command")

        illegal = SHELL_METACHARACTERS.intersection(text)
        if illegal:
            raise SecurityViolationError(
                f"Refusing command containing shell metacharacters: {''.join(sorted(illegal))}"
            )

        argv = self._split(text)
        if not argv:
            raise ExecutionError(f"Could not parse command: {command!r}")

        executable = argv[0]
        if not self.security.is_command_allowed(executable):
            raise SecurityViolationError(
                f"'{executable}' is not in security.allowed_commands"
            )

        resolved = shutil.which(executable)
        if resolved:
            argv[0] = resolved
        return argv

    @staticmethod
    def _split(text: str) -> list[str]:
        """Split without POSIX escaping so Windows paths survive intact."""
        try:
            tokens = shlex.split(text, posix=False)
        except ValueError as exc:
            raise ExecutionError(f"Could not parse command: {text!r}") from exc
        return [token.strip('"') for token in tokens if token.strip()]


def _resolve_cwd(action: Action, context: ExecutionContext) -> str:
    raw = action.get_str("cwd") or str(context.config.root_dir)
    return str(resolve_folder(raw, context))


def _first_available(names: tuple[str, ...]) -> str | None:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def open_terminal(action: Action, context: ExecutionContext) -> ActionResult:
    """Open a visible terminal window at a directory.

    Prefers Windows Terminal, falling back to PowerShell when ``wt.exe`` is not
    installed.  An optional ``command`` parameter is validated exactly like
    :func:`run_command` before being handed to the shell.
    """
    if sys.platform != "win32":  # pragma: no cover - project targets Windows
        raise ExecutionError("Opening a terminal is supported on Windows only")

    cwd = _resolve_cwd(action, context)
    preference = action.get_str("terminal") or context.config.workspace.terminal
    argv = _terminal_argv(preference, cwd, action, context)

    from actions.apps import spawn_detached

    process = spawn_detached(argv, cwd=cwd, new_console=True)
    context.processes.register(f"terminal:{Path(cwd).name}", process)
    return ActionResult.ok(
        action, f"Terminal open at {Path(cwd).name}.", data={"pid": process.pid, "cwd": cwd}
    )


def _terminal_argv(
    preference: str, cwd: str, action: Action, context: ExecutionContext
) -> list[str]:
    """Build the argv for the requested terminal, with sensible fallbacks."""
    candidates = _TERMINALS.get(preference.lower(), _TERMINALS["powershell"])
    executable = _first_available(candidates) or _first_available(_TERMINALS["powershell"])
    if executable is None:
        raise ExecutionError("No supported terminal found (wt.exe / powershell.exe)")

    command = action.get_str("command")
    inner: list[str] = []
    if command:
        validator = CommandValidator(context.config.security)
        validator.validate(command)  # authorise before handing it to a shell
        inner = ["-NoExit", "-Command", command]

    name = Path(executable).name.lower()
    if name == "wt.exe":
        shell = _first_available(_TERMINALS["powershell"]) or "powershell.exe"
        return [executable, "-d", cwd, shell, *(inner or ["-NoLogo"])]
    if name in {"powershell.exe", "pwsh.exe"}:
        return [executable, *(inner or ["-NoLogo", "-NoExit"])]
    return [executable, "/K", f"cd /d {cwd}"]


def run_command(action: Action, context: ExecutionContext) -> ActionResult:
    """Run a whitelisted command.

    ``background: true`` starts it in its own console window and returns
    immediately - that is how dev servers are launched, so the user can watch
    the output.  Otherwise the command runs to completion with its output
    captured.
    """
    validator = CommandValidator(context.config.security)
    command = action.require_str("command")
    argv = validator.validate(command)
    cwd = _resolve_cwd(action, context)

    if action.get_bool("background"):
        from actions.apps import spawn_detached

        process = spawn_detached(argv, cwd=cwd, new_console=True)
        label = action.get_str("label", command)
        context.processes.register(label, process)
        context.logger.info("Started '%s' in the background (pid %s)", command, process.pid)
        return ActionResult.ok(
            action, f"Started {command}.", data={"pid": process.pid, "cwd": cwd}
        )

    return _run_foreground(action, context, argv, cwd, command)


def _run_foreground(
    action: Action,
    context: ExecutionContext,
    argv: list[str],
    cwd: str,
    command: str,
) -> ActionResult:
    timeout = action.get_float("timeout", context.config.execution.command_timeout)
    try:
        completed = subprocess.run(  # noqa: S603 - argv validated, shell disabled
            argv,
            cwd=cwd,
            shell=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ExecutionError(f"Command not found: {argv[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise ExecutionError(f"'{command}' timed out after {timeout:.0f}s") from exc

    output = (completed.stdout or "").strip()
    errors = (completed.stderr or "").strip()
    context.logger.debug("%s exited %s\n%s", command, completed.returncode, output)

    data = {"returncode": completed.returncode, "stdout": output, "stderr": errors}
    if completed.returncode != 0:
        return ActionResult.fail(
            action,
            f"{command} failed: {truncate(errors or output, 160)}",
            data=data,
        )
    return ActionResult.ok(action, f"{command} finished.", data=data)


def run_tests(action: Action, context: ExecutionContext) -> ActionResult:
    """Run a project's configured test command and speak the verdict."""
    validator = CommandValidator(context.config.security)
    command = action.require_str("command")
    argv = validator.validate(command)
    cwd = _resolve_cwd(action, context)
    project = action.get_str("project", "the project")

    result = _run_foreground(action, context, argv, cwd, command)
    summary = _summarise_tests(result.data.get("stdout", ""), result.data.get("stderr", ""))

    if result.success:
        message = f"Tests passed for {project}. {summary}".strip()
        return ActionResult.ok(action, message, data=result.data, spoken=message)

    message = f"Tests failed for {project}. {summary}".strip()
    return ActionResult.fail(action, message, data=result.data, spoken=message)


def _summarise_tests(stdout: str, stderr: str) -> str:
    """Pick the most informative line of test output to read aloud."""
    for stream in (stdout, stderr):
        lines = [line.strip() for line in stream.splitlines() if line.strip()]
        for line in reversed(lines):
            if any(
                token in line.lower() for token in ("passed", "failed", "error", "tests")
            ):
                return truncate(line.strip("= "), 100)
    return ""
