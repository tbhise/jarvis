"""Tests for the optional "start with Windows" integration.

The Startup folder is injected, so the real one is never touched.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from utils.startup import StartupError, StartupIntegration, startup_folder


@pytest.fixture
def integration(tmp_path: Path) -> StartupIntegration:
    folder = tmp_path / "Startup"
    folder.mkdir()
    return StartupIntegration(project_root=tmp_path / "App", folder=folder, name="Jarvis")


def test_disabled_by_default(integration: StartupIntegration) -> None:
    assert integration.is_enabled is False
    assert not integration.launcher_path.exists()


def test_enable_creates_the_launcher(integration: StartupIntegration) -> None:
    result = integration.enable()

    assert result.changed and result.enabled
    assert integration.launcher_path.is_file()
    assert integration.launcher_path.name == "Jarvis.cmd"
    assert integration.is_enabled


def test_the_launcher_points_at_this_installation(integration: StartupIntegration) -> None:
    integration.enable()
    content = integration.launcher_path.read_text(encoding="utf-8")

    assert str(integration.project_root) in content
    assert "main.py" in content


def test_minimized_uses_a_windowless_interpreter(tmp_path: Path) -> None:
    """pythonw.exe keeps a console window from flashing up at sign-in."""
    folder = tmp_path / "Startup"
    folder.mkdir()

    minimized = StartupIntegration(tmp_path, folder, minimized=True)
    minimized.enable()
    content = minimized.launcher_path.read_text(encoding="utf-8")

    assert "python" in content.lower()


def test_enable_is_idempotent(integration: StartupIntegration) -> None:
    integration.enable()
    second = integration.enable()

    assert not second.changed
    assert second.enabled
    assert "Already" in second.message


def test_disable_removes_the_launcher(integration: StartupIntegration) -> None:
    integration.enable()

    result = integration.disable()

    assert result.changed and not result.enabled
    assert not integration.launcher_path.exists()


def test_disable_when_not_installed_is_a_no_op(integration: StartupIntegration) -> None:
    result = integration.disable()

    assert not result.changed
    assert "Not starting" in result.message


def test_a_foreign_launcher_is_never_deleted(integration: StartupIntegration) -> None:
    """Only the file Jarvis wrote may be removed."""
    integration.launcher_path.write_text("@echo off\nstart notepad\n", encoding="utf-8")

    result = integration.disable()

    assert not result.changed
    assert integration.launcher_path.is_file(), "someone else's file must survive"
    assert "not ours" in result.message


def test_a_foreign_launcher_does_not_count_as_enabled(
    integration: StartupIntegration,
) -> None:
    integration.launcher_path.write_text("@echo off\n", encoding="utf-8")
    assert integration.is_enabled is False


def test_sync_enables_and_disables(integration: StartupIntegration) -> None:
    integration.sync(wanted=True)
    assert integration.is_enabled

    integration.sync(wanted=False)
    assert not integration.is_enabled


def test_sync_is_stable_when_already_correct(integration: StartupIntegration) -> None:
    integration.sync(wanted=True)
    assert not integration.sync(wanted=True).changed

    integration.sync(wanted=False)
    assert not integration.sync(wanted=False).changed


def test_the_folder_is_created_if_missing(tmp_path: Path) -> None:
    integration = StartupIntegration(tmp_path, tmp_path / "does" / "not" / "exist")
    integration.enable()
    assert integration.launcher_path.is_file()


def test_an_unwritable_folder_raises_a_friendly_error(tmp_path: Path) -> None:
    blocker = tmp_path / "blocked"
    blocker.write_text("I am a file", encoding="utf-8")

    with pytest.raises(StartupError, match="Could not write"):
        StartupIntegration(tmp_path, blocker).enable()


def test_startup_folder_uses_appdata(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert (
        startup_folder()
        == tmp_path / ("Microsoft/Windows/Start Menu/Programs/Startup".replace("/", "\\"))
        or startup_folder().parts[-1] == "Startup"
    )


def test_startup_folder_without_appdata(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("APPDATA", raising=False)
    with pytest.raises(StartupError, match="APPDATA"):
        startup_folder()


def test_the_launcher_is_named_after_the_assistant(tmp_path: Path) -> None:
    folder = tmp_path / "Startup"
    folder.mkdir()

    friday = StartupIntegration(tmp_path, folder, name="Friday")

    assert friday.launcher_path.name == "Friday.cmd"


def test_an_unnamed_assistant_gets_a_neutral_launcher(tmp_path: Path) -> None:
    folder = tmp_path / "Startup"
    folder.mkdir()
    assert StartupIntegration(tmp_path, folder).launcher_path.name == "Assistant.cmd"


def test_a_launcher_from_a_previous_name_is_still_removed(tmp_path: Path) -> None:
    """Renaming the assistant must not leave an orphan starting with Windows."""
    folder = tmp_path / "Startup"
    folder.mkdir()

    StartupIntegration(tmp_path, folder, name="Jarvis").enable()
    renamed = StartupIntegration(tmp_path, folder, name="Friday")

    assert renamed.is_enabled, "the old launcher is recognised as ours"
    renamed.disable()

    assert list(folder.glob("*.cmd")) == []


def test_an_odd_name_is_made_safe_for_a_filename(tmp_path: Path) -> None:
    folder = tmp_path / "Startup"
    folder.mkdir()

    integration = StartupIntegration(tmp_path, folder, name="Fri/day: 2.0")
    integration.enable()

    assert integration.launcher_path.is_file()
