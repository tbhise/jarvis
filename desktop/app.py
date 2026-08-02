"""Desktop composition root: ``Friday.exe``'s entry point.

Builds the same :class:`~core.config_service.ConfigService` and
:class:`~core.assistant.Assistant` the CLI does (via ``main.build_assistant``),
adds the local API server, the tray icon and the dashboard window around them.
Nothing in ``core``/``actions``/``speech`` changes for any of this - the
pipeline is untouched; this module only wires more consumers onto it.

Shutdown is ordered deliberately (see :func:`_shutdown`): stop accepting work,
then stop the assistant, then release the database - so nothing is mid-write
when the connection closes.
"""

from __future__ import annotations

import logging
import os
import threading
import time
import webbrowser
from datetime import UTC, datetime
from typing import Any

import uvicorn

from api.app import create_app
from api.state import AppState
from core.branding import PRODUCT_NAME, VERSION
from core.config_service import ConfigService
from core.history import SqliteCommandHistory
from core.logger import configure_logging, get_logger
from core.memory import MemoryService
from core.reminders import SqliteReminderStore
from desktop.console import hide_console
from desktop.tray import TrayApp, TrayCallbacks
from desktop.window import WindowGeometry, create_overlay_window, parse_geometry
from speech.sounds import create_sound_player

__all__ = ["DEFAULT_PORT", "run_desktop"]

_LOGGER = get_logger(__name__)

DEFAULT_PORT = 8756

#: ``preferences`` key holding the remembered window size.  The table exists
#: from Phase 5 precisely for this kind of UI state - no schema change.
GEOMETRY_KEY = "desktop.window.geometry"

#: How often the tray glyph is refreshed, and how long a just-failed
#: command's red badge lingers on it afterwards.
_TRAY_POLL_SECONDS = 0.25
_TRAY_ERROR_BADGE_SECONDS = 4.0

#: How long the overlay stays up after the last active state, so the
#: success tick or the failure reason is readable before it disappears.
_OVERLAY_LINGER_SECONDS = 3.0

#: Grace period after a tray Exit before the process is ended the hard way.
#: Long enough for an orderly window-loop teardown, short enough that a
#: user watching Task Manager never sees a leftover process.
_FORCE_EXIT_SECONDS = 3.0


def _start_api_server(state: AppState, *, port: int) -> uvicorn.Server:
    app = create_app(state)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True, name="api-server")
    thread.start()
    return server


def _start_assistant(state: AppState) -> None:
    """Run the voice loop on a daemon thread.  A missing microphone must
    never take down the tray or the dashboard, so failures are logged only."""
    from main import build_assistant

    def _loop() -> None:
        assistant = None
        config = state.config_service.config
        try:
            assistant = build_assistant(
                config,
                # NOT quiet: `quiet=True` swaps the real TTS engine for
                # ConsoleSpeaker, which writes to a stdout a windowed exe does
                # not have - the packaged app would run mute. The console is
                # hidden separately (desktop.console.hide_console).
                quiet=False,
                history=state.history,
                reminders=state.reminders,
                memory=state.memory,
                config_service=state.config_service,
                # Audio cues are the only feedback a tray-only app can give
                # before you open the dashboard; the CLI wires these too.
                sounds=create_sound_player(config.sounds),
            )
            state.assistant = assistant
            state.assistant_running = True
            assistant.run_forever()
        except Exception:
            _LOGGER.exception("Assistant loop stopped")
        finally:
            state.assistant_running = False
            state.assistant = None
            # run_forever() shuts itself down on the way out; this only
            # matters when build_assistant() itself raised partway through.
            if assistant is not None:
                try:
                    assistant.close()
                except Exception:
                    _LOGGER.debug("Assistant cleanup failed", exc_info=True)

    threading.Thread(target=_loop, daemon=True, name="assistant").start()


