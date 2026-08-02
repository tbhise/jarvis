"""Tests for the capability registry - the single source the LLM prompt and
the JSON validator both read from."""

from __future__ import annotations

from core.capabilities import (
    CAPABILITIES,
    Capability,
    ParameterSpec,
    allowed_action_types,
    get,
    render_for_prompt,
)
from core.models import ActionType


def test_every_capability_maps_to_a_real_action_type() -> None:
    for capability in CAPABILITIES:
        assert isinstance(capability.action_type, ActionType)


def test_no_duplicate_action_types() -> None:
    types = [c.action_type for c in CAPABILITIES]
    assert len(types) == len(set(types))


def test_get_finds_a_registered_capability() -> None:
    capability = get(ActionType.OPEN_APPLICATION)
    assert capability is not None
    assert capability.description


def test_get_returns_none_for_an_unregistered_type() -> None:
    assert get(ActionType.GIT_PULL) is None


def test_allowed_action_types_matches_the_registry_order() -> None:
    assert allowed_action_types() == tuple(c.action_type for c in CAPABILITIES)


def test_close_application_requires_confirmation() -> None:
    capability = get(ActionType.CLOSE_APPLICATION)
    assert capability is not None
    assert capability.requires_confirmation is True


def test_open_application_does_not_require_confirmation() -> None:
    capability = get(ActionType.OPEN_APPLICATION)
    assert capability is not None
    assert capability.requires_confirmation is False


def test_destructive_git_pull_is_not_in_the_registry_at_all() -> None:
    """Rule-only, even with confirmation support available."""
    assert get(ActionType.GIT_PULL) is None
    assert ActionType.GIT_PULL not in allowed_action_types()


def test_render_for_prompt_lists_every_capability() -> None:
    rendered = render_for_prompt()
    for capability in CAPABILITIES:
        assert capability.action_type.value in rendered


def test_prompt_line_marks_optional_parameters() -> None:
    capability = Capability(
        ActionType.OPEN_FOLDER,
        "test",
        (
            ParameterSpec("path", "string"),
            ParameterSpec("target", "string", required=False),
        ),
    )
    line = capability.prompt_line()
    assert '"path": <string>' in line
    assert '"target": <string> (optional)' in line


def test_prompt_line_shows_allowed_values() -> None:
    capability = Capability(
        ActionType.OPEN_FOLDER,
        "test",
        (ParameterSpec("target", "string", allowed_values=("explorer", "editor")),),
    )
    assert '"explorer" | "editor"' in capability.prompt_line()
