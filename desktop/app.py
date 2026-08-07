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
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import uvicorn

from api.app import create_app
from api.state import AppState
from core.assistant import Assistant
from core.branding import PRODUCT_NAME, VERSION
from core.config_service import ConfigService
from core.executor import DenyAllConfirmation
from core.history import SqliteCommandHistory
from core.logger import configure_logging, get_logger
from core.memory import MemoryService
from core.models import SpeechError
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

#: How long after the wake word the overlay stays up waiting for the command.
#: Roughly the listen timeout, so a wake word with nothing after it clears
#: the screen at about the moment Friday stops waiting for one.
_OVERLAY_WAKE_SECONDS = 8.0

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


def _build_assistant(state: AppState, *, text_only: bool) -> Assistant:
    """Compose the assistant for the tray app."""
    from main import build_assistant

    config = state.config_service.config
    return build_assistant(
        config,
        # NOT quiet: `quiet=True` swaps the real TTS engine for
        # ConsoleSpeaker, which writes to a stdout a windowed exe does
        # not have - the packaged app would run mute. The console is
        # hidden separately (desktop.console.hide_console).
        quiet=False,
        text_only=text_only,
        history=state.history,
        reminders=state.reminders,
        memory=state.memory,
        config_service=state.config_service,
        # Audio cues are the only feedback a tray-only app can give
        # before you open the dashboard; the CLI wires these too.
        sounds=create_sound_player(config.sounds),
        # Without this the tray app gets SilentStatusReporter and every
        # "heard X" / "ignored X, no wake word" is computed and thrown away -
        # the only signals that distinguish "it never heard you" from "it
        # heard you and decided you were talking to someone else".
        status=state.voice_log,
        # There is no stdin to prompt on: the default ConsoleConfirmation
        # would block the whole assistant forever on the first destructive
        # action. Refusing is the safe answer, and it is reported back
        # through the normal feedback path ("Cancelled - not confirmed")
        # rather than silently. Set `security.confirm_destructive: false`
        # to allow them outright.
        confirmations=DenyAllConfirmation(),
    )


def _run_assistant(state: AppState, build: Callable[[bool], Assistant]) -> None:
    """Run the assistant, falling back to text-only if there is no microphone.

    A machine with no capture device fails inside ``Assistant.start()``, which
    re-raises out of ``run_forever`` - and that used to be the end of the
    assistant entirely, leaving the dashboard reporting "offline" with no way
    to ask it anything. Instead the second attempt drops audio input and keeps
    the pipeline alive on typed commands (``POST /api/assistant/command``).

    Split out of the thread and given an injected *build* so the fallback can
    be tested without one.
    """
    assistant: Assistant | None = None
    try:
        for text_only in (False, True):
            try:
                assistant = build(text_only)
                state.assistant = assistant
                state.assistant_running = True
                assistant.run_forever()
            except SpeechError as exc:
                if text_only:
                    raise  # NullListener cannot fail - something else is wrong
                _LOGGER.warning("No voice input (%s) - continuing in text-only mode", exc)
                continue
            return  # stopped normally: an exit phrase, or the loop was told to
    except Exception:
        _LOGGER.exception("Assistant loop stopped")
    finally:
        state.assistant_running = False
        state.assistant = None
        # run_forever() shuts itself down on the way out; this only
        # matters when build() itself raised partway through.
        if assistant is not None:
            try:
                assistant.close()
            except Exception:
                _LOGGER.debug("Assistant cleanup failed", exc_info=True)


def _start_assistant(state: AppState) -> None:
    """Run the voice loop on a daemon thread.  A missing microphone must
    never take down the tray or the dashboard, so failures are logged only."""
    threading.Thread(
        target=lambda: _run_assistant(
            state, lambda text_only: _build_assistant(state, text_only=text_only)
        ),
        daemon=True,
        name="assistant",
    ).start()


