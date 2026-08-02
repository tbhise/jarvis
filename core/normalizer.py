"""Normalisation: many phrasings in, one canonical command out.

People do not say the same thing twice.  All of these mean one thing::

    open youtube
    open browser to youtube
    open browser in youtube
    open youtube in browser
    launch youtube
    go to youtube
    take me to youtube

Rather than teaching the parser every variation, this layer rewrites them all
to ``open youtube`` first.  The parser then has one phrasing to match, and the
intent catalogue stays small.

Rules live in ``commands.yaml`` and use the same ``{slot}`` template syntax as
intent patterns, so there is one notation to learn::

    normalization:
      rewrites:
        - from: "open (browser|chrome) (to|in) {rest}"
          to:   "open {rest}"

Rules are whole-utterance (anchored), applied in order, and re-applied until
the text stops changing or ``max_passes`` is reached - so chains like
"take me to youtube in the browser" resolve in two hops.  Everything here is
deterministic; there is no model and no scoring.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from core.logger import get_logger
from utils.config import NormalizationConfig
from utils.helpers import normalize_text

__all__ = [
    "Normalizer",
    "NullNormalizer",
    "RewriteRule",
    "RuleBasedNormalizer",
]

_LOGGER = get_logger(__name__)

_SLOT_RE = re.compile(r"\{(?P<name>[a-z_][a-z0-9_]*)\}")


@runtime_checkable
class Normalizer(Protocol):
    """Rewrites an utterance into its canonical form."""

    def normalize(self, text: str) -> str:
        """Return the canonical phrasing of *text*."""


class NullNormalizer:
    """Only tidies whitespace, casing and punctuation.  The safe default."""

    def normalize(self, text: str) -> str:
        return normalize_text(text)


@dataclass(frozen=True, slots=True)
class RewriteRule:
    """One compiled rewrite."""

    regex: re.Pattern[str]
    replacement: str
    source: str

    def apply(self, text: str) -> str | None:
        """Return the rewritten text, or ``None`` when the rule does not fire."""
        match = self.regex.match(text)
        if match is None:
            return None

        captured = match.groupdict()
        if any(not (value or "").strip() for value in captured.values()):
            return None  # an empty capture means the phrasing was incomplete

        result = self.replacement
        for name, value in captured.items():
            result = result.replace(f"{{{name}}}", value.strip())
        return " ".join(result.split())


def compile_rewrite(source: str, target: str) -> list[RewriteRule]:
    """Compile one configured rule into (possibly several) anchored rules.

    ``(a|b)`` alternation is expanded first - the same expansion the intent
    patterns use - so one configured line can cover a dozen phrasings.
    """
    # Imported here to keep the module import graph one directional; the parser
    # owns the template syntax, this module only borrows it.
    from core.parser import expand_template

    rules: list[RewriteRule] = []
    for expansion in expand_template(source):
        lowered = " ".join(expansion.strip().lower().split())
        parts: list[str] = []
        cursor = 0

        for match in _SLOT_RE.finditer(lowered):
            literal = normalize_text(lowered[cursor : match.start()])
            if literal:
                parts.append(r"\s+".join(re.escape(word) for word in literal.split()))
            parts.append(rf"(?P<{match.group('name')}>.+?)")
            cursor = match.end()

        tail = normalize_text(lowered[cursor:])
        if tail:
            parts.append(r"\s+".join(re.escape(word) for word in tail.split()))

        if not parts:
            continue
        rules.append(
            RewriteRule(
                regex=re.compile(rf"^{r'\s+'.join(parts)}$"),
                replacement=" ".join(target.strip().lower().split()),
                source=expansion,
            )
        )
    return rules


class RuleBasedNormalizer:
    """Deterministic, configuration driven normalisation."""

    def __init__(self, settings: NormalizationConfig) -> None:
        self._max_passes = max(settings.max_passes, 1)
        self._fillers = tuple(
            filler
            for filler in (normalize_text(item) for item in settings.fillers)
            if filler
        )
        self._rules: tuple[RewriteRule, ...] = tuple(
            rule
            for configured in settings.rewrites
            for rule in compile_rewrite(configured.source, configured.target)
        )
        _LOGGER.debug(
            "Compiled %d rewrite rule(s) and %d filler(s)",
            len(self._rules),
            len(self._fillers),
        )

    @property
    def rules(self) -> tuple[RewriteRule, ...]:
        return self._rules

    def normalize(self, text: str) -> str:
        """Tidy, strip fillers, then rewrite until stable."""
        current = self._strip_fillers(normalize_text(text))
        if not current:
            return ""

        for _ in range(self._max_passes):
            rewritten = self._rewrite_once(current)
            if rewritten == current:
                break
            current = rewritten

        if current != normalize_text(text):
            _LOGGER.debug("Normalised %r -> %r", normalize_text(text), current)
        return current

    def _strip_fillers(self, text: str) -> str:
        """Remove politeness and padding wherever it appears."""
        current = text
        for filler in self._fillers:
            # Word boundaries only: dropping "a" must not gut "backend".
            current = re.sub(rf"(?:^|\s){re.escape(filler)}(?=\s|$)", " ", current)
        return " ".join(current.split())

    def _rewrite_once(self, text: str) -> str:
        for rule in self._rules:
            rewritten = rule.apply(text)
            if rewritten is not None and rewritten != text:
                return rewritten
        return text
