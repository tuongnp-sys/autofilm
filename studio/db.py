"""Postgres connection that also works where Windows blocks psycopg's unsigned DLLs."""

from __future__ import annotations

import ssl
from typing import Any
from urllib.parse import unquote, urlsplit

MISSING_SCHEMA = {"42P01", "42703"}


class _PurePython:
    """Gives pg8000 the small part of psycopg's connection interface used here."""

    def __init__(self, url: str, timeout: int) -> None:
        import pg8000.dbapi

        parts = urlsplit(url)
        self._conn = pg8000.dbapi.connect(
            user=unquote(parts.username or ""),
            password=unquote(parts.password or ""),
            host=parts.hostname or "localhost",
            port=parts.port or 5432,
            database=unquote(parts.path.lstrip("/")),
            timeout=timeout,
            ssl_context=ssl.create_default_context(),
        )
        # The timeout is meant for connecting; uploads may take longer.
        self._conn._usock.settimeout(120)

    def execute(self, sql: str, params: tuple = ()) -> Any:
        cursor = self._conn.cursor()
        cursor.execute(sql, params)
        return cursor

    def __enter__(self) -> _PurePython:
        return self

    def __exit__(self, kind, exc, trace) -> None:
        try:
            if kind is None:
                self._conn.commit()
            else:
                self._conn.rollback()
        finally:
            self._conn.close()


def connect(url: str, timeout: int = 8) -> Any:
    try:
        import psycopg
    except ImportError:
        return _PurePython(url, timeout)
    return psycopg.connect(url, connect_timeout=timeout)


def is_missing_schema(exc: Exception) -> bool:
    code = getattr(exc, "sqlstate", None)
    if code is None and exc.args and isinstance(exc.args[0], dict):
        code = exc.args[0].get("C")
    return code in MISSING_SCHEMA


def is_offline(exc: Exception) -> bool:
    return isinstance(exc, OSError) or type(exc).__name__ in {"OperationalError", "InterfaceError"}
