"""A local Ollama daemon as the LLM planner's backend.

::

    POST http://localhost:11434/api/chat
    {
      "model": "qwen3:4b",
      "stream": false,
      "format": "json",
      "options": {"temperature": 0.0},
      "keep_alive": "5m",
      "messages": [
        {"role": "system", "content": PLANNER_SYSTEM_PROMPT},
        {"role": "user",   "content": build_user_prompt(intent, config)}
      ]
    }

``format: json`` and ``temperature: 0`` matter: the planner needs
deterministic, parseable output, not creative prose.

Everything third party (``requests``) is imported lazily, so importing this
module never requires it to be installed - matching every other optional
backend in :mod:`speech`.  ``is_available`` never raises: a daemon that is
disabled, unreachable, or missing the configured model is simply "not
available", which is what lets :class:`~core.planner.FallbackPlanner`
degrade to rule based planning with no special casing.
"""

from __future__ import annotations

import time
from typing import Any

from core.logger import get_logger
from utils.config import OllamaSettings
from utils.helpers import truncate

__all__ = ["OllamaClient", "OllamaSettings"]

_LOGGER = get_logger(__name__)

CHAT_ENDPOINT = "/api/chat"
TAGS_ENDPOINT = "/api/tags"

#: Total attempts for a chat request - one original plus this many retries,
#: and only for the connection failures that are plausibly transient.  A
#: timeout is not retried: it already spent the full budget once, and voice
#: latency has a ceiling.
_MAX_ATTEMPTS = 2
_RETRY_DELAY_SECONDS = 0.5

#: Availability checks use their own short timeout, independent of
#: ``settings.timeout`` (which is sized for a full generation) - so a dead
#: host never stalls the assistant loop for the configured chat timeout just
#: to answer "is anyone home?".
_AVAILABILITY_TIMEOUT_SECONDS = 5.0


class OllamaClient:
    """Satisfies :class:`~llm.planner.LLMClient` over Ollama's HTTP API."""

    def __init__(self, settings: OllamaSettings | None = None) -> None:
        self._settings = settings or OllamaSettings()
        self._session: Any | None = None

    @property
    def settings(self) -> OllamaSettings:
        return self._settings

    def _get_session(self) -> Any:
        """Build the ``requests.Session`` once and reuse it - connection
        pooling, not a new TCP handshake per utterance."""
        if self._session is None:
            import requests

            self._session = requests.Session()
        return self._session

    def is_available(self) -> bool:
        """Cheap when disabled (no network at all); otherwise a real,
        short-timeout reachability check that also confirms the configured
        model is installed."""
        available, _ = self.describe_availability()
        return available

    def describe_availability(self) -> tuple[bool, str]:
        """Like :meth:`is_available`, but with a human readable reason -
        what :mod:`actions.diagnostics` shows, where the detail is worth the
        extra HTTP round trip a plain ``bool`` would not justify."""
        if not self._settings.enabled:
            return False, "disabled in settings"

        try:
            import requests

            session = self._get_session()
        except ImportError:
            return False, "the 'requests' package is not installed"

        started = time.monotonic()
        try:
            response = session.get(
                f"{self._settings.host}{TAGS_ENDPOINT}",
                timeout=min(self._settings.timeout, _AVAILABILITY_TIMEOUT_SECONDS),
            )
            response.raise_for_status()
            payload = response.json()
        except requests.exceptions.RequestException as exc:
            return (
                False,
                f"unreachable at {self._settings.host} ({truncate(str(exc), 100)})",
            )
        except ValueError:
            return False, f"{self._settings.host} did not return valid JSON"
        elapsed_ms = round((time.monotonic() - started) * 1000)

        names = {str(item.get("name", "")) for item in payload.get("models", [])}
        wanted = self._settings.model
        installed = wanted in names or any(
            name.split(":")[0] == wanted.split(":")[0] for name in names
        )
        if installed:
            return (
                True,
                f"reachable at {self._settings.host} ({elapsed_ms} ms), "
                f"model {wanted!r} installed",
            )
        return (
            False,
            f"reachable at {self._settings.host} ({elapsed_ms} ms), "
            f"but model {wanted!r} is not installed",
        )

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        """Ask the model for a completion.  Raises on any failure - the
        caller (:class:`~llm.planner.LLMPlanner`) turns that into a friendly
        spoken message rather than a traceback."""
        try:
            import requests
        except ImportError as exc:
            raise RuntimeError(
                "requests is not installed. Run: pip install -r requirements.txt"
            ) from exc

        payload = {
            "model": self._settings.model,
            "stream": False,
            "format": "json",
            "options": {"temperature": self._settings.temperature},
            "keep_alive": self._settings.keep_alive,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        session = self._get_session()

        last_error: Exception | None = None
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                response = session.post(
                    f"{self._settings.host}{CHAT_ENDPOINT}",
                    json=payload,
                    timeout=self._settings.timeout,
                )
                response.raise_for_status()
                data = response.json()
                return str(data.get("message", {}).get("content", ""))
            except requests.exceptions.ConnectionError as exc:
                last_error = exc
                if attempt < _MAX_ATTEMPTS:
                    _LOGGER.debug(
                        "Ollama connection failed (attempt %d/%d), retrying: %s",
                        attempt,
                        _MAX_ATTEMPTS,
                        exc,
                    )
                    time.sleep(_RETRY_DELAY_SECONDS)
                    continue
            except requests.exceptions.RequestException as exc:
                # Timeouts and HTTP errors are not retried - they already
                # spent (or reflect) the configured budget once.
                last_error = exc
                break

        raise RuntimeError(f"Could not reach Ollama at {self._settings.host}: {last_error}")
