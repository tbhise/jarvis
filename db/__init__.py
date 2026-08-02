"""SQLite persistence layer: schema, connection management, repositories.

Nothing outside this package writes SQL.  :mod:`core.config_service` is the
only caller, and everything above that keeps talking to the same
:class:`~utils.config.AppConfig` it always has.
"""
