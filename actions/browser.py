"""Browser handlers.

URLs are validated against ``security.allowed_url_schemes`` before anything is
launched, so a malformed or hostile scheme (``file:``, ``javascript:``) can
never reach the operating system.
"""

from __future__ import annotations

import re
import webbrowser
from urllib.parse import urlparse

from core.dispatcher import ExecutionContext
from core.models import Action, ActionResult, ExecutionError, SecurityViolationError

__all__ = ["open_browser", "validate_url"]

#: ``host``, ``host:port`` or ``host:port/path`` with no scheme.  Deliberately
#: strict: ``javascript:alert(1)`` must NOT look like a bare host, so the part
#: after the colon has to be a port number.
_BARE_HOST_RE = re.compile(r"^[A-Za-z0-9._-]+(:\d+)?(/.*)?$")


def validate_url(url: str, allowed_schemes: tuple[str, ...]) -> str:
    """Normalise and authorise a URL.

    Bare hosts such as ``localhost:8000`` are upgraded to ``http://`` because
    that is how they are usually written in configuration.
    """
    candidate = url.strip()
    if not candidate:
        raise ExecutionError("No URL to open")

    if "://" not in candidate and _BARE_HOST_RE.match(candidate):
        candidate = f"http://{candidate}"

    parsed = urlparse(candidate)

    if parsed.scheme.lower() not in {scheme.lower() for scheme in allowed_schemes}:
        raise SecurityViolationError(
            f"URL scheme '{parsed.scheme}' is not allowed by security.allowed_url_schemes"
        )
    if not parsed.netloc:
        raise ExecutionError(f"Malformed URL: {url}")
    return candidate


def open_browser(action: Action, context: ExecutionContext) -> ActionResult:
    """Open a URL.

    Uses the configured ``browser`` application when one exists in
    ``commands.yaml``, otherwise the system default via :mod:`webbrowser`.
    """
    url = validate_url(
        action.require_str("url"), context.config.security.allowed_url_schemes
    )
    application = context.config.applications.get(action.get_str("application", "browser"))

    if application is not None:
        from actions.apps import resolve_executable, spawn_detached

        executable = resolve_executable(application)
        process = spawn_detached([executable, *application.arguments, url])
        context.processes.register(f"browser:{url}", process)
        return ActionResult.ok(
            action, f"Opened {url}.", data={"url": url, "pid": process.pid}
        )

    if not webbrowser.open(url, new=2):
        raise ExecutionError(f"No browser available to open {url}")
    return ActionResult.ok(action, f"Opened {url}.", data={"url": url})
