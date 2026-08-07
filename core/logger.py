"""Centralised logging configuration.

Two rotating files are produced:

``logs/assistant.log``
    Everything at the configured level (default ``INFO``): recognised speech,
    parsed intent, planned actions, execution timings.

``logs/error.log``
    Only ``ERROR`` and above, with full tracebacks, so that failures can be
    triaged without wading through the chatty log.

Configuration is applied once from the composition root (``main.py``); every
other module simply calls :func:`get_logger`.
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - typing only
    from utils.config import LoggingSettings

__all__ = ["LOGGER_NAMESPACE", "configure_logging", "get_logger"]

LOGGER_NAMESPACE = "jarvis"

ASSISTANT_LOG_FILENAME = "assistant.log"
ERROR_LOG_FILENAME = "error.log"

_CONSOLE_FORMAT = "%(levelname)-8s %(name)-22s %(message)s"
_FILE_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)-24s | %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def get_logger(name: str) -> logging.Logger:
    """Return a namespaced logger.

    Args:
        name: Dotted suffix, usually ``__name__`` of the calling module.
    """
    suffix = name.split(".")[-1] if name else "root"
    return logging.getLogger(f"{LOGGER_NAMESPACE}.{suffix}")


def configure_logging(settings: LoggingSettings) -> logging.Logger:
    """Install the file and console handlers for the ``jarvis`` namespace.

    Calling this more than once is safe: existing handlers are removed first so
    that tests and interactive sessions do not accumulate duplicates.

    Returns:
        The configured root logger of the Jarvis namespace.
    """
    log_directory: Path = settings.directory
    log_directory.mkdir(parents=True, exist_ok=True)

    # Imported here rather than at module scope: speech.trace imports this
    # module for get_logger, so a top-level import would be circular.
    from speech.trace import set_voice_trace_enabled

    set_voice_trace_enabled(settings.voice_trace)

    logger = logging.getLogger(LOGGER_NAMESPACE)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    file_formatter = logging.Formatter(_FILE_FORMAT, datefmt=_DATE_FORMAT)

    activity_handler = RotatingFileHandler(
        log_directory / ASSISTANT_LOG_FILENAME,
        maxBytes=settings.max_bytes,
        backupCount=settings.backup_count,
        encoding="utf-8",
    )
    activity_handler.setLevel(settings.level_value)
    activity_handler.setFormatter(file_formatter)
    logger.addHandler(activity_handler)

    error_handler = RotatingFileHandler(
        log_directory / ERROR_LOG_FILENAME,
        maxBytes=settings.max_bytes,
        backupCount=settings.backup_count,
        encoding="utf-8",
    )
    error_handler.setLevel(logging.ERROR)
    error_handler.setFormatter(file_formatter)
    logger.addHandler(error_handler)

    if settings.console:
        console_handler = logging.StreamHandler(stream=sys.stderr)
        console_handler.setLevel(settings.console_level_value)
        console_handler.setFormatter(logging.Formatter(_CONSOLE_FORMAT))
        logger.addHandler(console_handler)

    logger.debug("Logging initialised in %s", log_directory)
    return logger