def _start_state_sync(state: AppState, tray: TrayApp, overlay: Any = None) -> None:
    """Keep the tray glyph - and the floating overlay's visibility - in step
    with the assistant's live state.

    In-process rather than polling the HTTP API the dashboard uses: the
    assistant, the tray and this loop already share the same ``AppState``,
    so a direct attribute read is all a tick needs.

    The overlay is shown and hidden as a real OS window here rather than
    left up and faded in CSS: WebView2 does not reliably honour a
    transparent window, so an "invisible" page still paints a rectangle
    over the desktop (see ``create_overlay_window``).
    """
    from core.models import AssistantState

    #: States worth surfacing the overlay for. `listening` alone is not one:
    #: it also covers passively waiting for the wake word, which would leave
    #: the overlay up permanently.
    active_states = {
        AssistantState.THINKING.value,
        AssistantState.EXECUTING.value,
        AssistantState.SPEAKING.value,
    }

    def _loop() -> None:
        frame = 0
        overlay_shown = False
        # Keeps the overlay up briefly after a turn ends, so the result
        # (checkmark or failure reason) is readable before it disappears.
        linger_until = 0.0
        while True:
            try:
                assistant = state.assistant
                current = assistant.state.value if assistant else AssistantState.OFFLINE.value

                error = False
                recent = state.history.recent(1)
                if recent and not recent[0].success:
                    try:
                        age = (
                            datetime.now(UTC) - datetime.fromisoformat(recent[0].time)
                        ).total_seconds()
                        error = age < _TRAY_ERROR_BADGE_SECONDS
                    except ValueError:
                        pass

                tray.set_state(current, frame=frame, error=error)
                frame += 1

                if overlay is not None:
                    now = time.monotonic()
                    if current in active_states:
                        linger_until = now + _OVERLAY_LINGER_SECONDS
                    # The dashboard already shows this same state on its Home
                    # page; two copies of it on screen is just noise.
                    want = now < linger_until and not state.dashboard_visible
                    if want != overlay_shown:
                        (overlay.show if want else overlay.hide)()
                        overlay_shown = want
            except Exception:
                _LOGGER.debug("State sync tick failed", exc_info=True)
            time.sleep(_TRAY_POLL_SECONDS)

    threading.Thread(target=_loop, daemon=True, name="state-sync").start()


def run_desktop(*, debug: bool = False, port: int = DEFAULT_PORT) -> None:
    """Start the tray, the API and the dashboard window.  Blocks forever."""
    service = ConfigService()
    configure_logging(service.config.logging)
    _LOGGER.info("%s %s starting", PRODUCT_NAME, VERSION)

    memory = MemoryService(service.connection)
    state = AppState(
        config_service=service,
        history=SqliteCommandHistory(service.connection),
        reminders=SqliteReminderStore(service.connection),
        memory=memory,
    )

    server = _start_api_server(state, port=port)
    _start_assistant(state)

    if not debug:
        hide_console()

    dashboard_url = f"http://127.0.0.1:{port}/"
    _run_window_or_tray(state, dashboard_url, server=server, debug=debug)


def _shutdown(state: AppState, server: uvicorn.Server, tray: TrayApp) -> None:
    """Release everything, in dependency order, never raising.

    Order matters: the API stops accepting requests first, then the assistant
    stops (releasing the microphone and any child processes it started), and
    only then is the database connection closed - so no thread is mid-write
    when it goes away.
    """
    _LOGGER.info("Shutting down")

    server.should_exit = True

    assistant = state.assistant
    if assistant is not None:
        try:
            assistant.shutdown()
        except Exception:
            _LOGGER.debug("Assistant shutdown failed", exc_info=True)

    try:
        tray.stop()
    except Exception:
        _LOGGER.debug("Tray shutdown failed", exc_info=True)

    try:
        state.config_service.close()
    except Exception:
        _LOGGER.debug("Database close failed", exc_info=True)

    _LOGGER.info("Shutdown complete")


def _force_exit_watchdog(delay: float = _FORCE_EXIT_SECONDS) -> None:
    """Guarantee the process actually ends after a tray Exit.

    Everything owned by the app is already released by :func:`_shutdown`
    before this is armed; what remains is the GUI message loop, which can
    outlive us for reasons outside our control - a window that was created
    but never shown, so there is nothing to close and ``Application.Run``
    keeps pumping. A tray app that stays in Task Manager after "Exit" is
    worse than a blunt exit, so this is the backstop.

    Harmless in the normal case: the daemon thread dies with the process
    the moment the window loop returns on its own.
    """

    def _kill() -> None:
        time.sleep(delay)
        _LOGGER.warning("Window loop did not exit in %.0fs; forcing exit", delay)
        logging.shutdown()
        os._exit(0)

    threading.Thread(target=_kill, daemon=True, name="force-exit").start()


