"""Tests for the Ollama HTTP client: availability, generation, retries and
session reuse.  ``requests`` is faked at the module boundary (matching the
pattern already used for ``speech_recognition``/``faster_whisper`` in
``test_listen.py``), so nothing here ever touches a real network - even
though this session's own environment happens to have a real Ollama daemon
running, that must never be a hidden dependency of the test suite.
"""

from __future__ import annotations

import sys
import types
from typing import Any, ClassVar

import pytest

from llm.ollama import OllamaClient, OllamaSettings


class FakeRequestException(Exception):  # noqa: N818 - mirrors requests' own name
    pass


class FakeConnectionError(FakeRequestException):
    pass


class FakeTimeout(FakeRequestException):
    pass


class FakeResponse:
    def __init__(self, json_data: Any, *, status_code: int = 200) -> None:
        self._json = json_data
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise FakeRequestException(f"HTTP {self.status_code}")

    def json(self) -> Any:
        return self._json


class FakeSession:
    """Replays queued responses; records every call for assertions."""

    def __init__(self) -> None:
        self.get_calls: list[tuple[str, dict[str, Any]]] = []
        self.post_calls: list[tuple[str, dict[str, Any]]] = []
        self.get_queue: list[Any] = []
        self.post_queue: list[Any] = []

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        self.get_calls.append((url, kwargs))
        item = self.get_queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def post(self, url: str, **kwargs: Any) -> FakeResponse:
        self.post_calls.append((url, kwargs))
        item = self.post_queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class SessionFactory:
    """Tracks how many ``requests.Session()`` calls happen, for the reuse test."""

    instances: ClassVar[list[FakeSession]] = []

    def __call__(self) -> FakeSession:
        session = FakeSession()
        SessionFactory.instances.append(session)
        return session


@pytest.fixture
def fake_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    SessionFactory.instances.clear()
    module = types.ModuleType("requests")
    module.Session = SessionFactory()  # type: ignore[attr-defined]
    module.exceptions = types.SimpleNamespace(  # type: ignore[attr-defined]
        RequestException=FakeRequestException,
        ConnectionError=FakeConnectionError,
        Timeout=FakeTimeout,
    )
    monkeypatch.setitem(sys.modules, "requests", module)


SETTINGS = OllamaSettings(host="http://localhost:11434", model="qwen3:4b", timeout=5.0)


def _session_of(client: OllamaClient) -> FakeSession:
    return client._get_session()  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# is_available / describe_availability
# ---------------------------------------------------------------------------


def test_disabled_is_unavailable_with_no_network_call(fake_requests: None) -> None:
    client = OllamaClient(OllamaSettings(enabled=False))
    ok, detail = client.describe_availability()
    assert ok is False
    assert "disabled" in detail
    assert SessionFactory.instances == []  # never even asked for a session


def test_available_when_reachable_and_model_installed(fake_requests: None) -> None:
    client = OllamaClient(SETTINGS)
    session = _session_of(client)
    session.get_queue.append(FakeResponse({"models": [{"name": "qwen3:4b"}]}))

    ok, detail = client.describe_availability()

    assert ok is True
    assert "qwen3:4b" in detail


def test_model_matches_by_base_name_ignoring_tag(fake_requests: None) -> None:
    client = OllamaClient(OllamaSettings(model="qwen3:4b"))
    session = _session_of(client)
    session.get_queue.append(FakeResponse({"models": [{"name": "qwen3:latest"}]}))

    ok, _ = client.describe_availability()
    assert ok is True


def test_unavailable_when_model_not_installed(fake_requests: None) -> None:
    client = OllamaClient(SETTINGS)
    session = _session_of(client)
    session.get_queue.append(FakeResponse({"models": [{"name": "llama3.2"}]}))

    ok, detail = client.describe_availability()

    assert ok is False
    assert "not installed" in detail


def test_unavailable_on_connection_error(fake_requests: None) -> None:
    client = OllamaClient(SETTINGS)
    session = _session_of(client)
    session.get_queue.append(FakeConnectionError("refused"))

    ok, detail = client.describe_availability()

    assert ok is False
    assert "unreachable" in detail


def test_unavailable_without_requests_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "requests", None)
    ok, detail = OllamaClient(SETTINGS).describe_availability()
    assert ok is False
    assert "requests" in detail


def test_response_time_is_included_when_reachable(fake_requests: None) -> None:
    client = OllamaClient(SETTINGS)
    session = _session_of(client)
    session.get_queue.append(FakeResponse({"models": [{"name": "qwen3:4b"}]}))

    _, detail = client.describe_availability()
    assert "ms" in detail


# ---------------------------------------------------------------------------
# generate
# ---------------------------------------------------------------------------


def test_generate_posts_the_expected_payload(fake_requests: None) -> None:
    client = OllamaClient(SETTINGS)
    session = _session_of(client)
    session.post_queue.append(FakeResponse({"message": {"content": '{"actions": []}'}}))

    client.generate("system prompt", "user prompt")

    url, kwargs = session.post_calls[0]
    assert url == "http://localhost:11434/api/chat"
    body = kwargs["json"]
    assert body["model"] == "qwen3:4b"
    assert body["stream"] is False
    assert body["format"] == "json"
    assert body["options"]["temperature"] == 0.0
    assert body["messages"] == [
        {"role": "system", "content": "system prompt"},
        {"role": "user", "content": "user prompt"},
    ]
    assert kwargs["timeout"] == 5.0


def test_generate_returns_the_message_content(fake_requests: None) -> None:
    client = OllamaClient(SETTINGS)
    session = _session_of(client)
    session.post_queue.append(FakeResponse({"message": {"content": "hello"}}))

    assert client.generate("s", "u") == "hello"


def test_generate_retries_once_on_connection_error_then_succeeds(
    fake_requests: None,
) -> None:
    client = OllamaClient(SETTINGS)
    session = _session_of(client)
    session.post_queue.append(FakeConnectionError("refused"))
    session.post_queue.append(FakeResponse({"message": {"content": "ok"}}))

    assert client.generate("s", "u") == "ok"
    assert len(session.post_calls) == 2


def test_generate_does_not_retry_after_a_timeout(fake_requests: None) -> None:
    client = OllamaClient(SETTINGS)
    session = _session_of(client)
    session.post_queue.append(FakeTimeout("slow"))

    with pytest.raises(RuntimeError, match="Could not reach Ollama"):
        client.generate("s", "u")
    assert len(session.post_calls) == 1


def test_generate_raises_after_exhausting_retries(fake_requests: None) -> None:
    client = OllamaClient(SETTINGS)
    session = _session_of(client)
    session.post_queue.append(FakeConnectionError("refused"))
    session.post_queue.append(FakeConnectionError("still refused"))

    with pytest.raises(RuntimeError, match="Could not reach Ollama"):
        client.generate("s", "u")
    assert len(session.post_calls) == 2


def test_generate_without_requests_installed_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "requests", None)
    with pytest.raises(RuntimeError, match="requests"):
        OllamaClient(SETTINGS).generate("s", "u")


# ---------------------------------------------------------------------------
# Session reuse (lazy initialization / connection pooling)
# ---------------------------------------------------------------------------


def test_session_is_created_once_and_reused(fake_requests: None) -> None:
    client = OllamaClient(SETTINGS)
    first = _session_of(client)
    second = _session_of(client)

    assert first is second
    assert len(SessionFactory.instances) == 1


def test_no_session_is_created_until_first_use(fake_requests: None) -> None:
    OllamaClient(SETTINGS)  # constructing must not touch the network
    assert SessionFactory.instances == []
