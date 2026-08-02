"""Tests for the shared utilities."""

from __future__ import annotations

from pathlib import Path

import pytest

from utils.helpers import (
    ProcessRegistry,
    Stopwatch,
    best_match,
    expand_path,
    format_duration,
    is_within_roots,
    normalize_text,
    truncate,
    wait_for_port,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Jarvis, open VS Code! ", "jarvis open vs code"),
        ("GIT STATUS", "git status"),
        ("start   backend    workspace", "start backend workspace"),
        ("", ""),
        # A BOM arrives with piped input and would corrupt the first token.
        ("﻿jarvis system status", "jarvis system status"),
        ("open​ downloads", "open downloads"),
    ],
)
def test_normalize_text(raw: str, expected: str) -> None:
    assert normalize_text(raw) == expected


def test_best_match_prefers_an_exact_alias() -> None:
    assert best_match("vs code", {"vs code": "vscode", "chrome": "chrome"}) == "vscode"


def test_best_match_collapses_spaces() -> None:
    assert best_match("back end", {"backend": "backend"}) == "backend"


def test_best_match_tolerates_small_errors() -> None:
    assert best_match("downlods", {"downloads": "downloads"}) == "downloads"


def test_best_match_returns_none_when_nothing_is_close() -> None:
    assert best_match("photoshop", {"downloads": "downloads"}) is None


def test_expand_path_resolves_relative_paths(tmp_path: Path) -> None:
    assert expand_path("sub/dir", tmp_path) == tmp_path / "sub" / "dir"


def test_expand_path_expands_environment_variables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JARVIS_TMP", str(tmp_path))
    assert expand_path("%JARVIS_TMP%") == tmp_path


def test_is_within_roots(tmp_path: Path) -> None:
    assert is_within_roots(tmp_path / "a" / "b", [tmp_path])
    assert not is_within_roots(Path("C:/Windows"), [tmp_path])
    assert is_within_roots(Path("C:/Windows"), []), "no roots means no restriction"


def test_wait_for_port_returns_immediately_when_open() -> None:
    calls: list[int] = []

    def probe(host: str, port: int, timeout: float) -> bool:
        calls.append(port)
        return True

    assert wait_for_port("localhost", 8000, probe=probe, sleep=lambda _: None)
    assert len(calls) == 1, "an open port must not be polled twice"


def test_wait_for_port_polls_until_the_server_is_up() -> None:
    """The spec's requirement: poll, never sleep a fixed amount."""
    attempts = {"count": 0}
    slept: list[float] = []

    def probe(host: str, port: int, timeout: float) -> bool:
        attempts["count"] += 1
        return attempts["count"] >= 3

    assert wait_for_port(
        "localhost",
        8000,
        timeout=10,
        interval=0.5,
        probe=probe,
        sleep=slept.append,
        monotonic=lambda: 0.0,
    )
    assert attempts["count"] == 3
    assert slept == [0.5, 0.5]


def test_wait_for_port_gives_up_at_the_timeout() -> None:
    clock = {"now": 0.0}

    def monotonic() -> float:
        return clock["now"]

    def sleep(seconds: float) -> None:
        clock["now"] += seconds

    assert not wait_for_port(
        "localhost",
        8000,
        timeout=1.0,
        interval=0.5,
        probe=lambda *args: False,
        sleep=sleep,
        monotonic=monotonic,
    )


def test_stopwatch_measures_elapsed_time() -> None:
    ticks = iter([10.0, 12.5])
    with Stopwatch(monotonic=lambda: next(ticks)) as watch:
        pass
    assert watch.elapsed == pytest.approx(2.5)


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(0.25, "250 ms"), (3.5, "3.50 s"), (90.0, "1m 30s")],
)
def test_format_duration(seconds: float, expected: str) -> None:
    assert format_duration(seconds) == expected


def test_truncate() -> None:
    assert truncate("a" * 20, 10).endswith("…")
    assert truncate("short", 10) == "short"


class _FakeProcess:
    def __init__(self, pid: int) -> None:
        self.pid = pid
        self.terminated = False
        self._running = True

    def poll(self) -> int | None:
        return None if self._running else 0

    def terminate(self) -> None:
        self.terminated = True
        self._running = False

    def wait(self, timeout: float | None = None) -> int:
        return 0


def test_process_registry_tracks_and_stops_processes() -> None:
    registry = ProcessRegistry()
    first = _FakeProcess(101)
    registry.register("backend-server", first)  # type: ignore[arg-type]

    assert len(registry) == 1
    assert registry.find("backend-server") is not None

    assert registry.terminate_all() == 1
    assert first.terminated
    assert len(registry) == 0


def test_process_registry_forgets_dead_processes() -> None:
    registry = ProcessRegistry()
    process = _FakeProcess(202)
    registry.register("dead", process)  # type: ignore[arg-type]
    process.terminate()

    assert registry.running() == ()
    assert registry.find("dead") is None
