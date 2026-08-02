"""Small, dependency free utilities shared across the application."""

from __future__ import annotations

import os
import re
import socket
import string
import subprocess
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from types import TracebackType

__all__ = [
    "ProcessRegistry",
    "Stopwatch",
    "best_match",
    "exact_match",
    "expand_path",
    "format_duration",
    "is_port_open",
    "normalize_text",
    "similarity",
    "split_conjunction",
    "truncate",
    "wait_for_port",
]

_PUNCTUATION_TABLE = str.maketrans(
    {char: " " for char in string.punctuation if char != "-"}
)
#: Byte order marks and zero width characters arrive via piped input and
#: copy-paste.  They are invisible but would corrupt the first token.
_INVISIBLE_TABLE = str.maketrans(dict.fromkeys("﻿​‌‍⁠", ""))
_WHITESPACE_RE = re.compile(r"\s+")
#: Separators between items in a spoken list: commas, "&", "+", or the word
#: "and" on its own (word-bounded, so it never slices into "android").
_CONJUNCTION_RE = re.compile(r"\s*(?:,|&|\+|\band\b)\s*")


# ---------------------------------------------------------------------------
# Text
# ---------------------------------------------------------------------------


def normalize_text(text: str) -> str:
    """Lowercase, strip punctuation and collapse whitespace.

    Speech recognisers return inconsistent punctuation and casing; every text
    comparison in Jarvis runs through this function so the rest of the code can
    assume a canonical form.

    >>> normalize_text("  Jarvis, open VS Code! ")
    'jarvis open vs code'
    """
    if not text:
        return ""
    lowered = text.translate(_INVISIBLE_TABLE).strip().lower()
    without_punctuation = lowered.translate(_PUNCTUATION_TABLE)
    return _WHITESPACE_RE.sub(" ", without_punctuation).strip()


def similarity(left: str, right: str) -> float:
    """Return a 0.0 - 1.0 similarity ratio between two strings."""
    if not left or not right:
        return 0.0
    return SequenceMatcher(None, left, right).ratio()


def exact_match(query: str, candidates: Mapping[str, str]) -> str | None:
    """Alias lookup with no fuzziness at all.

    Matches the normalised term, then its space-collapsed form so that
    ``"back end"`` finds ``backend``.  Kept separate from :func:`best_match` so
    callers can try *every* category exactly before letting any category match
    approximately.

    Args:
        query: The spoken term.
        candidates: Mapping of *alias* to *canonical key*.

    Returns:
        The canonical key, or ``None``.
    """
    normalized_query = normalize_text(query)
    if not normalized_query:
        return None

    normalized_candidates = {
        normalize_text(alias): key for alias, key in candidates.items()
    }
    hit = normalized_candidates.get(normalized_query)
    if hit is not None:
        return hit

    collapsed = normalized_query.replace(" ", "")
    for alias, key in normalized_candidates.items():
        if alias.replace(" ", "") == collapsed:
            return key
    return None


def best_match(
    query: str, candidates: Mapping[str, str], *, cutoff: float = 0.78
) -> str | None:
    """Fuzzy lookup that tolerates speech recognition noise.

    Args:
        query: The spoken term, e.g. ``"back end"``.
        candidates: Mapping of *alias* to *canonical key*.  Aliases are matched
            case insensitively after normalisation.
        cutoff: Minimum similarity required for a fuzzy hit.

    Returns:
        The canonical key, or ``None`` when nothing is close enough.
    """
    normalized_query = normalize_text(query)
    if not normalized_query:
        return None

    hit = exact_match(query, candidates)
    if hit is not None:
        return hit

    normalized_candidates = {
        normalize_text(alias): key for alias, key in candidates.items()
    }
    best_key: str | None = None
    best_score = cutoff
    for alias, key in normalized_candidates.items():
        # The first letter must agree.  "z drive" and "e drive" are 86% similar
        # but mean different disks, and the same trap catches projects whose
        # names differ only in their first character.  Genuine mishearings
        # ("jervis", "downlods") keep their initial, so nothing useful is lost.
        if not alias or alias[0] != normalized_query[0]:
            continue
        score = similarity(normalized_query, alias)
        if score > best_score:
            best_score, best_key = score, key
    return best_key


def split_conjunction(text: str) -> tuple[str, ...]:
    """Split a spoken list into its items.

    ``"vscode and cmd"``, ``"chrome, firefox"`` and ``"a, b and c"`` all split
    on commas, "&", "+" and the standalone word "and".  This is what lets
    ``"open sys in vscode and cmd"`` open two applications instead of being
    parsed as one target literally named "vscode and cmd".

    In practice, spoken commands only ever reach this function with the word
    "and": every utterance is normalised (punctuation stripped) before the
    parser extracts a slot, and a speech recogniser transcribes "and" as a
    word, never as a literal "," "&" or "+".  The symbol forms are supported
    anyway for callers working with already-structured text - a hand written
    intent, or a future LLM planner's JSON.

    Empty segments are dropped, so stray or trailing separators do not produce
    blank items.

    >>> split_conjunction("vscode and cmd")
    ('vscode', 'cmd')
    >>> split_conjunction("chrome, firefox and edge")
    ('chrome', 'firefox', 'edge')
    >>> split_conjunction("vscode")
    ('vscode',)
    """
    if not text or not text.strip():
        return ()
    parts = _CONJUNCTION_RE.split(text.strip())
    return tuple(part for part in (segment.strip() for segment in parts) if part)


