from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager


class TransactionError(RuntimeError):
    """Raised when a data-layer transaction cannot be started safely."""


class SQLiteUnitOfWork:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    @contextmanager
    def transaction(self) -> Iterator[None]:
        if self._connection.in_transaction:
            raise TransactionError("Cannot start a nested SQLite transaction.")

        self._connection.execute("BEGIN IMMEDIATE")
        try:
            yield
        except Exception:
            rollback_active_transaction(self._connection)
            raise
        else:
            try:
                self._connection.execute("COMMIT")
            except Exception:
                rollback_active_transaction(self._connection)
                raise


def rollback_active_transaction(connection: sqlite3.Connection) -> None:
    if connection.in_transaction:
        connection.execute("ROLLBACK")
