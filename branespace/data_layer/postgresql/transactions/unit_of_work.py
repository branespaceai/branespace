"""Bounded serialized PostgreSQL writes, exact participants and honest outcomes."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from threading import get_ident

from psycopg import Connection
from psycopg.errors import LockNotAvailable
from psycopg.pq import TransactionStatus

from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommitOutcomeUnknownError,
    TransactionError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScope,
    TransactionScopeError,
)


class _PostgreSQLTransactionScope(TransactionScope):
    def __init__(self, manager: PostgreSQLUnitOfWork) -> None:
        self.manager = manager
        self.connection = manager._connection
        self.thread_id = get_ident()
        self.outcome = "active"


class PostgreSQLUnitOfWork:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection
        self._scope: _PostgreSQLTransactionScope | None = None

    @contextmanager
    def transaction(self, *, defer_unstarted: bool = False) -> Iterator[TransactionScope]:
        if self._connection.info.transaction_status != TransactionStatus.IDLE:
            raise TransactionError("Cannot start a nested PostgreSQL transaction.")
        self._connection.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
        scope = _PostgreSQLTransactionScope(self)
        self._scope = scope
        body_started = False
        try:
            # A session-level exclusive owner retains this gate across native
            # table replacement. The ordinary writer row cannot survive DROP.
            # Transaction ownership releases this shared lock on every outcome.
            admitted = self._connection.execute(
                "SELECT pg_try_advisory_xact_lock_shared(hashtextextended("
                "'branespace.core-initialization:' || current_schema(), 0)) AS admitted"
            ).fetchone()
            if admitted is None or not admitted["admitted"]:
                error = TransactionAdmissionBusy if defer_unstarted else TransactionError
                raise error("Core schema maintenance excludes writes.")
            # Acquired before any authoritative application read. Unlike a
            # process mutex, this serializes independent server connections.
            row = self._connection.execute(
                "SELECT singleton FROM core_write_serialization WHERE singleton = 1 FOR UPDATE"
            ).fetchone()
            if row is None:
                raise TransactionError("Core write serialization is unavailable.")
            body_started = True
            yield scope
        except BaseException as primary:
            try:
                self._rollback()
            except BaseException as exc:
                scope.outcome = "unknown"
                raise TransactionRollbackOutcomeUnknownError(
                    "PostgreSQL rollback could not be confirmed."
                ) from exc
            scope.outcome = "rolled_back"
            if defer_unstarted and not body_started and type(primary) is LockNotAvailable:
                raise TransactionAdmissionBusy("Core write admission is busy.") from primary
            if defer_unstarted and body_started and isinstance(primary, TransactionAdmissionBusy):
                raise TransactionError("Transaction body failed after admission.") from primary
            raise primary
        else:
            status = self._connection.info.transaction_status
            if status == TransactionStatus.INERROR:
                # PostgreSQL accepts COMMIT in an aborted transaction but
                # replies ROLLBACK. A swallowed statement failure is not success.
                try:
                    self._rollback()
                except BaseException as exc:
                    scope.outcome = "unknown"
                    raise TransactionRollbackOutcomeUnknownError(
                        "PostgreSQL aborted transaction rollback could not be confirmed."
                    ) from exc
                scope.outcome = "rolled_back"
                raise TransactionError("PostgreSQL transaction was aborted by a statement failure.")
            if status != TransactionStatus.INTRANS:
                scope.outcome = "unknown"
                raise TransactionCommitOutcomeUnknownError(
                    "PostgreSQL transaction ended before COMMIT could be dispatched."
                )
            scope.outcome = "commit_pending"
            try:
                result = self._connection.execute("COMMIT")
            except BaseException as primary:
                status = self._connection.info.transaction_status
                if status in (TransactionStatus.INTRANS, TransactionStatus.INERROR):
                    try:
                        self._rollback()
                    except BaseException as exc:
                        scope.outcome = "unknown"
                        raise TransactionCommitOutcomeUnknownError(
                            "PostgreSQL commit and rollback could not be confirmed."
                        ) from exc
                    scope.outcome = "rolled_back"
                    raise primary
                scope.outcome = "unknown"
                raise TransactionCommitOutcomeUnknownError(
                    "PostgreSQL COMMIT acknowledgement is unavailable."
                ) from primary
            if result.statusmessage == "ROLLBACK":
                scope.outcome = "rolled_back"
                raise TransactionError("PostgreSQL confirmed rollback instead of commit.")
            if (
                result.statusmessage != "COMMIT"
                or self._connection.info.transaction_status != TransactionStatus.IDLE
            ):
                scope.outcome = "unknown"
                raise TransactionCommitOutcomeUnknownError(
                    "PostgreSQL COMMIT did not confirm an ended transaction."
                )
            scope.outcome = "committed"
        finally:
            self._scope = None

    def _rollback(self) -> None:
        if self._connection.info.transaction_status not in (
            TransactionStatus.INTRANS,
            TransactionStatus.INERROR,
        ):
            raise TransactionError("PostgreSQL transaction ended before rollback.")
        self._connection.execute("ROLLBACK")
        if self._connection.info.transaction_status != TransactionStatus.IDLE:
            raise TransactionError("PostgreSQL rollback did not confirm an ended transaction.")

    def require_active(self, scope: TransactionScope | None) -> None:
        self._require_owned(scope)
        if scope.outcome != "active" or self._scope is not scope:
            raise TransactionScopeError("Transaction scope is no longer active.")
        if self._connection.info.transaction_status != TransactionStatus.INTRANS:
            raise TransactionScopeError("Transaction scope has no active PostgreSQL transaction.")

    def require_active_for_connection(
        self, scope: TransactionScope | None, *, connection: Connection
    ) -> None:
        self.require_active(scope)
        if connection is not self._connection:
            raise TransactionScopeError("Transaction scope does not protect this connection.")

    def require_writable(self, connection: Connection) -> None:
        self.require_active_for_connection(self._scope, connection=connection)

    def require_rolled_back(self, scope: TransactionScope | None) -> None:
        self._require_owned(scope)
        if scope.outcome != "rolled_back":
            raise TransactionScopeError("Transaction scope has no confirmed rollback.")

    def _require_owned(self, scope: TransactionScope | None) -> None:
        if not isinstance(scope, _PostgreSQLTransactionScope):
            raise TransactionScopeError("Transaction scope is foreign to PostgreSQL.")
        if scope.manager is not self or scope.connection is not self._connection:
            raise TransactionScopeError("Transaction scope does not belong to this manager.")
        if scope.thread_id != get_ident():
            raise TransactionScopeError("Transaction scope cannot be used from another thread.")


@contextmanager
def postgresql_read_snapshot(connection: Connection) -> Iterator[None]:
    if connection.info.transaction_status != TransactionStatus.IDLE:
        raise TransactionError("Cannot start a nested PostgreSQL read snapshot.")
    connection.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
    try:
        yield
    finally:
        try:
            PostgreSQLUnitOfWork(connection)._rollback()
        except BaseException as exc:
            raise TransactionRollbackOutcomeUnknownError(
                "PostgreSQL read snapshot rollback could not be confirmed."
            ) from exc