class OverlayBridge:
    """The overlay page's ``window.pywebview.api``.

    One method, callable from the page when the user clicks it or presses
    Escape. Dismissal is scoped to the *current* wake: the overlay stays
    down for the rest of this turn, and the next wake word brings it back -
    dismissing once should not silently disable it forever.
    """

    def __init__(self) -> None:
        self._dismissed_wake: float | None = None

    def dismiss(self, wake: float | None = None) -> None:
        # Called from the webview's JS thread.
        self._dismissed_wake = wake if wake is not None else -1.0
        _LOGGER.debug("Overlay dismissed by the user")

    def reset(self) -> None:
        self._dismissed_wake = None

    def dismissed_for(self, wake: float) -> bool:
        return self._dismissed_wake is not None


def _start_state_sync(
    state: AppState,
    tray: TrayApp,
    overlay: Any = None,
    overlay_api: OverlayBridge | None = None,
) -> None:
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

    overlay_api = overlay_api or OverlayBridge()

    #: States worth keeping the overlay up for once it has been summoned.
    #: `listening` is not one: it also covers passively waiting for the wake
    #: word, which would leave the overlay up permanently. Appearing is
    #: driven by the wake word instead - see `seconds_since_addressed`.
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
        # The wake this overlay appearance belongs to, and whether that turn
        # has actually started running yet.
        wake_seen = 0.0
        turn_started = False

        while True:
            assistant = state.assistant
            current = assistant.state.value if assistant else AssistantState.OFFLINE.value

            # Deliberately three independent try blocks, not one: a failure
            # reading history or drawing the tray glyph must never skip the
            # overlay update below, or the overlay stays on screen forever.
            error = False
            try:
                recent = state.history.recent(1)
                if recent and not recent[0].success:
                    stamp = datetime.fromisoformat(recent[0].time)
                    if stamp.tzinfo is None:
                        stamp = stamp.replace(tzinfo=UTC)
                    age = (datetime.now(UTC) - stamp).total_seconds()
                    error = age < _TRAY_ERROR_BADGE_SECONDS
            except Exception:
                _LOGGER.debug("Could not read recent history", exc_info=True)

            try:
                tray.set_state(current, frame=frame, error=error)
                frame += 1
            except Exception:
                _LOGGER.debug("Tray update failed", exc_info=True)

            try:
                if overlay is not None:
                    now = time.monotonic()
                    addressed_at = assistant.addressed_at if assistant else 0.0

                    # A new wake starts a fresh appearance, clearing both the
                    # previous turn's state and any manual dismissal.
                    if addressed_at and addressed_at != wake_seen:
                        wake_seen = addressed_at
                        turn_started = False
                        overlay_api.reset()

                    waiting_for_command = (
                        assistant is not None
                        and not turn_started
                        and assistant.seconds_since_addressed < _OVERLAY_WAKE_SECONDS
                    )
                    if current in active_states:
                        # Once the turn is running, only the turn holds the
                        # overlay open - otherwise the wake window would keep
                        # pushing the linger back and a 2s command would stay
                        # up for the full wake window plus the linger.
                        turn_started = True

                    if waiting_for_command or current in active_states:
                        linger_until = now + _OVERLAY_LINGER_SECONDS

                    want = (
                        now < linger_until
                        # The dashboard already shows this same state on its
                        # Home page; two copies of it is just noise.
                        and not state.dashboard_visible
                        and not overlay_api.dismissed_for(wake_seen)
                    )
                    if want != overlay_shown:
                        (overlay.show if want else overlay.hide)()
                        overlay_shown = want
            except Exception:
                _LOGGER.debug("Overlay update failed", exc_info=True)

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
            on_visibility_change=lambda visible: setattr(
                state, "dashboard_visible", visible
            ),
            hide_on_close=lambda: not shutting_down.is_set(),
        )
        # Independent of the dashboard window - floats above other apps
        # whether or not the dashboard itself is open. Starts hidden and is
        # shown/hidden as a real window by _start_state_sync.
        overlay_api = OverlayBridge()
        overlay = create_overlay_window(
            f"{dashboard_url}#/overlay",
            hide_on_close=lambda: not shutting_down.is_set(),
            js_api=overlay_api,
        )
        callbacks = TrayCallbacks(
            on_open_dashboard=lambda: open_dashboard(window),
            on_reload=reload_config,
            on_exit=exit_app,
            on_about=lambda: show_about(window, name),
        )
        tray = TrayApp(title=PRODUCT_NAME, callbacks=callbacks)
        tray.run_in_background()
        _start_state_sync(state, tray, overlay, overlay_api)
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
