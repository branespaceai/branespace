from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from threading import get_ident

from branespace.data_layer.sqlite.transactions.write_queue import (
    _WriterAdmission,
    queued_writer,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScope,
    TransactionScopeError,
)


class _SQLiteTransactionScope(TransactionScope):
    __slots__ = ("_active", "_connection", "_manager", "_outcome", "_thread_id")

    def __init__(
        self,
        *,
        manager: SQLiteUnitOfWork,
        connection: sqlite3.Connection,
    ) -> None:
        self._manager = manager
        self._connection = connection
        self._thread_id = get_ident()
        self._active = True
        self._outcome = "active"

    def _finish(self, outcome: str) -> None:
        self._active = False
        self._outcome = outcome


class SQLiteUnitOfWork:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    @contextmanager
    def transaction(self) -> Iterator[TransactionScope]:
        if self._connection.in_transaction:
            raise TransactionError("Cannot start a nested SQLite transaction.")

        with queued_writer(self._connection) as admission:
            try:
                yield from self._transaction(admission)
            except BaseException as primary_error:
                if admission is not None:
                    try:
                        admission.restore_timeout()
                    except BaseException:
                        # Timeout cleanup cannot replace a BEGIN failure or a
                        # more important unknown commit/rollback outcome.
                        primary_error.add_note(
                            "SQLite busy timeout could not be restored; discard this connection."
                        )
                raise

    def _transaction(self, admission: _WriterAdmission | None) -> Iterator[TransactionScope]:
        if admission is not None:
            admission.begin_timeout()
        self._connection.execute("BEGIN IMMEDIATE")
        scope = _SQLiteTransactionScope(manager=self, connection=self._connection)
        try:
            if admission is not None:
                # A failure here is a body failure: BEGIN already succeeded,
                # so the existing rollback/outcome machinery must handle it.
                admission.restore_timeout()
            yield scope
        except BaseException as body_exc:
            if not self._connection.in_transaction:
                scope._finish("unknown")
                raise TransactionRollbackOutcomeUnknownError(
                    "SQLite transaction ended before rollback could be dispatched."
                ) from body_exc
            try:
                rollback_active_transaction(self._connection)
            except BaseException as exc:
                scope._finish("unknown")
                raise TransactionRollbackOutcomeUnknownError(
                    "SQLite transaction rollback could not be confirmed after a body failure."
                ) from exc
            scope._finish("rolled_back")
            raise
        else:
            scope._finish("commit_pending")
            try:
                self._connection.execute("COMMIT")
            except BaseException as exc:
                if self._connection.in_transaction:
                    try:
                        rollback_active_transaction(self._connection)
                    except BaseException as rollback_exc:
                        scope._finish("unknown")
                        raise TransactionCommitOutcomeUnknownError(
                            "SQLite COMMIT failed and rollback could not be confirmed."
                        ) from rollback_exc
                    scope._finish("rolled_back")
                    raise
                scope._finish("unknown")
                raise TransactionCommitOutcomeUnknownError(
                    "SQLite COMMIT was dispatched but its outcome could not be confirmed."
                ) from exc
            if self._connection.in_transaction:
                scope._finish("unknown")
                raise TransactionCommitOutcomeUnknownError(
                    "SQLite COMMIT returned without ending the active transaction."
                )
            scope._finish("committed")

    def require_active(self, scope: TransactionScope | None) -> None:
        if scope is None:
            raise TransactionScopeError("An active transaction scope is required.")
        if not isinstance(scope, _SQLiteTransactionScope):
            raise TransactionScopeError("Transaction scope is foreign to SQLite.")
        if scope._manager is not self or scope._connection is not self._connection:
            raise TransactionScopeError(
                "Transaction scope does not belong to this SQLite transaction manager."
            )
        if not scope._active:
            raise TransactionScopeError("Transaction scope is no longer active.")
        if scope._thread_id != get_ident():
            raise TransactionScopeError("Transaction scope cannot be used from another thread.")
        if not self._connection.in_transaction:
            raise TransactionScopeError("Transaction scope has no active SQLite transaction.")

    def require_active_for_connection(
        self,
        scope: TransactionScope | None,
        *,
        connection: sqlite3.Connection,
    ) -> None:
        """Prove that one active scope protects the exact SQLite participant."""

        self.require_active(scope)
        if connection is not self._connection:
            raise TransactionScopeError(
                "Transaction scope does not protect this SQLite connection."
            )

    def require_rolled_back(self, scope: TransactionScope | None) -> None:
        if scope is None:
            raise TransactionScopeError("A rolled-back transaction scope is required.")
        if not isinstance(scope, _SQLiteTransactionScope):
            raise TransactionScopeError("Transaction scope is foreign to SQLite.")
        if scope._manager is not self or scope._connection is not self._connection:
            raise TransactionScopeError(
                "Transaction scope does not belong to this SQLite transaction manager."
            )
        if scope._thread_id != get_ident():
            raise TransactionScopeError("Transaction scope cannot be used from another thread.")
        if scope._outcome != "rolled_back":
            raise TransactionScopeError("Transaction scope has no confirmed rollback.")


def rollback_active_transaction(connection: sqlite3.Connection) -> None:
    if not connection.in_transaction:
        return
    connection.execute("ROLLBACK")
    if connection.in_transaction:
        raise TransactionError("SQLite ROLLBACK did not end the active transaction.")
