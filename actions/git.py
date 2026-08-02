"""Git handlers.

``git`` is invoked directly as an argument vector - the repository path comes
from ``commands.yaml`` and the subcommands are fixed constants here, so no part
of a git invocation is ever assembled from speech.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from actions.folders import resolve_folder
from core.dispatcher import ExecutionContext
from core.models import Action, ActionResult, ExecutionError
from utils.helpers import truncate

__all__ = ["git_pull", "git_status", "run_git"]

GIT_EXECUTABLE = "git"
_DEFAULT_TIMEOUT = 60.0


def run_git(
    arguments: list[str], cwd: str, *, timeout: float = _DEFAULT_TIMEOUT
) -> subprocess.CompletedProcess[str]:
    """Run one git subcommand in *cwd*.

    Raises:
        ExecutionError: When git is missing or exceeds *timeout*.
    """
    try:
        return subprocess.run(  # noqa: S603 - fixed executable, literal subcommands
            [GIT_EXECUTABLE, *arguments],
            cwd=cwd,
            shell=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ExecutionError("git is not installed or not on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise ExecutionError(f"git {' '.join(arguments)} timed out") from exc


def _repository(action: Action, context: ExecutionContext) -> Path:
    path = resolve_folder(action.require_str("path"), context)
    if not (path / ".git").exists():
        raise ExecutionError(f"{path.name} is not a git repository")
    return path


def git_status(action: Action, context: ExecutionContext) -> ActionResult:
    """Summarise ``git status`` out loud: branch plus how much is uncommitted."""
    path = _repository(action, context)
    project = action.get_str("project", path.name)

    completed = run_git(["status", "--porcelain=v1", "--branch"], str(path))
    if completed.returncode != 0:
        message = f"git status failed: {truncate(completed.stderr, 120)}"
        return ActionResult.fail(action, message, data={"stderr": completed.stderr})

    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    branch_line = lines[0] if lines and lines[0].startswith("##") else "## unknown"
    branch = branch_line.removeprefix("## ").split("...")[0].strip()
    changes = list(lines[1:])

    if not changes:
        message = f"{project} is clean on branch {branch}."
    else:
        noun = "change" if len(changes) == 1 else "changes"
        message = f"{project} has {len(changes)} uncommitted {noun} on branch {branch}."

    # The branch and change count are the point of asking, so they are spoken
    # rather than the generic "Git status completed."
    return ActionResult.ok(
        action,
        message,
        data={"branch": branch, "changes": len(changes), "detail": changes},
        spoken=message,
    )


def git_pull(action: Action, context: ExecutionContext) -> ActionResult:
    """Pull the current branch.  Destructive enough to require confirmation."""
    path = _repository(action, context)
    project = action.get_str("project", path.name)

    completed = run_git(["pull", "--ff-only"], str(path))
    output = (completed.stdout or completed.stderr or "").strip()

    if completed.returncode != 0:
        return ActionResult.fail(
            action,
            f"Pull failed for {project}: {truncate(output, 120)}",
            data={"output": output},
            spoken=f"Sorry, I couldn't pull the latest changes for {project}.",
        )

    if "Already up to date" in output:
        message = f"{project} is already up to date."
    else:
        message = f"Pulled the latest changes for {project}."

    return ActionResult.ok(action, message, data={"output": output}, spoken=message)