def truncate(text: str, limit: int = 120) -> str:
    """Shorten *text* for log lines."""
    clean = " ".join(text.split())
    return clean if len(clean) <= limit else f"{clean[: limit - 1]}…"


def format_duration(seconds: float) -> str:
    """Render a duration the way a human would say it."""
    if seconds < 1:
        return f"{seconds * 1000:.0f} ms"
    if seconds < 60:
        return f"{seconds:.2f} s"
    minutes, remainder = divmod(seconds, 60)
    return f"{int(minutes)}m {remainder:.0f}s"


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------


def expand_path(value: str | os.PathLike[str], base: Path | None = None) -> Path:
    """Expand ``~`` and ``%ENV%``/``$ENV`` then resolve against *base*.

    Relative paths in configuration files are interpreted relative to *base*
    (normally the project root) so nothing is ever hardcoded to a machine.
    """
    raw = os.path.expandvars(str(value)).strip()
    path = Path(raw).expanduser()
    if not path.is_absolute() and base is not None:
        path = base / path
    return Path(os.path.normpath(path))


def is_within_roots(path: Path, roots: Sequence[Path]) -> bool:
    """Return ``True`` when *path* lives inside one of the allowed *roots*.

    An empty ``roots`` sequence means "no restriction configured".
    """
    if not roots:
        return True
    resolved = Path(os.path.normpath(path)).absolute()
    for root in roots:
        try:
            resolved.relative_to(Path(os.path.normpath(root)).absolute())
            return True
        except ValueError:
            continue
    return False


# ---------------------------------------------------------------------------
# Networking
# ---------------------------------------------------------------------------


def is_port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    """Return ``True`` when a TCP connection to ``host:port`` succeeds."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def wait_for_port(
    host: str,
    port: int,
    *,
    timeout: float = 60.0,
    interval: float = 0.5,
    probe: Callable[[str, int, float], bool] = is_port_open,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> bool:
    """Poll until a port accepts connections.

    Deliberately a *poll*, never a fixed sleep: a dev server that boots in two
    seconds should not cost ten.  ``probe``/``sleep``/``monotonic`` are injected
    so unit tests run instantly and deterministically.

    Returns:
        ``True`` if the port opened before the timeout elapsed.
    """
    deadline = monotonic() + max(timeout, 0.0)
    while True:
        if probe(host, port, min(interval, 1.0)):
            return True
        if monotonic() >= deadline:
            return False
        sleep(interval)


# ---------------------------------------------------------------------------
# Timing
# ---------------------------------------------------------------------------


class Stopwatch:
    """Context manager measuring wall clock duration in seconds.

    >>> with Stopwatch() as watch:
    ...     pass
    >>> watch.elapsed >= 0
    True
    """

    __slots__ = ("_elapsed", "_monotonic", "_start")

    def __init__(self, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._monotonic = monotonic
        self._start = 0.0
        self._elapsed = 0.0

    def __enter__(self) -> Stopwatch:
        self._start = self._monotonic()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._elapsed = self._monotonic() - self._start

    @property
    def elapsed(self) -> float:
        if self._elapsed:
            return self._elapsed
        return self._monotonic() - self._start


# ---------------------------------------------------------------------------
# Processes
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class TrackedProcess:
    """A background process started by Jarvis."""

    label: str
    process: subprocess.Popen[bytes]

    @property
    def is_running(self) -> bool:
        return self.process.poll() is None

    @property
    def pid(self) -> int:
        return self.process.pid


@dataclass(slots=True)
class ProcessRegistry:
    """Keeps handles to detached processes (dev servers, terminals).

    Without this, ``Popen`` objects would be garbage collected and Jarvis would
    lose the ability to report on - or shut down - the servers it started.
    """

    _processes: list[TrackedProcess] = field(default_factory=list)

    def register(self, label: str, process: subprocess.Popen[bytes]) -> TrackedProcess:
        tracked = TrackedProcess(label=label, process=process)
        self._processes.append(tracked)
        return tracked

    def running(self) -> tuple[TrackedProcess, ...]:
        self._processes = [item for item in self._processes if item.is_running]
        return tuple(self._processes)

    def find(self, label: str) -> TrackedProcess | None:
        for tracked in self.running():
            if tracked.label == label:
                return tracked
        return None

    def terminate_all(self, timeout: float = 5.0) -> int:
        """Terminate every tracked process; returns how many were stopped."""
        stopped = 0
        for tracked in self.running():
            tracked.process.terminate()
            try:
                tracked.process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:  # pragma: no cover - platform dependent
                tracked.process.kill()
            stopped += 1
        self._processes.clear()
        return stopped

    def __len__(self) -> int:
        return len(self.running())


def unique(items: Iterable[str]) -> tuple[str, ...]:
    """Order preserving de-duplication."""
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return tuple(result)
