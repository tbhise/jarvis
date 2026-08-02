"""Desktop entry point - what ``Friday.exe`` actually runs.

``main.py`` stays the CLI (voice/console/one-shot commands, ``--check``, ...);
this is the tray + dashboard counterpart, built by ``pyinstaller Friday.spec``.
Run it directly with plain ``python`` (not ``pythonw``) to keep the console
window and see log output while developing::

    python friday_app.py --debug
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from core.branding import PRODUCT_NAME  # noqa: E402
from core.config_service import ConfigService  # noqa: E402
from desktop.app import DEFAULT_PORT, run_desktop  # noqa: E402
from desktop.single_instance import SingleInstance  # noqa: E402
from utils.startup import StartupError, StartupIntegration, startup_folder  # noqa: E402


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Friday desktop tray application.")
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Keep the console visible and show the dashboard window on start.",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Local API port.")
    startup = parser.add_mutually_exclusive_group()
    startup.add_argument(
        "--install-startup", dest="startup", action="store_const", const=True, default=None
    )
    startup.add_argument(
        "--uninstall-startup", dest="startup", action="store_const", const=False
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)

    if args.startup is not None:
        service = ConfigService()
        try:
            integration = StartupIntegration(
                project_root=_PROJECT_ROOT,
                folder=startup_folder(),
                minimized=not args.debug,
                name=service.config.assistant.display_name,
                entry_point=Path(__file__).resolve(),
            )
            result = integration.enable() if args.startup else integration.disable()
        except StartupError as exc:
            print(f"Could not update the Startup folder: {exc}", file=sys.stderr)
            return 1
        print(result.message)
        return 0

    # One instance only: the app is reachable from the Start Menu, a desktop
    # shortcut and the Startup folder at once, and two copies would contend
    # for the database, the API port and the microphone.
    with SingleInstance() as lock:
        if lock.already_running:
            print(f"{PRODUCT_NAME} is already running - check the system tray.")
            return 0
        run_desktop(debug=args.debug, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
