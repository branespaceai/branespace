"""Database-serialized SQLServer writes and coherent read-only snapshots."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from threading import get_ident

from pyodbc import Connection, DatabaseError

from branespace.data_layer.sqlserver.database.locks import admit_core_write
from branespace.data_layer.sqlserver.database.statements import execute, native_error_number, row
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommitOutcomeUnknownError,
    TransactionError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScope,
    TransactionScopeError,
)


class _SQLServerScope(TransactionScope):
    def __init__(self, manager: SQLServerUnitOfWork) -> None:
        self.manager = manager
        self.connection = manager._connection
        self.thread_id = get_ident()
        self.outcome = "active"


class SQLServerUnitOfWork:
    def __init__(
        self, connection: Connection, *, readonly: bool = False, wait_for_locks: bool = True
    ) -> None:
        if type(readonly) is not bool or type(wait_for_locks) is not bool:
            raise ValueError("SQLServer transaction policy is invalid.")
        self._connection = connection
        self._readonly, self._wait_for_locks = readonly, wait_for_locks
        self._scope: _SQLServerScope | None = None
        self._reading = False
        self._read_thread: int | None = None
        self._uncertain = False
        self._next_savepoint = 0
        self._write_generation = 0
        self._admission_step = None

    def _native_step(self):
        # CONTEXT_INFO returns 128 right-padded bytes; our counter occupies the
        # first eight. Converting the entire value would discard the counter.
        return row(
            self._connection, "SELECT CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8)) AS value"
        )["value"]

    def _unmodified_writer_after(self, generation):
        self.require_writable(self._connection)
        return (
            self._write_generation == generation + 1
            and type(self._admission_step) is int
            and self._admission_step >= 0
            and self._native_step() == self._admission_step
        )

    def _require_idle(self) -> None:
        if self._uncertain:
            raise TransactionError("SQLServer connection has an unresolved transaction outcome.")
        if self._scope is not None or self._reading or in_transaction(self._connection):
            raise TransactionError("Cannot start a nested SQLServer transaction.")
        if not self._connection.autocommit:
            raise TransactionError(
                "SQLServer transaction custody requires explicit transactions on an autocommit session."
            )

    @contextmanager
    def transaction(self, *, defer_unstarted: bool = False) -> Iterator[TransactionScope]:
        if self._readonly:
            raise TransactionScopeError("This SQLServer session is read-only.")
        self._require_idle()
        self._next_savepoint = 0
        scope = _SQLServerScope(self)
        self._scope = scope
        entered = False
        try:
            execute(self._connection, "SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            execute(self._connection, "BEGIN TRANSACTION")
            # Database exclusion precedes all authoritative reads, including
            # sequence allocation. An independent process uses the same lock.
            record = self._acquire_writer_gate(
                nonblocking=defer_unstarted or not self._wait_for_locks
            )
            if record is None:
                raise TransactionError("Core write serialization is unavailable.")
            admit_core_write(self._connection, record["namespace"], defer_unstarted=defer_unstarted)
            entered = True
            self._write_generation += 1
            self._admission_step = self._native_step()
            yield scope
            self._validate_deferred_references()
        except BaseException as primary:
            try:
                self._rollback(require_active=entered)
            except BaseException:
                self._uncertain = True
                scope.outcome = "unknown"
                raise TransactionRollbackOutcomeUnknownError(
                    "SQLServer rollback could not be confirmed."
                ) from None
            scope.outcome = "rolled_back"
            if (
                defer_unstarted
                and not entered
                and isinstance(primary, DatabaseError)
                and native_error_number(primary) in (1205, 1222)
            ):
                raise TransactionAdmissionBusy("Core write admission is busy.") from None
            if entered and isinstance(primary, TransactionAdmissionBusy):
                raise TransactionError("Transaction body failed after admission.") from None
            raise
        else:
            if self._uncertain or not in_transaction(self._connection):
                self._uncertain = True
                scope.outcome = "unknown"
                raise TransactionCommitOutcomeUnknownError(
                    "SQLServer transaction ended before COMMIT could be dispatched."
                )
            scope.outcome = "commit_pending"
            try:
                execute(self._connection, "COMMIT TRANSACTION")
                if in_transaction(self._connection):
                    raise TransactionError("SQLServer commit did not end the transaction.")
            except BaseException:
                # Cached connection state and a later successful rollback do
                # not establish whether a dispatched commit reached the server.
                self._uncertain = True
                scope.outcome = "unknown"
                raise TransactionCommitOutcomeUnknownError(
                    "SQLServer COMMIT acknowledgement is unavailable."
                ) from None
            scope.outcome = "committed"
        finally:
            self._scope = None

    def _acquire_writer_gate(self, *, nonblocking: bool):
        previous_timeout = None
        try:
            if nonblocking:
                previous_timeout = row(self._connection, "SELECT @@LOCK_TIMEOUT AS value")["value"]
                if type(previous_timeout) is not int or previous_timeout < -1:
                    raise TransactionError("SQLServer lock timeout is unavailable.")
                # NOWAIT does not make a table lock nonblocking. Limit only
                # admission, then restore the caller's session policy.
                execute(self._connection, "SET LOCK_TIMEOUT 0")
            # The singleton is a heap with a nonclustered key. Lock the whole
            # one-row table so allocation cannot need an X conversion behind
            # another waiter's intent lock.
            return row(
                self._connection,
                "SELECT singleton,SCHEMA_NAME() AS namespace FROM core_write_serialization "
                "WITH (TABLOCKX,HOLDLOCK) WHERE singleton=1",
            )
        finally:
            if type(previous_timeout) is int and previous_timeout >= -1:
                try:
                    execute(self._connection, f"SET LOCK_TIMEOUT {previous_timeout}")
                except BaseException:
                    self._uncertain = True
                    raise TransactionError(
                        "SQLServer lock timeout could not be restored."
                    ) from None

    def _validate_deferred_references(self):
        # SQLServer has no deferred foreign keys. These four participating edges
        # close late in existing commands; validate them under the same writer
        # before COMMIT. Failed validation rolls back all participating facts.
        missing = []
        for table, column, parent, parent_column in (
            ("agent_run_sequential_supervised_challenges", "job_id", "jobs", "id"),
            ("agent_run_sequential_supervised_challenges", "run_id", "runs", "id"),
            (
                "agent_run_sequential_supervised_challenges",
                "delegation_id",
                "agent_run_sequential_delegations",
                "delegation_id",
            ),
            ("relevance_query_operations", "operation_id", "branes", "id"),
        ):
            missing.append(
                f"EXISTS (SELECT 1 FROM {table} child WHERE child.{column} IS NOT NULL "
                f"AND NOT EXISTS (SELECT 1 FROM {parent} parent WHERE parent.{parent_column}=child.{column}))"
            )
        if row(self._connection, "SELECT 1 AS missing WHERE " + " OR ".join(missing)) is not None:
            raise TransactionError("SQLServer participating references are incomplete.")

    def _rollback(self, *, require_active: bool) -> None:
        if require_active and not in_transaction(self._connection):
            raise TransactionError("SQLServer transaction ended before rollback.")
        execute(self._connection, "IF @@TRANCOUNT>0 ROLLBACK TRANSACTION")
        if in_transaction(self._connection):
            raise TransactionError("SQLServer rollback did not end the transaction.")

    @contextmanager
    def savepoint(self) -> Iterator[None]:
        """Keep a multi-statement store operation atomic within the outer command."""
        self.require_writable(self._connection)
        self._next_savepoint += 1
        name = f"brane_store_{self._next_savepoint}"
        execute(self._connection, f"SAVE TRANSACTION {name}")
        try:
            yield
        except BaseException:
            try:
                execute(self._connection, f"ROLLBACK TRANSACTION {name}")
            except BaseException:
                self._uncertain = True
                raise TransactionRollbackOutcomeUnknownError(
                    "SQLServer savepoint rollback could not be confirmed."
                ) from None
            raise

    @contextmanager
    def read_snapshot(self) -> Iterator[None]:
        self._require_idle()
        execute(self._connection, "SET TRANSACTION ISOLATION LEVEL SNAPSHOT")
        execute(self._connection, "BEGIN TRANSACTION")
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
                    "SQLServer read snapshot rollback could not be confirmed."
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
                or not in_transaction(self._connection)
            ):
                raise TransactionScopeError("SQLServer read snapshot is no longer active.")
            yield
        else:
            with self.read_snapshot():
                yield

    def require_active(self, scope: TransactionScope | None) -> None:
        self._require_owned(scope)
        if self._uncertain or scope.outcome != "active" or self._scope is not scope:
            raise TransactionScopeError("Transaction scope is no longer active.")
        if not self._connection.autocommit or not in_transaction(self._connection):
            raise TransactionScopeError("Transaction scope has no active SQLServer transaction.")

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
            or not self._connection.autocommit
            or not in_transaction(self._connection)
        ):
            raise TransactionScopeError("An owned SQLServer snapshot is required.")

    def require_rolled_back(self, scope: TransactionScope | None) -> None:
        self._require_owned(scope)
        if scope.outcome != "rolled_back":
            raise TransactionScopeError("Transaction scope has no confirmed rollback.")

    def _require_owned(self, scope: TransactionScope | None) -> None:
        if not isinstance(scope, _SQLServerScope):
            raise TransactionScopeError("Transaction scope is foreign to SQLServer.")
        if scope.manager is not self or scope.connection is not self._connection:
            raise TransactionScopeError("Transaction scope does not belong to this manager.")
        if scope.thread_id != get_ident():
            raise TransactionScopeError("Transaction scope cannot be used from another thread.")


def in_transaction(connection: Connection) -> bool:
    """Native transaction nesting on the exact connection; no speculative reconnect."""
    return row(connection, "SELECT @@TRANCOUNT AS nesting,XACT_STATE() AS state")["nesting"] > 0
