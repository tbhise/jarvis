"""The desktop runtime: system tray, notifications, and the dashboard window.

``desktop/app.py`` is the composition root for ``Friday.exe`` - the GUI
counterpart to ``main.py``'s CLI.  Both build the same
:class:`~core.config_service.ConfigService` and :class:`~core.assistant.Assistant`;
this package only adds the tray icon, the local API server and the window
that hosts the dashboard.
"""
