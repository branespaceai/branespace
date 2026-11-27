"""Bounded serialized PostgreSQL writes, exact participants and honest outcomes."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, suppress
from threading import get_ident
from uuid import uuid4

from psycopg import Connection, sql
from psycopg.errors import LockNotAvailable
from psycopg.pq import TransactionStatus

from branespace.data_layer.common.transactions import AtomicCommands
from branespace.data_layer.common.transactions.connections import publishes_storage_changes
from branespace.data_layer.common.transactions.observations import TransactionObservations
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
        self.native_transaction_id = None
        self.native_transaction_replaced = False
        self.rollback_savepoint = None


class PostgreSQLUnitOfWork(AtomicCommands):
    def __init__(self, connection: Connection, *, namespace_pin=None) -> None:
        if namespace_pin is not None:
            from branespace.data_layer.postgresql.database.connection import RefreshNamespacePin

            if type(namespace_pin) is not RefreshNamespacePin:
                raise TransactionScopeError("PostgreSQL namespace admission is unavailable.")
        self._connection = connection
        self._namespace_pin = namespace_pin
        self._uncertain = False
        self._storage_phase = None
        self._read_token = None
        self._observation_retired = False
        self.observations = TransactionObservations(self._observation_witness)
        self._scope: _PostgreSQLTransactionScope | None = None
        self._next_savepoint = 0

    def _require_structure_revision(self, revision):
        from branespace.data_layer.common.transactions.connections.leased_handles import (
            LeaseConnection,
        )
        from branespace.data_layer.postgresql.database.connection import PostgreSQLConnectionOwner

        connection = self._connection
        if type(connection) is LeaseConnection:
            owner = getattr(connection._lease._owner, "_physical_profile_owner", None)
            if type(owner) is PostgreSQLConnectionOwner:
                owner.require_structure_revision(connection, revision)

    def _observation_witness(self):
        if self._observation_retired:
            raise TransactionScopeError("The PostgreSQL observation participant has been retired.")
        if self._uncertain:
            return None
        if self._scope is not None:
            return self._scope if self.pristine_writer(self._scope) else None
        if self._read_token is not None:
            from .observations import readonly_observation

            token, thread, native = self._read_token
            try:
                unchanged = (
                    thread == get_ident()
                    and self._connection.info.transaction_status == TransactionStatus.INTRANS
                    and readonly_observation(self._connection) == native
                )
            except BaseException:
                self._retire_observation()
                raise
            if not unchanged:
                self._retire_observation()
                raise TransactionScopeError("The PostgreSQL read observation changed.")
            return token
        return None

    def _retire_observation(self):
        self._observation_retired = True
        self.observations.invalidate()

    def retire(self) -> bool:
        """Retire this logical owner and report settled local custody, without SQL.

        True is only the local half of connection-reuse certification. The
        adapter must still prove native idle state and reset the physical
        connection. Failure here does not reclassify an acknowledged commit.
        """
        clean = (
            not self._observation_retired
            and not self._uncertain
            and self._scope is None
            and self._read_token is None
            and self._storage_phase is None
            and getattr(self, "_read_acquisition", None) is None
        )
        self._retire_observation()
        return clean

    @contextmanager
    def observed_snapshot(self):
        from .observations import readonly_observation

        if self._observation_retired:
            raise TransactionScopeError("The PostgreSQL observation participant has been retired.")
        if self._read_token is not None or self._scope is not None:
            raise TransactionScopeError("Snapshot observations are already active.")
        if self._connection.info.transaction_status != TransactionStatus.INTRANS:
            raise TransactionScopeError("Snapshot observations require an active transaction.")
        # This entry is used only with this module's READ ONLY snapshot owner.
        readonly = self._connection.execute("SHOW transaction_read_only").fetchone()
        if readonly is None or readonly["transaction_read_only"] != "on":
            raise TransactionScopeError("Snapshot observations require a read-only transaction.")
        native = readonly_observation(self._connection)
        if native is None:
            self._retire_observation()
            raise TransactionScopeError("Snapshot observations require native read evidence.")
        self.observations.clear()
        self._read_token = (object(), get_ident(), native)
        try:
            yield
            self._observation_witness()
        finally:
            self._read_token = None
            self.observations.clear()

    def pristine_writer(self, scope: TransactionScope) -> bool:
        """Reuse admission only before any local DML under the serialized writer."""
        from .observations import dml_observation, pristine_dml

        self.require_active(scope)
        observed = dml_observation(self._connection)
        if observed is None or observed["transaction_id"] != scope.native_transaction_id:
            scope.native_transaction_replaced = True
            self._retire_observation()
            raise TransactionScopeError("The PostgreSQL writer transaction was replaced.")
        return pristine_dml(observed)

    def _verify_writer_exit(self, scope, *, closed=False):
        """Certify the original native owner before committing or rolling back."""
        try:
            if closed:
                from branespace.data_layer.common.transactions.phase import (
                    consume_closed_writer_exit,
                )

                if consume_closed_writer_exit(self, scope):
                    return
            if self._callback_witness() is None:
                raise TransactionScopeError("PostgreSQL writer identity is unavailable.")
        except BaseException:
            scope.native_transaction_replaced = True
            self._retire_observation()
            raise

    def _restore_writer_for_rollback(self, scope):
        # PostgreSQL refuses an identity query in INERROR. This private marker
        # belongs to the admitted transaction; replacement loses it. Restoring
        # it permits the exact native-ID check before claiming original rollback.
        # The host trust boundary does not include hostile state introspection.
        try:
            self._connection.execute(f"ROLLBACK TO SAVEPOINT {scope.rollback_savepoint}")
            self._verify_writer_exit(scope)
        except BaseException:
            scope.native_transaction_replaced = True
            self._retire_observation()
            raise

    @publishes_storage_changes
    @contextmanager
    def transaction(self, *, defer_unstarted: bool = False) -> Iterator[TransactionScope]:
        if self._observation_retired:
            raise TransactionScopeError("The PostgreSQL observation participant has been retired.")
        if self._uncertain:
            raise TransactionRollbackOutcomeUnknownError(
                "The transaction participant is retired after uncertainty."
            )
        if self._connection.info.transaction_status != TransactionStatus.IDLE:
            raise TransactionError("Cannot start a nested PostgreSQL transaction.")
        self._connection.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
        scope = _PostgreSQLTransactionScope(self)
        self._scope = scope
        self.observations.clear()
        body_started = False
        try:
            # A session-level exclusive owner retains this gate across native
            # table replacement. The ordinary writer row cannot survive DROP.
            # Transaction ownership releases this shared lock on every outcome.
            if self._namespace_pin is None:
                admitted = self._connection.execute(
                    "SELECT pg_try_advisory_xact_lock_shared(hashtextextended("
                    "'branespace.core-initialization:' || current_schema(), 0)) AS admitted"
                ).fetchone()
                if admitted is None or not admitted["admitted"]:
                    error = TransactionAdmissionBusy if defer_unstarted else TransactionError
                    raise error("Core schema maintenance excludes writes.")
                row = self._connection.execute(
                    "SELECT singleton,pg_catalog.pg_current_xact_id()::text AS transaction_id "
                    "FROM core_write_serialization WHERE singleton = 1 FOR UPDATE"
                    + (" NOWAIT" if defer_unstarted else "")
                ).fetchone()
            else:
                # The closed refresh owner has an immutable admitted namespace.
                # The server routine obtains the same two locks, in order,
                # before returning the writer identity in one round trip.
                row = self._connection.execute(
                    sql.SQL("SELECT admitted,singleton,transaction_id FROM {}(%s)").format(
                        sql.Identifier(self._namespace_pin.namespace, "core_admit_refresh_writer")
                    ),
                    (self._namespace_pin.namespace,),
                ).fetchone()
                if row is not None and row["admitted"] is not True:
                    error = TransactionAdmissionBusy if defer_unstarted else TransactionError
                    raise error("Core schema maintenance excludes writes.")
            if row is None:
                raise TransactionError("Core write serialization is unavailable.")
            if type(row["singleton"]) is not int or row["singleton"] != 1:
                raise TransactionError("Core write serialization is invalid.")
            if type(row["transaction_id"]) is not str or not row["transaction_id"]:
                raise TransactionError("Core writer transaction identity is unavailable.")
            scope.native_transaction_id = row["transaction_id"]
            scope.rollback_savepoint = "brane_owner_" + uuid4().hex
            self._connection.execute(f"SAVEPOINT {scope.rollback_savepoint}")
            body_started = True
            yield scope
            self.require_command_success(scope)
            if not self._uncertain:
                if self._connection.info.transaction_status == TransactionStatus.INERROR:
                    raise TransactionError(
                        "PostgreSQL transaction was aborted by a statement failure."
                    )
                self._verify_writer_exit(scope, closed=True)
        except BaseException as primary:
            if body_started and not scope.native_transaction_replaced and not self._uncertain:
                with suppress(BaseException):
                    self._restore_writer_for_rollback(scope)
            if scope.native_transaction_replaced:
                # Cleaning up a replacement transaction cannot certify whether
                # the original owner was committed or rolled back by its caller.
                with suppress(BaseException):
                    self._rollback()
                self._uncertain = True
                scope.outcome = "unknown"
                raise TransactionRollbackOutcomeUnknownError(
                    "The PostgreSQL writer transaction was replaced outside its owner."
                ) from None
            if self._uncertain:
                scope.outcome = "unknown"
                raise TransactionRollbackOutcomeUnknownError(
                    "A savepoint rollback remains unconfirmed."
                ) from None
            try:
                self._rollback()
            except BaseException as exc:
                scope.outcome = "unknown"
                raise TransactionRollbackOutcomeUnknownError(
                    "PostgreSQL rollback could not be confirmed."
                ) from exc
            scope.outcome = "rolled_back"
            if defer_unstarted and not body_started and type(primary) is LockNotAvailable:
                self._unstarted_refusal = TransactionAdmissionBusy("Core write admission is busy.")
                raise self._unstarted_refusal from primary
            if defer_unstarted and body_started and isinstance(primary, TransactionAdmissionBusy):
                raise TransactionError("Transaction body failed after admission.") from primary
            raise primary
        else:
            if scope.native_transaction_replaced:
                with suppress(BaseException):
                    self._rollback()
                self._uncertain = True
                scope.outcome = "unknown"
                raise TransactionCommitOutcomeUnknownError(
                    "The PostgreSQL writer transaction was replaced outside its owner."
                ) from None
            if self._uncertain or self._connection.closed:
                scope.outcome = "unknown"
                raise TransactionRollbackOutcomeUnknownError(
                    "PostgreSQL participant was discarded before its outcome was confirmed."
                )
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
            # A caller may catch an uncertain outcome before returning its
            # lease. Keep that uncertainty after the per-transaction scope is
            # discarded; native IDLE alone cannot establish the lost outcome.
            if scope.outcome not in {"committed", "rolled_back"}:
                self._uncertain = True
            self._scope = None
            self.observations.clear()

    def _rollback(self) -> None:
        if self._connection.info.transaction_status not in (
            TransactionStatus.INTRANS,
            TransactionStatus.INERROR,
        ):
            raise TransactionError("PostgreSQL transaction ended before rollback.")
        self._connection.execute("ROLLBACK")
        if self._connection.info.transaction_status != TransactionStatus.IDLE:
            raise TransactionError("PostgreSQL rollback did not confirm an ended transaction.")

    def mark_rollback_uncertain(self, connection):
        """Permanently deny reuse after an unconfirmed owned savepoint rollback."""
        if connection is not self._connection:
            raise TransactionScopeError("Uncertain rollback belongs to another participant.")
        self._uncertain = True
        self.observations.clear()

    def require_active(self, scope: TransactionScope | None) -> None:
        if self._observation_retired:
            raise TransactionScopeError("The PostgreSQL observation participant has been retired.")
        if self._uncertain:
            raise TransactionScopeError("The transaction participant has an unconfirmed outcome.")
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

    @contextmanager
    def savepoint(self):
        """Keep a compound write atomic without exposing a driver transaction handle."""
        self.require_writable(self._connection)
        self._next_savepoint += 1
        name = f"brane_store_{self._next_savepoint}"
        self._connection.execute("SAVEPOINT " + name).close()
        try:
            yield
        except BaseException:
            try:
                self._connection.execute("ROLLBACK TO SAVEPOINT " + name).close()
                self._connection.execute("RELEASE SAVEPOINT " + name).close()
            except BaseException:
                self._uncertain = True
                raise TransactionRollbackOutcomeUnknownError(
                    "PostgreSQL savepoint rollback could not be confirmed."
                ) from None
            raise
        else:
            self._connection.execute("RELEASE SAVEPOINT " + name).close()

    def _callback_witness(self):
        from .observations import NativeTransactionReplaced, callback_dml_observation

        scope = self._scope
        self.require_active(scope)
        try:
            return callback_dml_observation(
                self._connection, expected_transaction_id=scope.native_transaction_id
            )
        except NativeTransactionReplaced:
            scope.native_transaction_replaced = True
            self._retire_observation()
            raise TransactionScopeError("The PostgreSQL writer transaction was replaced.") from None

    def phase_checkpoint(self, scope):
        """Bind callback DML evidence to the exact live transaction owner."""
        from branespace.data_layer.common.transactions.phase import owned_storage_phase

        phase = owned_storage_phase(self, scope)
        if phase is not None:
            return phase.checkpoint(scope)
        self.require_active(scope)
        value = self._callback_witness()
        if value is None:
            raise TransactionScopeError("Callback mutation evidence is unavailable.")
        return self, scope, get_ident(), value

    def require_phase_unchanged(self, scope, checkpoint):
        from branespace.data_layer.common.transactions.phase import owned_storage_phase

        phase = owned_storage_phase(self, scope)
        if phase is not None:
            phase.require_unchanged(scope, checkpoint)
            return
        self.require_active(scope)
        if (
            type(checkpoint) is not tuple
            or len(checkpoint) != 4
            or checkpoint[0] is not self
            or checkpoint[1] is not scope
            or checkpoint[2] != get_ident()
            or self._callback_witness() != checkpoint[3]
        ):
            raise TransactionScopeError("A callback changed its storage transaction.")

    def accept_phase_owned_writes(self, scope):
        """Only an explicit phase owner can acknowledge its known writes."""
        self.require_active(scope)
        if self._storage_phase is not None:
            self._storage_phase.accept_owned_writes(scope)

    def require_rolled_back(self, scope: TransactionScope | None) -> None:
        self._require_owned(scope)
        if scope.outcome != "rolled_back":
            raise TransactionScopeError("Transaction scope has no confirmed rollback.")

    def _require_owned(self, scope: TransactionScope | None) -> None:
        if self._observation_retired:
            raise TransactionScopeError("The PostgreSQL observation participant has been retired.")
        if not isinstance(scope, _PostgreSQLTransactionScope):
            raise TransactionScopeError("Transaction scope is foreign to PostgreSQL.")
        if scope.manager is not self or scope.connection is not self._connection:
            raise TransactionScopeError("Transaction scope does not belong to this manager.")
        if scope.thread_id != get_ident():
            raise TransactionScopeError("Transaction scope cannot be used from another thread.")


@contextmanager
def postgresql_read_snapshot(
    connection: Connection, *, transactions: PostgreSQLUnitOfWork | None = None
) -> Iterator[None]:
    if transactions is not None:
        if (
            not isinstance(transactions, PostgreSQLUnitOfWork)
            or transactions._connection is not connection
            or transactions._observation_retired
        ):
            raise TransactionScopeError("PostgreSQL read snapshot owner is unavailable.")
        if transactions._uncertain:
            raise TransactionRollbackOutcomeUnknownError(
                "The transaction participant is retired after uncertainty."
            )
    if connection.info.transaction_status != TransactionStatus.IDLE:
        raise TransactionError("Cannot start a nested PostgreSQL read snapshot.")
    connection.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
    try:
        yield
    finally:
        try:
            PostgreSQLUnitOfWork(connection)._rollback()
        except BaseException as exc:
            # Some repository-owned read helpers have no explicit UOW argument.
            # Discard their lease as well, so catching this error cannot turn an
            # apparently idle transport into a reusable resource.
            discard_after_unconfirmed_rollback(connection, transactions=transactions)
            raise TransactionRollbackOutcomeUnknownError(
                "PostgreSQL read snapshot rollback could not be confirmed."
            ) from exc


def discard_after_unconfirmed_rollback(connection, *, transactions=None):
    """Retire this participant; closing does not certify the rollback outcome."""
    if transactions is not None:
        transactions.mark_rollback_uncertain(connection)
    # Preserve the unconfirmed rollback error even if disposal also fails.
    with suppress(BaseException):
        connection.close()
