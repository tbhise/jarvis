"""Tests for the desktop runtime's testable surface: tray menu construction
and callback wiring, icon image generation, and console show/hide safety.

``TrayApp.run()`` / ``run_in_background()`` and pywebview's ``webview.start()``
pump real OS event loops and only make sense inside an interactive desktop
session - they are exercised by construction and by unit-testing the plain
functions/callbacks around them, not by actually running them here.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from core.branding import (
    APP_ID,
    PRODUCT_NAME,
    VERSION,
    VERSION_TUPLE,
    about_text,
    build_app_icon,
    write_ico,
)
from core.models import SpeechError
from desktop.app import _run_assistant
from desktop.console import hide_console, show_console
from desktop.single_instance import MUTEX_NAME, SingleInstance
from desktop.tray import TrayApp, TrayCallbacks, build_icon_image, build_menu
from desktop.window import (
    MIN_HEIGHT,
    MIN_WIDTH,
    WindowGeometry,
    parse_geometry,
)


def _callbacks(*, about: bool = False) -> tuple[TrayCallbacks, list[str]]:
    calls: list[str] = []
    callbacks = TrayCallbacks(
        on_open_dashboard=lambda: calls.append("open"),
        on_reload=lambda: calls.append("reload"),
        on_exit=lambda: calls.append("exit"),
        on_about=(lambda: calls.append("about")) if about else None,
    )
    return callbacks, calls


def test_build_icon_image_is_a_valid_rgba_image() -> None:
    image = build_icon_image(size=32)
    assert isinstance(image, Image.Image)
    assert image.size == (32, 32)
    assert image.mode == "RGBA"


def test_build_menu_has_the_required_items() -> None:
    callbacks, _ = _callbacks()
    menu = build_menu(callbacks)
    labels = [str(item) for item in menu if str(item) != "- - - -"]
    assert labels == ["Open Dashboard", "Reload configuration", "Exit"]


def test_build_menu_includes_about_when_a_handler_is_given() -> None:
    callbacks, _ = _callbacks(about=True)
    labels = [str(item) for item in build_menu(callbacks) if str(item) != "- - - -"]
    assert labels == [
        "Open Dashboard",
        "Reload configuration",
        f"About {PRODUCT_NAME} {VERSION}",
        "Exit",
    ]


def test_open_dashboard_is_the_default_item() -> None:
    """A plain left click on the tray icon must restore the window."""
    callbacks, _ = _callbacks()
    default = [item for item in build_menu(callbacks) if item.default]
    assert [str(item) for item in default] == ["Open Dashboard"]


def test_menu_items_invoke_the_right_callback() -> None:
    callbacks, calls = _callbacks()
    menu = build_menu(callbacks)
    clickable = [item for item in menu if callable(item) and str(item) != "- - - -"]

    for item in clickable:
        item(None)

    assert calls == ["open", "reload", "exit"]


def test_tray_app_constructs_with_generated_icon() -> None:
    callbacks, _ = _callbacks()
    app = TrayApp(title="Friday", callbacks=callbacks)
    # The tooltip carries the version so the running build is identifiable
    # from a hover, without opening the dashboard.
    assert app._icon.title == f"Friday {VERSION}"
    assert app._icon.icon.size == (64, 64)


def test_tray_stop_is_safe_before_the_icon_ever_ran() -> None:
    """Exit can be reached before run_in_background(); it must not raise."""
    callbacks, _ = _callbacks()
    TrayApp(title="Friday", callbacks=callbacks).stop()


def test_tray_notify_falls_back_to_logging_when_unsupported(monkeypatch) -> None:
    callbacks, _ = _callbacks()
    app = TrayApp(title="Friday", callbacks=callbacks)

    def _raise(*args: object, **kwargs: object) -> None:
        raise NotImplementedError

    monkeypatch.setattr(app._icon, "notify", _raise)
    app.notify("Friday", "hello")  # must not raise


def test_console_hide_show_are_safe_to_call() -> None:
    # No assertion on OS state - just that these never raise, on any platform.
    hide_console()
    show_console()


# ---------------------------------------------------------------------------
# Branding (v1.0)
# ---------------------------------------------------------------------------


def test_version_tuple_matches_the_version_string() -> None:
    """The installer and the Windows resource block read these separately;
    a mismatch would ship an exe whose properties disagree with its About box."""
    major, minor, patch, _ = VERSION_TUPLE
    assert f"{major}.{minor}.{patch}" == VERSION


def test_app_icon_renders_at_every_size_the_shell_asks_for() -> None:
    for size in (16, 32, 256):
        image = build_app_icon(size)
        assert image.size == (size, size)
        assert image.mode == "RGBA"


def test_app_icon_is_not_blank() -> None:
    """A silently empty icon would still 'work' everywhere and look broken."""
    assert build_app_icon(32).getbbox() is not None


def test_write_ico_produces_a_multi_resolution_icon(tmp_path) -> None:
    target = write_ico(tmp_path / "nested" / "friday.ico")
    assert target.is_file() and target.stat().st_size > 0

    with Image.open(target) as icon:
        assert icon.format == "ICO"
        # Windows picks per context; 16px (tray) and 256px (Explorer) must exist.
        assert {(16, 16), (256, 256)} <= set(icon.info["sizes"])


def test_about_text_names_the_configured_assistant() -> None:
    text = about_text("Jarvis")
    assert PRODUCT_NAME in text and VERSION in text
    assert "Jarvis" in text
    # The privacy promise is part of the product identity, not marketing.
    assert "No cloud storage" in text


# ---------------------------------------------------------------------------
# Window geometry persistence (v1.0)
# ---------------------------------------------------------------------------


def test_geometry_round_trips_through_json() -> None:
    original = WindowGeometry(width=1600, height=900)
    assert parse_geometry(original.to_json()) == original


def test_geometry_below_the_minimum_is_clamped() -> None:
    restored = parse_geometry(WindowGeometry(width=200, height=100).to_json())
    assert restored == WindowGeometry(width=MIN_WIDTH, height=MIN_HEIGHT)


def test_unreadable_geometry_falls_back_to_the_default_size() -> None:
    """A corrupt preference must not stop the window opening."""
    for raw in (None, "", "not json", "{}", '{"width": "wide"}', "[]"):
        assert parse_geometry(raw) == WindowGeometry()


# ---------------------------------------------------------------------------
# Single instance guard (v1.0)
# ---------------------------------------------------------------------------


def test_a_single_instance_reports_itself_unique() -> None:
    with SingleInstance("FridayTestMutexUnique") as lock:
        assert lock.already_running is False


def test_a_second_instance_is_detected() -> None:
    """Two copies would contend for the database, the port and the mic."""
    name = "FridayTestMutexContended"
    with SingleInstance(name) as first:
        assert first.already_running is False
        second = SingleInstance(name)
        try:
            assert second.acquire() is False
            assert second.already_running is True
        finally:
            second.release()


def test_the_lock_is_reusable_once_released() -> None:
    name = "FridayTestMutexReleased"
    with SingleInstance(name):
        pass
    with SingleInstance(name) as again:
        assert again.already_running is False


def test_release_is_safe_when_never_acquired() -> None:
    SingleInstance("FridayTestMutexNeverTaken").release()  # must not raise


def test_installer_checks_the_mutex_the_app_actually_takes() -> None:
    """installer.iss refuses to install over a running copy by name - a
    rename here would silently disable that check."""
    script = (Path(__file__).resolve().parents[1] / "installer.iss").read_text(
        encoding="utf-8"
    )
    assert f"CheckForMutexes('{MUTEX_NAME}')" in script


def test_installer_version_and_appid_match_branding() -> None:
    """The installer declares these independently of core/branding.py; a
    drift would ship a setup whose version or upgrade identity is wrong."""
    script = (Path(__file__).resolve().parents[1] / "installer.iss").read_text(
        encoding="utf-8"
    )
    assert f'#define AppVersion     "{VERSION}"' in script
    # Inno escapes the leading brace, so the stored id appears with one more.
    assert f"AppId={{{APP_ID}" in script


def test_installer_sources_exist_in_the_repository() -> None:
    """Catch a renamed icon or output directory before a release build."""
    root = Path(__file__).resolve().parents[1]
    script = (root / "installer.iss").read_text(encoding="utf-8")

    assert r"SetupIconFile=assets\friday.ico" in script
    assert (root / "assets" / "friday.ico").is_file()
    # Must match what Friday.spec's COLLECT(name=...) produces.
    assert r'Source: "dist\{#AppName}\*"' in script


# ---------------------------------------------------------------------------
# The assistant thread: surviving a machine with no microphone
# ---------------------------------------------------------------------------


class _FakeAssistant:
    """Runs, or fails the way a missing capture device makes it fail."""

    def __init__(self, *, fails: bool) -> None:
        self._fails = fails
        self.ran = False
        self.closed = False

    def run_forever(self) -> None:
        self.ran = True
        if self._fails:
            raise SpeechError("No microphone available (No Default Input Device)")

    def close(self) -> None:
        self.closed = True


def _app_state():
    """An AppState with the assistant slots this test cares about."""
    from types import SimpleNamespace

    return SimpleNamespace(assistant=None, assistant_running=False)


def test_no_microphone_falls_back_to_text_only_instead_of_going_offline() -> None:
    """The whole point: a mic failure used to kill the assistant thread and
    leave the dashboard reporting "offline" with no way in. Now it retries
    without audio and stays reachable for typed commands."""
    built: list[bool] = []
    assistants = {False: _FakeAssistant(fails=True), True: _FakeAssistant(fails=False)}

    def build(text_only: bool):
        built.append(text_only)
        return assistants[text_only]

    state = _app_state()
    _run_assistant(state, build)  # type: ignore[arg-type]

    assert built == [False, True], "voice is tried first, text-only only as fallback"
    assert assistants[True].ran, "the text-only assistant actually ran"


def test_a_working_microphone_is_never_restarted_in_text_only_mode() -> None:
    built: list[bool] = []

    def build(text_only: bool):
        built.append(text_only)
        return _FakeAssistant(fails=False)

    _run_assistant(_app_state(), build)  # type: ignore[arg-type]

    assert built == [False], "a clean exit is the user leaving, not a failure"


def test_the_assistant_slot_is_cleared_when_the_loop_ends() -> None:
    """`/api/home` reads `state.assistant`; a stale handle would report a
    live assistant that is not there."""
    state = _app_state()

    _run_assistant(state, lambda text_only: _FakeAssistant(fails=False))  # type: ignore[arg-type]

    assert state.assistant is None
    assert state.assistant_running is False


def test_a_build_that_explodes_is_logged_not_raised() -> None:
    """A broken build must never take down the tray with it."""

    def build(text_only: bool):
        raise RuntimeError("catastrophic wiring failure")

    state = _app_state()
    _run_assistant(state, build)  # type: ignore[arg-type]

    assert state.assistant is None
