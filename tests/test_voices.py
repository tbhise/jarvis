"""Tests for the Voice Manager: discovery, friendly names, and the API."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from api.state import AppState
from core.config_service import ConfigService
from core.voices import discover_voices, friendly_name
from utils.config import AppConfig


def make_voice(directory: Path, stem: str, *, with_config: bool = True) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    model = directory / f"{stem}.onnx"
    model.write_bytes(b"")
    if with_config:
        model.with_suffix(".onnx.json").write_text("{}", encoding="utf-8")
    return model


# ---------------------------------------------------------------------------
# friendly_name
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stem", "expected"),
    [
        ("en_US-amy-medium", "Amy (English, US) - medium"),
        ("en_GB-alan-low", "Alan (English, GB) - low"),
        ("de_DE-thorsten-high", "Thorsten (German, DE) - high"),
        ("en_US-ryan", "Ryan (English, US)"),
    ],
)
def test_friendly_names_follow_pipers_convention(stem: str, expected: str) -> None:
    assert friendly_name(stem) == expected


def test_a_custom_named_model_keeps_its_own_name() -> None:
    """Not every voice follows the convention; it must still be selectable."""
    assert friendly_name("my_custom_voice") == "my_custom_voice"


# ---------------------------------------------------------------------------
# discover_voices
# ---------------------------------------------------------------------------


def test_voices_are_found_under_the_project_voices_directory(
    config: AppConfig, workspace_root: Path
) -> None:
    make_voice(workspace_root / "voices", "en_US-amy-medium")

    found = discover_voices(config)

    assert [v.name for v in found] == ["en_US-amy-medium"]
    assert found[0].display == "Amy (English, US) - medium"
    assert found[0].usable is True


def test_a_voice_missing_its_json_is_listed_but_marked_unusable(
    config: AppConfig, workspace_root: Path
) -> None:
    make_voice(workspace_root / "voices", "en_US-amy-medium", with_config=False)

    found = discover_voices(config)

    assert len(found) == 1 and found[0].usable is False


def test_the_configured_models_own_directory_is_searched(
    config: AppConfig, tmp_path: Path
) -> None:
    """A voice pointed at from anywhere still lists its siblings."""
    elsewhere = tmp_path / "piper-voices"
    configured = make_voice(elsewhere, "en_GB-alan-low")
    make_voice(elsewhere, "en_US-amy-medium")

    with_model = replace(
        config,
        tts=replace(config.tts, piper=replace(config.tts.piper, model=str(configured))),
    )

    assert {v.name for v in discover_voices(with_model)} == {
        "en_GB-alan-low",
        "en_US-amy-medium",
    }


def test_no_voices_installed_is_an_empty_list_not_an_error(config: AppConfig) -> None:
    assert discover_voices(config) == []


def test_the_same_voice_reachable_two_ways_is_listed_once(
    config: AppConfig, workspace_root: Path
) -> None:
    voice = make_voice(workspace_root / "voices", "en_US-amy-medium")
    with_model = replace(
        config, tts=replace(config.tts, piper=replace(config.tts.piper, model=str(voice)))
    )
    assert len(discover_voices(with_model)) == 1


# ---------------------------------------------------------------------------
# /api/voices
# ---------------------------------------------------------------------------


@pytest.fixture
def voice_client(tmp_path: Path, config_dir: Path, workspace_root: Path):
    service = ConfigService(
        db_path=tmp_path / "friday.db", config_dir=config_dir, root_dir=workspace_root
    )
    return TestClient(create_app(AppState(config_service=service))), service


def test_listing_voices_marks_the_selected_one(voice_client, workspace_root: Path) -> None:
    client, service = voice_client
    voice = make_voice(workspace_root / "voices", "en_US-amy-medium")
    make_voice(workspace_root / "voices", "en_GB-alan-low")

    client.put("/api/voices/selected", json={"path": str(voice)})
    rows = client.get("/api/voices").json()

    selected = [r for r in rows if r["selected"]]
    assert [r["name"] for r in selected] == ["en_US-amy-medium"]
    del service


def test_selecting_a_voice_persists_it_and_switches_the_engine(
    voice_client, workspace_root: Path
) -> None:
    client, service = voice_client
    voice = make_voice(workspace_root / "voices", "en_US-amy-medium")

    assert client.put("/api/voices/selected", json={"path": str(voice)}).status_code == 200

    tts = client.get("/api/settings/tts").json()["data"]
    assert tts["engine"] == "piper"
    assert Path(tts["piper"]["model"]) == voice.resolve()
    # And the running configuration already reflects it.
    assert Path(service.config.tts.piper.model) == voice.resolve()


def test_selecting_preserves_other_tts_settings(voice_client, workspace_root: Path) -> None:
    client, _ = voice_client
    client.put("/api/settings/tts", json={"data": {"engine": "pyttsx3", "rate": 210}})
    voice = make_voice(workspace_root / "voices", "en_US-amy-medium")

    client.put("/api/voices/selected", json={"path": str(voice)})

    assert client.get("/api/settings/tts").json()["data"]["rate"] == 210


def test_selecting_a_missing_voice_is_a_404(voice_client, tmp_path: Path) -> None:
    client, _ = voice_client
    resp = client.put("/api/voices/selected", json={"path": str(tmp_path / "nope.onnx")})
    assert resp.status_code == 404


def test_selecting_a_voice_without_its_json_is_rejected(
    voice_client, workspace_root: Path
) -> None:
    client, _ = voice_client
    voice = make_voice(workspace_root / "voices", "en_US-amy-medium", with_config=False)

    resp = client.put("/api/voices/selected", json={"path": str(voice)})

    assert resp.status_code == 400
    assert "onnx.json" in resp.json()["detail"]


def test_previewing_a_missing_voice_is_a_404(voice_client, tmp_path: Path) -> None:
    client, _ = voice_client
    resp = client.post("/api/voices/preview", json={"path": str(tmp_path / "nope.onnx")})
    assert resp.status_code == 404


def test_preview_reports_a_broken_voice_as_a_client_error(
    voice_client, workspace_root: Path
) -> None:
    """No Piper binary on this machine - the user needs to know that, and it
    is not a server fault."""
    client, _ = voice_client
    voice = make_voice(workspace_root / "voices", "en_US-amy-medium")

    resp = client.post("/api/voices/preview", json={"path": str(voice)})

    assert resp.status_code == 400
    assert resp.json()["detail"]


def test_no_voices_installed_lists_empty(voice_client) -> None:
    client, _ = voice_client
    assert client.get("/api/voices").json() == []