def _run_window_or_tray(
    state: AppState, dashboard_url: str, *, server: uvicorn.Server, debug: bool
) -> None:
    try:
        import webview

        from desktop.window import create_dashboard_window, show_about
    except ImportError:  # pragma: no cover - pywebview always installed here
        webview = None  # type: ignore[assignment]

    memory = state.memory
    name = state.config_service.config.assistant.display_name
    #: Flips the dashboard window's close handler from "hide" to "really
    #: close" - see `create_dashboard_window(hide_on_close=...)`.
    shutting_down = threading.Event()

    def reload_config() -> None:
        state.config_service.reload()
        _LOGGER.info("Configuration reloaded")
        tray.notify(PRODUCT_NAME, "Configuration reloaded.")

    def remember_geometry(geometry: WindowGeometry) -> None:
        if memory is not None:
            memory.set_preference(GEOMETRY_KEY, geometry.to_json())

    def exit_app() -> None:
        # Before any destroy: the dashboard's close handler cancels closes so
        # that clicking [x] only hides the window, and pywebview implements
        # destroy() as a close - so without this the destroy below is
        # cancelled too and the process lives on invisibly.
        shutting_down.set()
        _shutdown(state, server, tray)
        if webview is None:
            return
        for window in list(webview.windows):
            try:
                # destroy() waits up to 20s for the window to have been
                # shown and then raises; a window that was never shown (the
                # idle overlay, or a dashboard never opened from the tray)
                # would otherwise hang shutdown and abort the whole loop,
                # leaving the remaining windows alive.
                if not window.events.shown.is_set():
                    continue
                window.destroy()
            except Exception:
                _LOGGER.debug("Could not destroy window", exc_info=True)
        _force_exit_watchdog()

    def open_dashboard(window: Any) -> None:
        """Bring the dashboard up, and record that it is up.

        The flag is set here rather than left to the window's ``shown``
        event: pywebview fires that once, when the window is first
        displayed, not on every ``show()`` - so a window re-opened from the
        tray would otherwise still look hidden, and the overlay would keep
        duplicating what the dashboard is already showing.
        """
        _restore(window)
        state.dashboard_visible = True

    if webview is not None:
        geometry = parse_geometry(
            memory.get_preference(GEOMETRY_KEY) if memory is not None else None
        )
        window = create_dashboard_window(
            dashboard_url,
            title=PRODUCT_NAME,
            start_hidden=not debug,
            geometry=geometry,
            on_geometry_change=remember_geometry,
            on_visibility_change=lambda visible: setattr(state, "dashboard_visible", visible),
            hide_on_close=lambda: not shutting_down.is_set(),
        )
        # Independent of the dashboard window - floats above other apps
        # whether or not the dashboard itself is open. Starts hidden and is
        # shown/hidden as a real window by _start_state_sync.
        overlay = create_overlay_window(f"{dashboard_url}#/overlay")
        callbacks = TrayCallbacks(
            on_open_dashboard=lambda: open_dashboard(window),
            on_reload=reload_config,
            on_exit=exit_app,
            on_about=lambda: show_about(window, name),
        )
        tray = TrayApp(title=PRODUCT_NAME, callbacks=callbacks)
        tray.run_in_background()
        _start_state_sync(state, tray, overlay)
        # private_mode=False: pywebview defaults to an ephemeral WebView2
        # profile, so granted permissions (microphone, for the Home page's
        # level meter) and site data never survive a restart otherwise.
        webview.start(debug=debug, private_mode=False)
        # webview.start() returns once the last window is destroyed - which
        # also covers the window being closed by the OS rather than by us.
        _shutdown(state, server, tray)
        return

    # No pywebview backend available: fall back to the system browser and let
    # the tray own the main thread instead.
    callbacks = TrayCallbacks(
        on_open_dashboard=lambda: webbrowser.open(dashboard_url),
        on_reload=reload_config,
        on_exit=exit_app,
    )
    tray = TrayApp(title=PRODUCT_NAME, callbacks=callbacks)
    _start_state_sync(state, tray)
    tray.run()
    _shutdown(state, server, tray)


def _restore(window: Any) -> None:
    """Bring the dashboard back from the tray.

    ``show()`` alone leaves a minimised window minimised, so restore first;
    both calls are best effort because either can race a window being torn
    down on another thread.
    """
    for step in (window.restore, window.show):
        try:
            step()
        except Exception:  # pragma: no cover - platform dependent
            _LOGGER.debug("Could not restore the dashboard window", exc_info=True)
