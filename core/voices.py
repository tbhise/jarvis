"""Discovering installed Piper voices.

Piper voices are a pair of files - ``<name>.onnx`` plus a ``.onnx.json``
config - downloaded by hand rather than installed by a package manager, so
"which voices do I have?" is a filesystem question. This module answers it
for the Settings page's voice picker; applying a choice is an ordinary
``tts.piper.model`` settings write, so nothing new is needed for that.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from core.logger import get_logger
from utils.config import AppConfig, user_data_root

__all__ = ["PiperVoice", "discover_voices", "friendly_name"]

_LOGGER = get_logger(__name__)

#: Piper's own naming convention: `en_US-amy-medium.onnx`.
_QUALITIES = {"x_low", "xlow", "low", "medium", "high"}

_LANGUAGES = {
    "en": "English",
    "de": "German",
    "es": "Spanish",
    "fr": "French",
    "it": "Italian",
    "nl": "Dutch",
    "pl": "Polish",
    "pt": "Portuguese",
    "ru": "Russian",
    "zh": "Chinese",
}


@dataclass(frozen=True, slots=True)
class PiperVoice:
    """One installed ``.onnx`` voice model."""

    path: str
    name: str
    display: str
    #: False when the companion ``.onnx.json`` is missing - Piper needs both,
    #: so the picker can show it greyed out rather than let it fail at synthesis.
    usable: bool


def friendly_name(stem: str) -> str:
    """``en_US-amy-medium`` -> ``Amy (English, US) - medium``.

    Falls back to the raw stem for anything not following Piper's convention:
    a custom-named model should still be selectable, just less prettily.
    """
    parts = stem.split("-")
    if len(parts) < 2:
        return stem

    locale, speaker = parts[0], parts[1]
    quality = parts[2] if len(parts) > 2 and parts[2].lower() in _QUALITIES else ""

    language, _, region = locale.partition("_")
    label = _LANGUAGES.get(language.lower(), language)
    if region:
        label = f"{label}, {region.upper()}"

    display = f"{speaker.replace('_', ' ').title()} ({label})"
    return f"{display} - {quality}" if quality else display


def _search_roots(config: AppConfig) -> list[Path]:
    """Where a voice might live, most specific first.

    The configured model's own directory is included so a voice pointed at
    from anywhere still shows up beside its siblings in the picker.
    """
    roots: list[Path] = []
    configured = config.tts.piper.model
    if configured:
        roots.append(Path(configured).expanduser().parent)
    roots.append(config.root_dir / "voices")
    roots.append(user_data_root() / "voices")

    unique: list[Path] = []
    for root in roots:
        if root not in unique:
            unique.append(root)
    return unique


def discover_voices(config: AppConfig) -> list[PiperVoice]:
    """Every ``.onnx`` voice found on this machine, newest-looking first.

    Never raises: an unreadable or missing directory just contributes
    nothing, so a machine with no voices at all gets an empty list rather
    than an error page.
    """
    found: dict[str, PiperVoice] = {}

    for root in _search_roots(config):
        if not root.is_dir():
            continue
        try:
            entries = sorted(root.glob("*.onnx"))
        except OSError:
            _LOGGER.debug("Could not read voice directory %s", root, exc_info=True)
            continue
        for model in entries:
            resolved = str(model.resolve())
            if resolved in found:
                continue
            found[resolved] = PiperVoice(
                path=resolved,
                name=model.stem,
                display=friendly_name(model.stem),
                usable=model.with_suffix(".onnx.json").is_file(),
            )

    return sorted(found.values(), key=lambda voice: voice.display.lower())
