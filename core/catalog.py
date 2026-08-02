"""Resolving a spoken target to a typed entry in the configured catalogue.

This is what makes "open X" a *typed* intent rather than a string.  Given the
word "youtube", is that a website, an application, a project, a folder or a
workspace group?  The answer comes from configuration, so the classification is
entirely deterministic and changes when your ``commands.yaml`` changes.

Search order is deliberate and documented:

1. **websites** - so "open youtube" reaches the site, not a coincidentally
   similar project name;
2. **applications** - "open chrome";
3. **projects** - "open backend";
4. **folders** - "open downloads";
5. **workspace groups** - "open work".

Exact and alias matches are tried across *every* category before any fuzzy
matching is attempted, so a fuzzy website match can never beat an exact
application name.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from core.logger import get_logger
from core.models import IntentType
from utils.config import AppConfig, alias_index
from utils.helpers import best_match, exact_match

__all__ = [
    "ConfigTargetResolver",
    "NullTargetResolver",
    "TargetMatch",
    "TargetResolver",
]

_LOGGER = get_logger(__name__)

#: A bare domain: "open github.com".
_DOMAIN_RE = re.compile(r"^[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)+$")

#: Top level domains recognised when the dot has been lost.  Normalisation
#: strips punctuation, so "github.com" and "github dot com" both arrive here as
#: "github com"; rejoining is only safe for a closed list of known endings.
_KNOWN_TLDS = frozenset(
    {
        "com",
        "net",
        "org",
        "io",
        "dev",
        "ai",
        "co",
        "me",
        "app",
        "edu",
        "gov",
        "uk",
        "de",
        "fr",
        "in",
        "sh",
        "xyz",
    }
)


@dataclass(frozen=True, slots=True)
class TargetMatch:
    """What a spoken target turned out to be.

    Attributes:
        kind: The typed classification.
        key: The canonical configuration key, not the words that were spoken.
        value: The useful payload - a URL for websites, a path for projects and
            folders, the key again for applications and groups.
        spoken: What the user actually said, kept for messages.
    """

    kind: IntentType
    key: str
    value: str = ""
    spoken: str = ""


@runtime_checkable
class TargetResolver(Protocol):
    """Classifies a spoken target against the configured catalogue."""

    def resolve(self, spoken: str) -> TargetMatch | None:
        """Return what *spoken* refers to, or ``None`` when nothing matches."""


class NullTargetResolver:
    """Resolves nothing.  The default, so the parser works without config."""

    def resolve(self, spoken: str) -> TargetMatch | None:
        return None


class ConfigTargetResolver:
    """Resolves against :class:`~utils.config.AppConfig`."""

    def __init__(self, config: AppConfig, *, allow_bare_domains: bool = True) -> None:
        self._config = config
        self._allow_bare_domains = allow_bare_domains

    def resolve(self, spoken: str) -> TargetMatch | None:
        target = (spoken or "").strip()
        if not target:
            return None

        # Exact and alias hits first, in priority order, across everything.
        for kind, entries in self._categories():
            key = exact_match(target, alias_index(entries))
            if key is not None:
                return self._build(kind, key, target)

        # "open github.com" - a domain nobody had to configure.
        domain = self._as_domain(target)
        if domain is not None:
            return domain

        # Only now allow fuzzy matching, again in priority order.
        for kind, entries in self._categories():
            key = best_match(target, alias_index(entries))
            if key is not None:
                _LOGGER.debug("Fuzzy resolved %r to %s %r", target, kind, key)
                return self._build(kind, key, target)

        return None

    # -- internals ----------------------------------------------------------

    def _categories(self) -> tuple[tuple[IntentType, Mapping[str, Any]], ...]:
        """Categories in search order.  Websites first, by design.

        Drives sit after folders: "downloads" should stay a folder even if a
        drive happens to be aliased similarly.
        """
        return (
            (IntentType.OPEN_WEBSITE, self._config.websites),
            (IntentType.OPEN_APPLICATION, self._config.applications),
            (IntentType.OPEN_PROJECT, self._config.projects),
            (IntentType.OPEN_FOLDER, self._config.folders),
            (IntentType.OPEN_DRIVE, self._config.drives),
            (IntentType.OPEN_WORKSPACE, self._config.routines),
        )

    def resolve_application(self, spoken: str) -> str | None:
        """Resolve a spoken application name to its configuration key.

        Used for "open sys **in vscode**", where the second half of the phrase
        names a tool rather than a thing to open.
        """
        target = (spoken or "").strip()
        if not target:
            return None
        index = alias_index(self._config.applications)
        return exact_match(target, index) or best_match(target, index)

    def _build(self, kind: IntentType, key: str, spoken: str) -> TargetMatch:
        """Attach the payload that matters for this kind of target.

        Applications and workspace groups carry no payload - their key *is* the
        useful value, and inventing a path for them would be noise.
        """
        value = ""
        if kind is IntentType.OPEN_WEBSITE:
            value = self._config.websites[key].url
        elif kind is IntentType.OPEN_PROJECT:
            value = str(self._config.projects[key].path)
        elif kind is IntentType.OPEN_FOLDER:
            value = str(self._config.folders[key].path)
        elif kind is IntentType.OPEN_DRIVE:
            value = str(self._config.drives[key].path)
        return TargetMatch(kind=kind, key=key, value=value, spoken=spoken)

    def _as_domain(self, target: str) -> TargetMatch | None:
        """Treat something that looks like a domain as a website.

        Deliberately narrow: the last word must be a known top level domain.
        That makes "open github.com" and "open github dot com" work without
        configuration, while "open mail merge" stays unresolved rather than
        becoming a URL.
        """
        if not self._allow_bare_domains:
            return None

        candidate = _DOMAIN_RE.match(target.replace(" ", ""))
        if candidate is None:
            # Punctuation is stripped before the parser sees the text, so a
            # domain arrives as separate words.  Rejoin only on a known TLD.
            words = [word for word in target.split() if word != "dot"]
            if len(words) < 2 or words[-1] not in _KNOWN_TLDS:
                return None
            host = ".".join(words)
            if _DOMAIN_RE.match(host) is None:
                return None
        else:
            host = candidate.group(0)

        _LOGGER.debug("Treating %r as the domain %s", target, host)
        return TargetMatch(
            kind=IntentType.OPEN_WEBSITE,
            key=host,
            value=f"https://{host}",
            spoken=target,
        )
