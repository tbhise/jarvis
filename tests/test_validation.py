"""Tests for startup configuration validation."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from core.validation import validate_config
from utils.config import (
    AppConfig,
    ApplicationConfig,
    DefaultsConfig,
    FolderConfig,
    IntentDefinition,
    RoutineConfig,
)


def report_for(config: AppConfig, **kwargs: object):
    return validate_config(config, check_filesystem=False, **kwargs)  # type: ignore[arg-type]


def locations(issues) -> list[str]:
    return [issue.location for issue in issues]


def messages(issues) -> str:
    return " | ".join(issue.message for issue in issues)


# ---------------------------------------------------------------------------
# A healthy configuration
# ---------------------------------------------------------------------------


def test_the_test_fixture_configuration_is_valid(config: AppConfig) -> None:
    assert report_for(config).ok


def test_the_shipped_configuration_is_valid() -> None:
    """The config committed to the repository must never contain errors."""
    from utils.config import load_config, project_root

    report = validate_config(load_config(project_root() / "config"))
    assert report.ok, report.render()


# ---------------------------------------------------------------------------
# Duplicate aliases
# ---------------------------------------------------------------------------


def test_duplicate_alias_between_projects_is_an_error(config: AppConfig) -> None:
    clashing = replace(config.projects["frontend"], aliases=("api",))  # backend owns "api"
    broken = replace(config, projects={**config.projects, "frontend": clashing})

    report = report_for(broken)

    assert not report.ok
    assert "api" in messages(report.errors)


def test_duplicate_alias_across_sections_is_an_error(config: AppConfig) -> None:
    """A folder and a project answering to one word is always a bug."""
    folder = FolderConfig(name="api", path=Path("C:/tmp"), aliases=())
    broken = replace(config, folders={**config.folders, "api": folder})

    report = report_for(broken)

    assert not report.ok
    assert any("already used by" in issue.message for issue in report.errors)


def test_an_entrys_own_name_is_not_a_duplicate(config: AppConfig) -> None:
    assert report_for(config).ok


def test_distinct_aliases_are_fine(config: AppConfig) -> None:
    project = replace(config.projects["frontend"], aliases=("web", "client"))
    updated = replace(config, projects={**config.projects, "frontend": project})
    assert report_for(updated).ok


# ---------------------------------------------------------------------------
# Workspace groups
# ---------------------------------------------------------------------------


def test_workspace_naming_an_unknown_project_is_an_error(config: AppConfig) -> None:
    broken = replace(
        config,
        routines={"work": RoutineConfig(name="work", projects=("nonexistent",))},
    )

    report = report_for(broken)

    assert not report.ok
    assert "nonexistent" in messages(report.errors)


def test_workspace_naming_an_unknown_application_is_an_error(config: AppConfig) -> None:
    broken = replace(
        config,
        routines={"work": RoutineConfig(name="work", applications=("photoshop",))},
    )
    assert not report_for(broken).ok


def test_an_empty_workspace_is_a_warning(config: AppConfig) -> None:
    updated = replace(config, routines={"empty": RoutineConfig(name="empty")})
    report = report_for(updated)

    assert report.ok
    assert any("empty" in issue.message for issue in report.warnings)


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------


def test_invalid_browser_url_is_an_error(config: AppConfig) -> None:
    project = replace(config.projects["backend"], browser="file:///C:/Windows/win.ini")
    broken = replace(config, projects={**config.projects, "backend": project})

    report = report_for(broken)

    assert not report.ok
    assert "scheme" in messages(report.errors)


def test_bare_host_browser_url_is_accepted(config: AppConfig) -> None:
    project = replace(config.projects["backend"], browser="localhost:8000")
    updated = replace(config, projects={**config.projects, "backend": project})
    assert report_for(updated).ok


def test_out_of_range_port_is_an_error(config: AppConfig) -> None:
    project = replace(config.projects["backend"], port=99999)
    broken = replace(config, projects={**config.projects, "backend": project})
    assert not report_for(broken).ok


def test_start_command_outside_the_allow_list_is_an_error(config: AppConfig) -> None:
    project = replace(config.projects["backend"], start="format c:")
    broken = replace(config, projects={**config.projects, "backend": project})

    report = report_for(broken)

    assert not report.ok
    assert "not permitted" in messages(report.errors)
    assert "allowed_commands" in report.render()


def test_test_command_outside_the_allow_list_is_an_error(config: AppConfig) -> None:
    project = replace(config.projects["backend"], test_command="curl evil.example")
    broken = replace(config, projects={**config.projects, "backend": project})
    assert not report_for(broken).ok


def test_missing_project_path_is_a_warning_not_an_error(config: AppConfig) -> None:
    """You may not have cloned it yet - that should not stop Jarvis starting."""
    project = replace(config.projects["backend"], path=Path("C:/definitely/not/here"))
    updated = replace(config, projects={**config.projects, "backend": project})

    report = validate_config(updated, check_filesystem=True)

    assert report.ok
    assert any("does not exist" in issue.message for issue in report.warnings)


def test_missing_executable_is_a_warning(config: AppConfig) -> None:
    application = ApplicationConfig(name="ghost", executable="definitely-not-installed.exe")
    updated = replace(config, applications={**config.applications, "ghost": application})

    report = validate_config(updated, check_filesystem=True)

    assert report.ok
    assert any("executable not found" in issue.message for issue in report.warnings)


# ---------------------------------------------------------------------------
# Defaults and engines
# ---------------------------------------------------------------------------


def test_unknown_default_project_is_an_error(config: AppConfig) -> None:
    broken = replace(config, defaults=DefaultsConfig(project="nonexistent"))
    assert not report_for(broken).ok


def test_unknown_editor_is_an_error(config: AppConfig) -> None:
    broken = replace(config, workspace=replace(config.workspace, editor="emacs"))

    report = report_for(broken)

    assert not report.ok
    assert "settings.yaml:workspace.editor" in locations(report.errors)


# ---------------------------------------------------------------------------
# Intents and security
# ---------------------------------------------------------------------------


def test_no_intents_is_a_warning(config: AppConfig) -> None:
    report = report_for(replace(config, intents=()))
    assert report.ok
    assert any("no intents" in issue.message for issue in report.warnings)


def test_a_pattern_claimed_by_two_intents_is_a_warning(config: AppConfig) -> None:
    duplicated = (
        IntentDefinition(name="first", patterns=("do the thing",)),
        IntentDefinition(name="second", patterns=("do the thing",)),
    )
    report = report_for(replace(config, intents=duplicated))

    assert report.ok
    assert any("also used by" in issue.message for issue in report.warnings)


def test_bypassing_the_command_allow_list_is_a_warning(config: AppConfig) -> None:
    updated = replace(
        config, security=replace(config.security, allow_unlisted_commands=True)
    )
    report = report_for(updated)

    assert report.ok
    assert any("allow list is bypassed" in issue.message for issue in report.warnings)


def test_empty_path_roots_is_a_warning(config: AppConfig) -> None:
    updated = replace(config, security=replace(config.security, allowed_path_roots=()))
    assert any(
        "anywhere on disk" in issue.message for issue in report_for(updated).warnings
    )


# ---------------------------------------------------------------------------
# Presentation
# ---------------------------------------------------------------------------


def test_report_renders_friendly_text_not_a_traceback(config: AppConfig) -> None:
    broken = replace(config, defaults=DefaultsConfig(project="nope"))

    rendered = report_for(broken).render()

    assert "Traceback" not in rendered
    assert "commands.yaml:defaults.project" in rendered
    assert "must be fixed" in rendered


def test_hints_are_included(config: AppConfig) -> None:
    project = replace(config.projects["backend"], start="format c:")
    broken = replace(config, projects={**config.projects, "backend": project})

    assert "->" in report_for(broken).render()


def test_a_clean_report_renders_empty(config: AppConfig) -> None:
    assert report_for(config).render() == ""


def test_report_is_truthy_only_when_there_are_no_errors(config: AppConfig) -> None:
    assert bool(report_for(config))
    assert not bool(report_for(replace(config, defaults=DefaultsConfig(project="nope"))))


def test_warnings_do_not_make_a_report_invalid(config: AppConfig) -> None:
    updated = replace(config, routines={"empty": RoutineConfig(name="empty")})
    report = report_for(updated)
    assert report.ok and report.warnings


@pytest.mark.parametrize("check_filesystem", [True, False])
def test_validation_never_raises(config: AppConfig, check_filesystem: bool) -> None:
    """Validation reports problems; it must never become one."""
    assert validate_config(config, check_filesystem=check_filesystem) is not None
