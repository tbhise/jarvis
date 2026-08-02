"""Workspace readiness handlers.

The only interesting one is :func:`wait_for_port`, which replaces the usual
``time.sleep(10)`` after starting a dev server with an actual readiness probe:
poll the TCP port until it accepts connections, or until the timeout expires.
A server that boots in two seconds costs two seconds.
"""

from __future__ import annotations

from core.dispatcher import ExecutionContext
from core.models import Action, ActionResult, ParameterError
from utils.helpers import format_duration, is_port_open
from utils.helpers import wait_for_port as poll_port

__all__ = ["wait_for_port"]


def wait_for_port(action: Action, context: ExecutionContext) -> ActionResult:
    """Block until ``host:port`` accepts a TCP connection.

    A timeout is reported as a *failure* but is deliberately non critical: the
    browser step that follows is still worth attempting, and the user hears
    what happened.
    """
    settings = context.config.execution
    port = action.get_int("port")
    if port is None:
        raise ParameterError("wait_for_port requires a 'port' parameter")

    host = action.get_str("host") or settings.port_host
    timeout = action.get_float("timeout", settings.port_wait_timeout)
    interval = action.get_float("interval", settings.port_poll_interval)
    label = action.get_str("label") or f"port {port}"

    context.logger.info("Waiting up to %.0fs for %s:%d", timeout, host, port)

    if is_port_open(host, port):
        return ActionResult.ok(action, f"{label} is already up.", data={"port": port})

    opened = poll_port(host, port, timeout=timeout, interval=interval)
    if not opened:
        return ActionResult.fail(
            action,
            f"{label} did not come up within {format_duration(timeout)}.",
            data={"port": port, "host": host},
        )
    return ActionResult.ok(action, f"{label} is up.", data={"port": port, "host": host})
