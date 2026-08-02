"""Intent parsing: transcript -> :class:`Intent`.

Patterns are declared in ``commands.yaml``, never in code::

    - name: start_workspace
      patterns:
        - "start {target} workspace"
        - "start {target}"

``{slot}`` captures a value; every other token must match literally.  Matching
runs in two passes:

1. **Exact** - each pattern is compiled to a regex over the normalised text.
   When several patterns match, the most specific one (most literal tokens)
   wins.
2. **Fuzzy** - for patterns without slots, near misses are accepted above a
   similarity threshold.  This recovers from routine speech recognition drift
   ("get status" -> "git status").

The parser has no knowledge of *what* an intent does; that is the planner's
job.  Its only output is a typed :class:`Intent`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Protocol, runtime_checkable

from core.catalog import NullTargetResolver, TargetResolver
from core.logger import get_logger
from core.models import Intent, IntentType, ParsingError
from core.normalizer import Normalizer, NullNormalizer
from utils.config import AppConfig, IntentDefinition
from utils.helpers import normalize_text, similarity, split_conjunction

__all__ = [
    "DEFAULT_INTENT_TYPES",
    "POLYMORPHIC_INTENTS",
    "CompiledPattern",
    "IntentParser",
    "Parser",
    "RuleBasedParser",
    "create_parser",
    "expand_template",
]

_LOGGER = get_logger(__name__)

_SLOT_RE = re.compile(r"\{(?P<name>[a-z_][a-z0-9_]*)\}")
_GROUP_RE = re.compile(r"\((?P<options>[^)]*)\)")
_DEFAULT_FUZZY_THRESHOLD = 0.82

#: Safety valve: a template with many alternation groups multiplies out, and a
#: typo in configuration should not silently compile thousands of regexes.
MAX_TEMPLATE_EXPANSIONS = 128

#: Intents whose meaning depends on *what the target turns out to be*.  These
#: are the ones the classification step rewrites into a typed intent.
#: ``open_target_in`` is the same question with a second half naming the tool
#: to open it with ("open sys in vscode").
POLYMORPHIC_INTENTS = frozenset({"open_target", "open_target_in"})

#: Intents that carry a search phrase for a site: "play believer on youtube",
#: "search youtube for laravel".  The target must resolve to a website; the
#: planner turns the query into a URL.
WEBSITE_QUERY_INTENTS = frozenset({"search_website", "play_on_website"})

#: The type of each built-in intent.  Overridable per intent with ``type:`` in
#: ``commands.yaml``; the built-ins are declared here because their handlers
#: live in code too.
DEFAULT_INTENT_TYPES: dict[str, IntentType] = {
    "open_application": IntentType.OPEN_APPLICATION,
    "open_folder": IntentType.OPEN_FOLDER,
    "open_drive": IntentType.OPEN_DRIVE,
    "open_project": IntentType.OPEN_PROJECT,
    "open_website": IntentType.OPEN_WEBSITE,
    "search_website": IntentType.OPEN_WEBSITE,
    "play_on_website": IntentType.OPEN_WEBSITE,
    "open_workspace": IntentType.OPEN_WORKSPACE,
    "start_workspace": IntentType.OPEN_WORKSPACE,
    "routine": IntentType.OPEN_WORKSPACE,
    "open_terminal": IntentType.RUN_COMMAND,
    "run_tests": IntentType.RUN_COMMAND,
    "run_command": IntentType.RUN_COMMAND,
    "git_status": IntentType.GIT_COMMAND,
    "git_pull": IntentType.GIT_COMMAND,
    "git_command": IntentType.GIT_COMMAND,
    "system_status": IntentType.SYSTEM_COMMAND,
    "diagnostics": IntentType.SYSTEM_COMMAND,
    "close_application": IntentType.SYSTEM_COMMAND,
    "create_reminder": IntentType.SYSTEM_COMMAND,
    "cancel_reminder": IntentType.SYSTEM_COMMAND,
    "list_reminders": IntentType.SYSTEM_COMMAND,
    "acknowledge_reminder": IntentType.SYSTEM_COMMAND,
    "repeat_last": IntentType.SYSTEM_COMMAND,
    "last_command": IntentType.SYSTEM_COMMAND,
    "recent_commands": IntentType.SYSTEM_COMMAND,
    "greeting": IntentType.SYSTEM_COMMAND,
    "remember_note": IntentType.SYSTEM_COMMAND,
    "forget_note": IntentType.SYSTEM_COMMAND,
    "list_notes": IntentType.SYSTEM_COMMAND,
    "activity_today": IntentType.SYSTEM_COMMAND,
    "activity_yesterday": IntentType.SYSTEM_COMMAND,
    "recent_projects_query": IntentType.SYSTEM_COMMAND,
}


def expand_template(template: str) -> list[str]:
    """Expand ``(a|b)`` alternation groups into plain templates.

    ``"open (site|page) {target}"`` becomes ``["open site {target}",
    "open page {target}"]``.  An empty option makes the group optional:
    ``"(the|)"``.

    Expanding up front keeps the compiled regexes simple and, more importantly,
    keeps pattern *specificity* scoring honest - each expansion is scored on the
    literal words it actually contains.
    """
    match = _GROUP_RE.search(template)
    if match is None:
        return [template]

    head, tail = template[: match.start()], template[match.end() :]
    options = match.group("options").split("|")

    expansions: list[str] = []
    for option in options:
        for rest in expand_template(tail):
            expansions.append(f"{head}{option}{rest}")
            if len(expansions) > MAX_TEMPLATE_EXPANSIONS:
                raise ParsingError(f"Template expands to too many variants: {template!r}")
    return expansions


@runtime_checkable
class Parser(Protocol):
    """Turns raw text into a structured intent."""

    def parse(self, text: str) -> Intent:
        """Return the best matching intent, or ``Intent.unknown``."""


@dataclass(frozen=True, slots=True)
class CompiledPattern:
    """A single phrasing, compiled once at startup."""

    intent: str
    template: str
    regex: re.Pattern[str]
    literal_tokens: int
    #: The template with slots removed - used for fuzzy comparison.
    literal_text: str
    slot_names: tuple[str, ...]
    defaults: Mapping[str, str]

    @property
    def has_slots(self) -> bool:
        return bool(self.slot_names)


def _compile_pattern(
    intent: str, template: str, defaults: Mapping[str, str]
) -> CompiledPattern:
    """Translate ``"start {target} workspace"`` into an anchored regex.

    Only the *literal* segments are normalised - running ``normalize_text``
    over the whole template would strip the braces that mark the slots.
    """
    lowered = " ".join(template.strip().lower().split())
    slot_names: list[str] = []
    parts: list[str] = []
    literal_segments: list[str] = []
    cursor = 0

    def add_literal(segment: str) -> None:
        literal = normalize_text(segment)
        if literal:
            literal_segments.append(literal)
            parts.append(r"\s+".join(re.escape(token) for token in literal.split()))

    for match in _SLOT_RE.finditer(lowered):
        add_literal(lowered[cursor : match.start()])
        name = match.group("name")
        slot_names.append(name)
        # Non greedy so that trailing literals (e.g. "workspace") bind first.
        parts.append(rf"(?P<{name}>.+?)")
        cursor = match.end()

    add_literal(lowered[cursor:])

    pattern_body = r"\s+".join(parts)
    regex = re.compile(rf"^{pattern_body}$" if pattern_body else r"^$")
    literal_text = " ".join(literal_segments)
    return CompiledPattern(
        intent=intent,
        template=lowered,
        regex=regex,
        literal_tokens=len(literal_text.split()),
        literal_text=literal_text,
        slot_names=tuple(slot_names),
        defaults=dict(defaults),
    )


class RuleBasedParser:
    """Deterministic, configuration driven intent parser.

    Three stages, in order:

    1. **Normalise** - many phrasings collapse to one (:mod:`core.normalizer`).
    2. **Match** - patterns from ``commands.yaml``, most specific first, with a
       fuzzy pass for fixed phrases.
    3. **Classify** - the polymorphic "open X" family is resolved against the
       catalogue so the intent comes out *typed*: a website, an application, a
       project, a folder or a workspace group.
    """

    def __init__(
        self,
        definitions: Iterable[IntentDefinition],
        *,
        fuzzy_threshold: float = _DEFAULT_FUZZY_THRESHOLD,
        normalizer: Normalizer | None = None,
        resolver: TargetResolver | None = None,
    ) -> None:
        self._definitions = tuple(definitions)
        self._patterns: tuple[CompiledPattern, ...] = tuple(
            _compile_pattern(definition.name, expansion, definition.defaults)
            for definition in self._definitions
            for template in definition.patterns
            for expansion in expand_template(template)
        )
        self._types: dict[str, IntentType] = {
            **DEFAULT_INTENT_TYPES,
            **{
                definition.name: definition.type
                for definition in self._definitions
                if definition.type is not None
            },
        }
        self._fuzzy_threshold = fuzzy_threshold
        self._normalizer = normalizer or NullNormalizer()
        self._resolver = resolver or NullTargetResolver()
        _LOGGER.debug("Compiled %d command patterns", len(self._patterns))

    @property
    def patterns(self) -> tuple[CompiledPattern, ...]:
        return self._patterns

    def parse(self, text: str) -> Intent:
        normalized = self._normalizer.normalize(text)
        if not normalized:
            return Intent.unknown(normalize_text(text))

        intent = self._parse_exact(normalized) or self._parse_fuzzy(normalized)
        if intent is None:
            _LOGGER.info("No intent matched: %r", normalized)
            return Intent.unknown(normalized)

        return self._classify(intent)

    # -- classification -----------------------------------------------------

    def _classify(self, intent: Intent) -> Intent:
        """Give the intent its type, resolving "open X" against the catalogue.

        This is the step that stops "open browser in youtube" being parsed as a
        single opaque target: by the time the planner sees it, the intent is
        ``OPEN_WEBSITE`` with ``target=youtube`` and ``url=https://youtube.com``.
        """
        if intent.name in WEBSITE_QUERY_INTENTS:
            return self._classify_query(intent)

        if intent.name not in POLYMORPHIC_INTENTS:
            return replace(intent, type=self._types.get(intent.name, IntentType.UNKNOWN))

        spoken = intent.slot("target")
        match = self._resolver.resolve(spoken) if spoken else None
        if match is None:
            # Leave it polymorphic; the planner phrases the "I do not know what
            # X is" reply, which is friendlier than a flat "unknown command".
            _LOGGER.info("Could not classify target %r", spoken)
            return replace(intent, type=IntentType.UNKNOWN)

        slots = {**intent.slots, "target": match.key, "spoken": spoken}
        if match.kind is IntentType.OPEN_WEBSITE:
            slots["url"] = match.value
        elif match.value:
            slots["path"] = match.value

        application = self._resolve_application(intent)
        if application is not None:
            slots["application"] = application

        _LOGGER.debug("Classified %r as %s %r", spoken, match.kind, match.key)
        return replace(intent, name=match.kind.value, type=match.kind, slots=slots)

    def _resolve_application(self, intent: Intent) -> str | None:
        """Resolve the "in <application(s)>" half of a command, if it has one.

        Accepts a conjunction of names - "open sys in vscode and cmd" - so
        every application named gets resolved.  Each part is resolved
        independently; an unrecognised part is kept as its own spoken text
        (rather than dropped) so the planner can name exactly that one in a
        friendly "I do not have an application called X" error.

        The result is a comma-joined string, one entry per requested
        application - the planner is what turns that into one action per
        application, since only it knows how each intent uses them.
        """
        spoken = intent.slot("application")
        if not spoken:
            return None

        resolve = getattr(self._resolver, "resolve_application", None)
        if not callable(resolve):
            return None

        parts = split_conjunction(spoken)
        if not parts:
            return None

        resolved: list[str] = []
        for part in parts:
            key = resolve(part)
            if key is None:
                _LOGGER.info("Could not resolve application %r", part)
            resolved.append(key or part)
        return ",".join(resolved)

    def _classify_query(self, intent: Intent) -> Intent:
        """Resolve the site for a search or playback command.

        Only the site is resolved here; building the search URL is the
        planner's job, because a URL is an action parameter rather than a
        statement about what the user meant.
        """
        spoken = intent.slot("target")
        match = self._resolver.resolve(spoken) if spoken else None

        if match is not None and match.kind is not IntentType.OPEN_WEBSITE:
            _LOGGER.info("%r is not a website, cannot search it", spoken)
            return replace(intent, type=IntentType.UNKNOWN)

        slots = dict(intent.slots)
        if match is not None:
            slots.update({"target": match.key, "spoken": spoken, "url": match.value})

        return replace(intent, type=IntentType.OPEN_WEBSITE, slots=slots)

    def _parse_exact(self, normalized: str) -> Intent | None:
        """Highest specificity wins; slot-free patterns beat slotted ones."""
        best: tuple[tuple[int, int], CompiledPattern, dict[str, str]] | None = None
        for pattern in self._patterns:
            match = pattern.regex.match(normalized)
            if match is None:
                continue
            slots = {
                name: (value or "").strip()
                for name, value in match.groupdict().items()
                if value
            }
            if len(slots) != len(pattern.slot_names):
                continue  # an empty slot means the phrasing was incomplete
            rank = (pattern.literal_tokens, -len(pattern.slot_names))
            if best is None or rank > best[0]:
                best = (rank, pattern, slots)

        if best is None:
            return None

        _, pattern, slots = best
        merged = {**pattern.defaults, **slots}
        _LOGGER.debug("Matched intent %s via %r", pattern.intent, pattern.template)
        return Intent(
            name=pattern.intent,
            slots=merged,
            transcript=normalized,
            confidence=1.0 if not pattern.has_slots else 0.95,
        )

    def _parse_fuzzy(self, normalized: str) -> Intent | None:
        """Rescue near misses on fixed phrases such as "git status"."""
        best_pattern: CompiledPattern | None = None
        best_score = self._fuzzy_threshold
        for pattern in self._patterns:
            if pattern.has_slots:
                continue
            score = similarity(normalized, pattern.literal_text)
            if score > best_score:
                best_score, best_pattern = score, pattern

        if best_pattern is None:
            return None

        _LOGGER.debug(
            "Fuzzy matched %r to %r (%.2f)",
            normalized,
            best_pattern.template,
            best_score,
        )
        return Intent(
            name=best_pattern.intent,
            slots=dict(best_pattern.defaults),
            transcript=normalized,
            confidence=best_score,
        )


def create_parser(
    config: AppConfig, *, fuzzy_threshold: float = _DEFAULT_FUZZY_THRESHOLD
) -> RuleBasedParser:
    """Build a fully wired parser for *config*.

    The three collaborators - patterns, normalisation rules and the catalogue
    resolver - all come from the same configuration, so wiring them separately
    at every call site would only invite them to drift apart.

    Concrete implementations are imported inside the function to keep this
    module's dependencies pointing at protocols only.
    """
    from core.catalog import ConfigTargetResolver
    from core.normalizer import RuleBasedNormalizer

    return RuleBasedParser(
        config.intents,
        fuzzy_threshold=fuzzy_threshold,
        normalizer=RuleBasedNormalizer(config.normalization),
        resolver=ConfigTargetResolver(config),
    )


# Backwards friendly alias: the pipeline stage is called the "intent parser".
IntentParser = RuleBasedParser
