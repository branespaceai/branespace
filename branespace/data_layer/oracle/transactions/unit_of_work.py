"""Database-serialized Oracle writes and coherent read-only snapshots."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from threading import get_ident

from oracledb import Connection, DatabaseError

from branespace.data_layer.oracle.database.locks import admit_core_write
from branespace.data_layer.oracle.database.statements import execute, row
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommitOutcomeUnknownError,
    TransactionError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScope,
    TransactionScopeError,
)


class _OracleScope(TransactionScope):
    def __init__(self, manager: OracleUnitOfWork) -> None:
        self.manager = manager
        self.connection = manager._connection
        self.thread_id = get_ident()
        self.outcome = "active"


class OracleUnitOfWork:
    def __init__(
        self, connection: Connection, *, readonly: bool = False, wait_for_locks: bool = True
    ) -> None:
        if type(readonly) is not bool or type(wait_for_locks) is not bool:
            raise ValueError("Oracle transaction policy is invalid.")
        self._connection = connection
        self._readonly, self._wait_for_locks = readonly, wait_for_locks
        self._scope: _OracleScope | None = None
        self._reading = False
        self._read_thread: int | None = None
        self._uncertain = False
        self._next_savepoint = 0
        self._write_generation = 0
        self._admission_step = None

    def _native_step(self):
        with self._connection.cursor() as cursor:
            return cursor.callfunc("SYS.DBMS_TRANSACTION.STEP_ID", int)

    def _unmodified_writer_after(self, generation):
        """Native DML evidence survives rollback to a savepoint."""
        self.require_writable(self._connection)
        return (
            self._write_generation == generation + 1
            and type(self._admission_step) is int
            and self._admission_step > 0
            and self._native_step() == self._admission_step
        )

    def _require_idle(self) -> None:
        if self._uncertain:
            raise TransactionError("Oracle connection has an unresolved transaction outcome.")
        if self._scope is not None or self._reading or self._connection.transaction_in_progress:
            raise TransactionError("Cannot start a nested Oracle transaction.")
        if self._connection.autocommit:
            raise TransactionError("Oracle transaction custody requires autocommit to be disabled.")

    @contextmanager
    def transaction(self, *, defer_unstarted: bool = False) -> Iterator[TransactionScope]:
        if self._readonly:
            raise TransactionScopeError("This Oracle session is read-only.")
        self._require_idle()
        self._next_savepoint = 0
        scope = _OracleScope(self)
        self._scope = scope
        entered = False
        try:
            execute(self._connection, "SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            # Database exclusion precedes all authoritative reads, including
            # sequence allocation. An independent process uses the same lock.
            record = row(
                self._connection,
                "SELECT singleton,SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS namespace "
                "FROM core_write_serialization WHERE singleton = 1 "
                + (
                    "FOR UPDATE NOWAIT"
                    if defer_unstarted or not self._wait_for_locks
                    else "FOR UPDATE WAIT 5"
                ),
            )
            if record is None:
                raise TransactionError("Core write serialization is unavailable.")
            admit_core_write(self._connection, record["namespace"], defer_unstarted=defer_unstarted)
            entered = True
            self._write_generation += 1
            self._admission_step = self._native_step()
            yield scope
        except BaseException as primary:
            try:
                self._rollback(require_active=entered)
            except BaseException:
                self._uncertain = True
                scope.outcome = "unknown"
                raise TransactionRollbackOutcomeUnknownError(
                    "Oracle rollback could not be confirmed."
                ) from None
            scope.outcome = "rolled_back"
            if (
                defer_unstarted
                and not entered
                and isinstance(primary, DatabaseError)
                and primary.args[0].code in (54, 30006)
            ):
                raise TransactionAdmissionBusy("Core write admission is busy.") from None
            if entered and isinstance(primary, TransactionAdmissionBusy):
                raise TransactionError("Transaction body failed after admission.") from None
            raise
        else:
            if self._uncertain or not self._connection.transaction_in_progress:
                self._uncertain = True
                scope.outcome = "unknown"
                raise TransactionCommitOutcomeUnknownError(
                    "Oracle transaction ended before COMMIT could be dispatched."
                )
            scope.outcome = "commit_pending"
            try:
                self._connection.commit()
                if self._connection.transaction_in_progress:
                    raise TransactionError("Oracle commit did not end the transaction.")
            except BaseException:
                # Cached connection state and a later successful rollback do
                # not establish whether a dispatched commit reached the server.
                self._uncertain = True
                scope.outcome = "unknown"
                raise TransactionCommitOutcomeUnknownError(
                    "Oracle COMMIT acknowledgement is unavailable."
                ) from None
            scope.outcome = "committed"
        finally:
            self._scope = None

    def _rollback(self, *, require_active: bool) -> None:
        if require_active and not self._connection.transaction_in_progress:
            raise TransactionError("Oracle transaction ended before rollback.")
        self._connection.rollback()
        if self._connection.transaction_in_progress:
            raise TransactionError("Oracle rollback did not end the transaction.")

    @contextmanager
    def savepoint(self) -> Iterator[None]:
        """Keep a multi-statement store operation atomic within the outer command."""
        self.require_writable(self._connection)
        self._next_savepoint += 1
        name = f"brane_store_{self._next_savepoint}"
        execute(self._connection, f"SAVEPOINT {name}")
        try:
            yield
        except BaseException:
            try:
                execute(self._connection, f"ROLLBACK TO SAVEPOINT {name}")
            except BaseException:
                self._uncertain = True
                raise TransactionRollbackOutcomeUnknownError(
                    "Oracle savepoint rollback could not be confirmed."
                ) from None
            raise

    @contextmanager
    def read_snapshot(self) -> Iterator[None]:
        self._require_idle()
        execute(self._connection, "SET TRANSACTION READ ONLY")
        self._reading = True
        self._read_thread = get_ident()
        try:
            yield
        finally:
            try:
                self._rollback(require_active=False)
            except BaseException:
                self._uncertain = True
                raise TransactionRollbackOutcomeUnknownError(
                    "Oracle read snapshot rollback could not be confirmed."
                ) from None
            finally:
                self._reading = False
                self._read_thread = None

    @contextmanager
    def coherent_read(self) -> Iterator[None]:
        """Join only this manager's live snapshot/writer, or open a fresh snapshot."""
        if self._scope is not None:
            self.require_active(self._scope)
            yield
        elif self._reading:
            if (
                self._uncertain
                or self._read_thread != get_ident()
                or not self._connection.transaction_in_progress
            ):
                raise TransactionScopeError("Oracle read snapshot is no longer active.")
            yield
        else:
            with self.read_snapshot():
                yield

    def require_active(self, scope: TransactionScope | None) -> None:
        self._require_owned(scope)
        if self._uncertain or scope.outcome != "active" or self._scope is not scope:
            raise TransactionScopeError("Transaction scope is no longer active.")
        if self._connection.autocommit or not self._connection.transaction_in_progress:
            raise TransactionScopeError("Transaction scope has no active Oracle transaction.")

    def require_active_for_connection(
        self, scope: TransactionScope | None, *, connection: Connection
    ) -> None:
        self.require_active(scope)
        if connection is not self._connection:
            raise TransactionScopeError("Transaction scope does not protect this connection.")

    def require_writable(self, connection: Connection) -> None:
        self.require_active_for_connection(self._scope, connection=connection)

    def require_readable(self, connection: Connection) -> None:
        """Require this connection's already-owned writer or read-only snapshot."""
        if connection is not self._connection:
            raise TransactionScopeError("Read snapshot belongs to another connection.")
        if self._scope is not None:
            self.require_active(self._scope)
        elif (
            self._uncertain
            or not self._reading
            or self._read_thread != get_ident()
            or self._connection.autocommit
            or not self._connection.transaction_in_progress
        ):
            raise TransactionScopeError("An owned Oracle snapshot is required.")

    def require_rolled_back(self, scope: TransactionScope | None) -> None:
        self._require_owned(scope)
        if scope.outcome != "rolled_back":
            raise TransactionScopeError("Transaction scope has no confirmed rollback.")

    def _require_owned(self, scope: TransactionScope | None) -> None:
        if not isinstance(scope, _OracleScope):
            raise TransactionScopeError("Transaction scope is foreign to Oracle.")
        if scope.manager is not self or scope.connection is not self._connection:
            raise TransactionScopeError("Transaction scope does not belong to this manager.")
        if scope.thread_id != get_ident():
            raise TransactionScopeError("Transaction scope cannot be used from another thread.")
