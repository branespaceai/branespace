"""Narrow SQLite snapshot and authoritative transaction-clock routines."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionRollbackOutcomeUnknownError,
)

from .unit_of_work import rollback_active_transaction


@contextmanager
def sqlite_read_snapshot(connection: sqlite3.Connection) -> Iterator[None]:
    """Hold one coherent read snapshot and confirm its final rollback."""

    begin_sqlite_read_snapshot(connection)
    try:
        yield
    except BaseException:
        try:
            rollback_sqlite_read_snapshot(connection)
        except BaseException as rollback_error:
            raise TransactionRollbackOutcomeUnknownError(
                "SQLite read snapshot rollback could not be confirmed."
            ) from rollback_error
        raise
    else:
        rollback_sqlite_read_snapshot(connection)


def begin_sqlite_read_snapshot(connection: sqlite3.Connection) -> None:
    """Begin one explicit deferred read transaction."""

    if connection.in_transaction:
        raise TransactionError("Cannot start a nested SQLite read snapshot.")
    connection.execute("BEGIN")


def rollback_sqlite_read_snapshot(connection: sqlite3.Connection) -> None:
    """End one explicit read snapshot with a confirmed rollback."""

    rollback_active_transaction(connection)


def sqlite_transaction_utc_timestamp(connection: sqlite3.Connection) -> str:
    """Read SQLite UTC only while the caller's transaction remains active."""

    if not connection.in_transaction:
        raise TransactionError("SQLite transaction clock requires an active transaction.")
    row = connection.execute(
        "SELECT strftime('%Y-%m-%dT%H:%M:%SZ', 'now') AS transaction_now"
    ).fetchone()
    value = None if row is None else row["transaction_now"]
    if type(value) is not str:
        raise TransactionError("SQLite transaction clock is unavailable.")
    return value


__all__: tuple[str, ...] = ()
