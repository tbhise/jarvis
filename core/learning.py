"""Learning (Phase 6): turning an unresolved target or an unrecognised
phrase into a remembered one.

Flow, always in this order::

    Unknown -> Search -> Ask -> Remember -> Rule Planner next time

* **Unknown** - :class:`~core.assistant.Assistant` reaches an "open X" the
  parser could not classify against the catalogue (see
  ``core.catalog.ConfigTargetResolver``), or a phrase that matched no
  pattern at all.
* **Search** - :class:`LearningService` looks for *X* itself: ``PATH`` and
  the Start Menu for an application, a handful of well known folders for a
  project or a folder.  Nothing is guessed for a website - there is no
  network call here, ever.
* **Ask** - confirms the guess (or, when nothing was found, asks what kind
  of thing it is and where to find it) through whatever :class:`Asker` the
  caller wired in - out loud in voice mode, on stdin in ``--console`` mode,
  since both the speaker and the listener already exist for that.
* **Remember** - written through :class:`~core.config_service.ConfigService`
  (the catalogue - the same store the Rule Planner already reads, and the
  Capability Registry in :mod:`core.capabilities` for *what kinds* of thing
  can be taught) and logged through :class:`~core.memory.MemoryService` (the
  audit trail behind the Learning dashboard page and the "Learning"
  diagnostics check).
* **Rule Planner next time** - ``ConfigService.upsert_catalog_entry`` and
  ``upsert_command`` both reload the ``AppConfig`` snapshot as part of the
  write, so the caller gets back a freshly wired configuration and can
  rebuild its parser and retry the very same command immediately - in the
  same turn, no restart required.

Entirely local: nothing in this module ever makes a network call.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from core import capabilities
from core.catalog import ConfigTargetResolver
from core.config_service import ConfigService
from core.executor import ListenerLike, SpeakerLike
from core.logger import get_logger
from core.memory import MemoryService
from core.models import ActionType, IntentType, JarvisError
from utils.config import AppConfig
from utils.helpers import (
    best_match,
    exact_match,
    expand_path,
    is_within_roots,
    normalize_text,
)

__all__ = [
    "LearningEvent",
    "LearningOutcome",
    "LearningRecorder",
    "LearningService",
    "NullAsker",
    "NullLearningRecorder",
    "SpeakerAsker",
]

_LOGGER = get_logger(__name__)

_AFFIRMATIVE = {
    "yes",
    "y",
    "yeah",
    "yep",
    "sure",
    "do it",
    "confirm",
    "go ahead",
    "ok",
    "okay",
}

#: The kinds Learning can teach - every catalogue kind except drives and
#: workspaces, which are not the sort of thing "open X" ever fails to find.
#: These are the same ``IntentType`` values ``core.catalog.ConfigTargetResolver``
#: and ``RuleBasedPlanner``'s type-based dispatch (see ``core.planner.plan``)
#: already use - "kind" here is never a separate vocabulary of its own.
_MENU_KINDS: tuple[IntentType, ...] = (
    IntentType.OPEN_APPLICATION,
    IntentType.OPEN_PROJECT,
    IntentType.OPEN_FOLDER,
    IntentType.OPEN_WEBSITE,
)

#: ``memories`` category prefix for the audit trail - a fact per learned
#: item, category ``learned_<kind>``, distinct from the free-text "remember
#: ..." notes and structured facts Phase 5 already added.
_CATEGORY_PREFIX = "learned_"


def _kind_of(intent_type: IntentType) -> str:
    """``open_application`` -> ``application``: also the catalogue entity_type."""
    return intent_type.value.removeprefix("open_")


def _article(kind: str) -> str:
    return "an" if kind[:1] in "aeiou" else "a"


def _capability_menu() -> str:
    """The kinds Learning can teach, phrased from the Capability Registry
    (:mod:`core.capabilities`) where one exists.

    Only ``OPEN_APPLICATION``/``OPEN_FOLDER`` are also standalone dispatched
    actions - "open a project" ultimately becomes one of those (or a
    terminal), and "open a website" becomes ``OPEN_BROWSER`` - so a project
    or website falls back to a plain description rather than a capability
    that does not exist under that name.
    """
    parts = []
    for intent_type in _MENU_KINDS:
        kind = _kind_of(intent_type)
        try:
            cap = capabilities.get(ActionType(intent_type.value))
        except ValueError:
            cap = None
        article = _article(kind)
        parts.append(
            f"{article} {kind} ({cap.description.lower()})" if cap else f"{article} {kind}"
        )
    return ", ".join(parts)


def _match_kind(answer: str) -> IntentType | None:
    for intent_type in _MENU_KINDS:
        if _kind_of(intent_type) in answer:
            return intent_type
    if "app" in answer:
        return IntentType.OPEN_APPLICATION
    if "site" in answer or "web" in answer:
        return IntentType.OPEN_WEBSITE
    return None


def _is_affirmative(answer: str) -> bool:
    normalized = answer.strip().lower()
    return any(word in normalized for word in _AFFIRMATIVE)


def _slug(spoken: str) -> str:
    return normalize_text(spoken).replace(" ", "_") or "item"


# ---------------------------------------------------------------------------
# Search - never asks anything, just looks
# ---------------------------------------------------------------------------


def _search_application(spoken: str) -> str | None:
    """``PATH``, then the Start Menu, for an executable matching *spoken*."""
    needle = spoken.strip()
    if not needle:
        return None
    return (
        shutil.which(needle) or shutil.which(f"{needle}.exe") or _search_start_menu(needle)
    )


def _search_start_menu(spoken: str) -> str | None:
    roots = (
        Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
        Path(os.environ.get("PROGRAMDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
    )
    needle = normalize_text(spoken).replace(" ", "")
    if not needle:
        return None
    for root in roots:
        if not root.is_dir():
            continue
        for shortcut in root.rglob("*.lnk"):
            if needle in normalize_text(shortcut.stem).replace(" ", ""):
                return str(shortcut)
    return None


def _search_folder(
    spoken: str, *, extra_roots: Sequence[Path], allowed_roots: Sequence[Path]
) -> Path | None:
    """A directory named like *spoken*, under a handful of well known places."""
    roots = (
        Path.home(),
        Path.home() / "Desktop",
        Path.home() / "Documents",
        Path.home() / "Downloads",
        *extra_roots,
    )
    candidates: dict[str, str] = {}
    paths: dict[str, Path] = {}
    for root in roots:
        if not root.is_dir():
            continue
        try:
            entries = list(root.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            if not is_within_roots(entry, allowed_roots):
                continue
            candidates[entry.name] = entry.name
            paths[entry.name] = entry

    if not candidates:
        return None
    key = exact_match(spoken, candidates) or best_match(spoken, candidates)
    return paths.get(key) if key else None


# ---------------------------------------------------------------------------
# Ask
# ---------------------------------------------------------------------------


@runtime_checkable
class Asker(Protocol):
    """Asks a question and returns whatever came back."""

    def ask(self, question: str) -> str: ...


class SpeakerAsker:
    """Asks through the assistant's own speaker/listener.

    Out loud in voice mode, on stdin in ``--console`` mode - both already
    implement :data:`~core.executor.SpeakerLike` / :data:`ListenerLike`, so
    one implementation covers both, the same way the rest of the pipeline
    never branches on voice vs. console.
    """

    def __init__(self, speaker: SpeakerLike, listener: ListenerLike) -> None:
        self._speaker = speaker
        self._listener = listener

    def ask(self, question: str) -> str:
        """Ask, then listen for the answer.

        A closed input stream or a speech engine failure is answered as
        silence rather than left to propagate: ``handle_command`` promises
        never to raise for an ordinary command, and losing the microphone
        mid-question is not extraordinary enough to break that promise.
        """
        self._speaker.say(question)
        try:
            transcript = self._listener.listen()
        except JarvisError:
            _LOGGER.info("Could not hear an answer to %r", question)
            return ""
        return getattr(transcript, "text", str(transcript)).strip()


class NullAsker:
    """Answers nothing - the default, so learning silently declines rather
    than blocking on a question nobody can answer."""

    def ask(self, question: str) -> str:
        return ""


# ---------------------------------------------------------------------------
# Remember
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LearningOutcome:
    """What got learned, plus a freshly reloaded config.

    The caller (:class:`~core.assistant.Assistant`) uses ``config`` to
    rebuild its parser and retry the very same command - the "Rule Planner
    next time" step, made to happen in the same turn rather than after a
    restart.
    """

    kind: str
    key: str
    config: AppConfig
    spoken: str


@dataclass(frozen=True, slots=True)
class LearningEvent:
    """One row of the Learning audit trail - what the Learning dashboard
    page and the diagnostics check both read."""

    kind: str
    key: str
    value: str
    created_at: str


@runtime_checkable
class LearningRecorder(Protocol):
    """The narrow slice of learning :class:`~core.assistant.Assistant` uses."""

    def try_learn_target(self, spoken: str) -> LearningOutcome | None: ...

    def try_learn_command(self, command: str) -> LearningOutcome | None: ...


class NullLearningRecorder:
    """Learns nothing - the default, so the assistant works with no
    learning layer configured at all (matches ``NullMemoryRecorder``)."""

    def try_learn_target(self, spoken: str) -> LearningOutcome | None:
        return None

    def try_learn_command(self, command: str) -> LearningOutcome | None:
        return None


class LearningService:
    """Search -> Ask -> Remember for an unresolved target or phrase.

    ``enabled=False`` (set for ``--dry-run`` and when ``learning.enabled``
    is off) makes every call a no-op, matching the ``MemoryService``
    pattern: the flow simply never fires, and the caller falls back to the
    plain "I don't know" reply it always had.
    """

    def __init__(
        self,
        config_service: ConfigService,
        memory: MemoryService,
        *,
        asker: Asker | None = None,
        enabled: bool = True,
    ) -> None:
        self._config_service = config_service
        self._memory = memory
        self._asker = asker or NullAsker()
        self._enabled = enabled

    @property
    def _config(self) -> AppConfig:
        return self._config_service.config

    # -- target learning (Applications / Projects / Folders / Websites) ----

    def try_learn_target(self, spoken: str) -> LearningOutcome | None:
        spoken = (spoken or "").strip()
        if not self._enabled or not spoken:
            return None

        application = _search_application(spoken)
        if application:
            return self._confirm_and_remember(
                IntentType.OPEN_APPLICATION,
                spoken,
                data={"exe": application},
                found_description=f"an application at {application}",
            )

        extra_roots = tuple(
            expand_path(root, self._config.root_dir)
            for root in self._config.learning.search_roots
        )
        folder = _search_folder(
            spoken,
            extra_roots=extra_roots,
            allowed_roots=self._config.security.allowed_path_roots,
        )
        if folder:
            answer = self._asker.ask(
                f"I don't have anything called {spoken}, but I found a folder at "
                f"{folder}. Should I remember it as a project, a folder, or not at all?"
            ).lower()
            if "project" in answer:
                return self._remember(
                    IntentType.OPEN_PROJECT, spoken, {"path": str(folder)}
                )
            if "folder" in answer or _is_affirmative(answer):
                return self._remember(IntentType.OPEN_FOLDER, spoken, {"path": str(folder)})
            return None

        return self._ask_and_remember(spoken)

    def _confirm_and_remember(
        self,
        intent_type: IntentType,
        spoken: str,
        *,
        data: dict[str, Any],
        found_description: str,
    ) -> LearningOutcome | None:
        kind = _kind_of(intent_type)
        answer = self._asker.ask(
            f"I don't have anything called {spoken}, but I found {found_description}. "
            f"Should I remember it as {_article(kind)} {kind} named {spoken}?"
        )
        if not _is_affirmative(answer):
            return None
        return self._remember(intent_type, spoken, data)

    def _ask_and_remember(self, spoken: str) -> LearningOutcome | None:
        """Nothing was found automatically - ask what it is and where."""
        answer = self._asker.ask(
            f"I don't know what {spoken} is. Is it {_capability_menu()}? "
            f"Say never mind to skip."
        ).lower()
        intent_type = _match_kind(answer)
        if intent_type is None:
            return None

        if intent_type is IntentType.OPEN_WEBSITE:
            url = self._asker.ask(f"What is the URL for {spoken}?").strip()
            if not url:
                return None
            if not url.startswith(("http://", "https://")):
                url = f"https://{url}"
            return self._remember(intent_type, spoken, {"url": url})

        if intent_type is IntentType.OPEN_APPLICATION:
            path = self._asker.ask(
                f"What is the file path to {spoken}, or say 'skip' if it is "
                f"already on my PATH?"
            ).strip()
            exe = path if path and "skip" not in path.lower() else spoken
            return self._remember(intent_type, spoken, {"exe": exe})

        path = self._asker.ask(f"What is the folder path for {spoken}?").strip()
        if not path:
            return None
        resolved = Path(path).expanduser()
        if not resolved.is_dir():
            return None
        if not is_within_roots(resolved, self._config.security.allowed_path_roots):
            return None
        return self._remember(intent_type, spoken, {"path": str(resolved)})

    def _remember(
        self, intent_type: IntentType, spoken: str, data: dict[str, Any]
    ) -> LearningOutcome:
        kind = _kind_of(intent_type)
        key = _slug(spoken)
        self._config_service.upsert_catalog_entry(kind, key, {**data, "source": "learned"})
        config = self._config_service.config

        value = data.get("path") or data.get("url") or data.get("exe") or key
        self._memory.remember_fact(
            f"learning:{kind}:{key}", value, category=f"{_CATEGORY_PREFIX}{kind}"
        )

        article = _article(kind)
        return LearningOutcome(
            kind=kind,
            key=key,
            config=config,
            spoken=f"Got it. I'll remember {spoken} as {article} {kind}.",
        )

    # -- command learning (a phrase that matched nothing at all) -----------

    def try_learn_command(self, command: str) -> LearningOutcome | None:
        command = (command or "").strip()
        if not self._enabled or not command:
            return None

        if not _is_affirmative(
            self._asker.ask(f"I don't have a command for '{command}'. Should I learn it?")
        ):
            return None

        intent_type = _match_kind(
            self._asker.ask(
                f"What should it do - {_capability_menu()}? Say never mind to skip."
            ).lower()
        )
        if intent_type is None:
            return None

        kind = _kind_of(intent_type)
        name = self._asker.ask(f"Which {kind}?").strip()
        if not name:
            return None

        match = ConfigTargetResolver(self._config).resolve(name)
        if match is not None and match.kind is intent_type:
            target_key, config = match.key, self._config
        else:
            outcome = self.try_learn_target(name)
            if outcome is None:
                return None
            target_key, config = outcome.key, outcome.config

        slug = f"learned_{_slug(command)}"
        self._config_service.upsert_command(
            slug,
            patterns=(normalize_text(command),),
            description=f"Learned: {command}",
            defaults={"target": target_key},
            type=intent_type.value,
        )
        config = self._config_service.config
        self._memory.remember_fact(
            f"learning:command:{slug}", command, category=f"{_CATEGORY_PREFIX}command"
        )
        return LearningOutcome(
            kind="command",
            key=slug,
            config=config,
            spoken=f"Got it. Next time, {command} will open {name}.",
        )

    # -- dashboard / diagnostics ---------------------------------------------

    def list_events(
        self, *, kind: str | None = None, limit: int = 100
    ) -> list[LearningEvent]:
        kinds = [kind] if kind else [*(_kind_of(k) for k in _MENU_KINDS), "command"]
        events: list[LearningEvent] = []
        for one_kind in kinds:
            for fact in self._memory.list_facts(
                category=f"{_CATEGORY_PREFIX}{one_kind}", limit=limit
            ):
                events.append(
                    LearningEvent(
                        kind=one_kind,
                        key=fact.key.split(":", 2)[-1],
                        value=fact.value,
                        created_at=fact.created_at,
                    )
                )
        events.sort(key=lambda event: event.created_at, reverse=True)
        return events[:limit]

    def forget_event(self, kind: str, key: str) -> bool:
        removed_entry = (
            self._config_service.delete_command(key)
            if kind == "command"
            else self._config_service.delete_catalog_entry(kind, key)
        )
        removed_fact = self._memory.forget_fact(f"learning:{kind}:{key}")
        return removed_entry or removed_fact

    def diagnostics_summary(self) -> dict[str, Any]:
        counts = {
            one_kind: len(
                self._memory.list_facts(
                    category=f"{_CATEGORY_PREFIX}{one_kind}", limit=10_000
                )
            )
            for one_kind in [*(_kind_of(k) for k in _MENU_KINDS), "command"]
        }
        return {"enabled": self._enabled, "counts": counts, "total": sum(counts.values())}
