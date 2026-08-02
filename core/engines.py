"""Runtime engine resolution: what's *configured* versus what can actually
run on this machine.

Whisper, Piper and openWakeWord are the default engines as of v1.0, but all
three are optional extras (see ``requirements.txt``) - a configuration that
names one is only usable once its dependency is actually present. Rather
than fail startup outright, :class:`~core.config_service.ConfigService`
resolves the configured choice against what is actually available and falls
back to the always-available alternative - once, at config-build time - so
every consumer (the assistant loop, diagnostics, the dashboard) sees the one
engine that will actually run. That also satisfies "only one speech engine
is active at runtime": resolution happens before anything is built, so the
factories in ``speech/*.py`` never see a name they cannot honour.
"""

from __future__ import annotations

import importlib.util
import shutil
from dataclasses import dataclass, replace
from pathlib import Path

from core.logger import get_logger
from utils.config import AppConfig

__all__ = ["EngineResolution", "resolve_engines"]

_LOGGER = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class EngineResolution:
    """One downgrade that happened: what was asked for, what runs instead, why."""

    setting: str
    requested: str
    active: str
    reason: str


def _whisper_available() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


def _openwakeword_available() -> bool:
    return importlib.util.find_spec("openwakeword") is not None


def _piper_available(executable: str, model: str | None) -> bool:
    if not model or not Path(model).is_file():
        return False
    return bool(shutil.which(executable) or Path(executable).is_file())


def resolve_engines(config: AppConfig) -> tuple[AppConfig, tuple[EngineResolution, ...]]:
    """Downgrade any configured engine whose dependency is missing.

    Returns the config every consumer should actually use (unchanged, by
    identity, when nothing needed to change) plus a record of what happened
    for logging - empty when nothing did.
    """
    resolutions: list[EngineResolution] = []

    speech = config.speech
    if speech.engine == "whisper" and not _whisper_available():
        resolutions.append(
            EngineResolution(
                "speech.engine",
                "whisper",
                "speech_recognition",
                "faster-whisper is not installed",
            )
        )
        speech = replace(speech, engine="speech_recognition")

    tts = config.tts
    if tts.engine == "piper" and not _piper_available(
        tts.piper.executable, tts.piper.model
    ):
        resolutions.append(
            EngineResolution(
                "tts.engine",
                "piper",
                "pyttsx3",
                "the Piper executable or voice model was not found",
            )
        )
        tts = replace(tts, engine="pyttsx3")

    wake_word = config.wake_word
    if wake_word.engine == "openwakeword" and not _openwakeword_available():
        resolutions.append(
            EngineResolution(
                "wake_word.engine", "openwakeword", "text", "openwakeword is not installed"
            )
        )
        wake_word = replace(wake_word, engine="text")

    if not resolutions:
        return config, ()

    for resolution in resolutions:
        _LOGGER.warning(
            "%s: %r requested but unavailable (%s) - using %r instead",
            resolution.setting,
            resolution.requested,
            resolution.reason,
            resolution.active,
        )

    return replace(config, speech=speech, tts=tts, wake_word=wake_word), tuple(resolutions)
