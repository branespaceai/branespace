"""Database-serialized MySQL writes and coherent read-only snapshots."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, suppress
from threading import get_ident

from pymysql import Connection
from pymysql.constants.SERVER_STATUS import SERVER_STATUS_IN_TRANS

from branespace.data_layer.common.transactions import AtomicCommands
from branespace.data_layer.common.transactions.connections import publishes_storage_changes
from branespace.data_layer.common.transactions.observations import TransactionObservations
from branespace.data_layer.mysql.database.change_tracking import (
    MutationProfile,
    capture_mutation_profile,
    writer_profile_dependencies,
)
from branespace.data_layer.mysql.database.locks import (
    MySQLNamespaceBusy,
    acquire_writer_row,
    session_lock,
)
from branespace.data_layer.mysql.database.statements import execute, row
from branespace.data_layer.mysql.transactions.observations import NativeCustodyObservations
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommitOutcomeUnknownError,
    TransactionError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScope,
    TransactionScopeError,
)

_WRITER_PROFILE_READERS = capture_mutation_profile, writer_profile_dependencies
_WRITER_ROW = acquire_writer_row
_MAINTENANCE_ROW = row
_MAINTENANCE_LOCK = session_lock


class _MySQLScope(TransactionScope):
    def __init__(self, manager: MySQLUnitOfWork) -> None:
        self.manager = manager
        self.connection = manager._connection
        self.thread_id = get_ident()
        self.outcome = "active"
        self.admission_refusal = None
        self.native_observation = None
        self.native_transaction_replaced = False
        self.native_context_changed = False
        self.mutation_profile = None


class MySQLUnitOfWork(AtomicCommands):
    def __init__(
        self, connection: Connection, *, readonly: bool = False, wait_for_locks: bool = True
    ) -> None:
        if type(readonly) is not bool or type(wait_for_locks) is not bool:
            raise ValueError("MySQL transaction policy is invalid.")
        self._connection = connection
        self._storage_phase = None
        self._read_token = None
        self._observation_retired = False
        self._native_observations = NativeCustodyObservations(connection)
        self.observations = TransactionObservations(self._observation_witness)
        self._readonly, self._wait_for_locks = readonly, wait_for_locks
        self._scope: _MySQLScope | None = None
        self._reading = False
        self._read_thread: int | None = None
        self._uncertain = False
        self._unstarted_refusal = None
        self._next_savepoint = 0
        self._write_generation = 0
        self._admission_step = None
        self._structural_profile_owner = None
        self._structural_profile_candidate = None
        self._fixed_read_active = False
        self._fixed_profile_head = self._read_profile = None
        self._fixed_profile_context = None

    def _read_profile_eligible(self):
        """Use physical eligibility; retain conservative unowned-read auditing."""
        from branespace.data_layer.common.transactions.connections.leased_handles import (
            LeaseConnection,
        )
        from branespace.data_layer.common.transactions.schema_current.maintenance import _head
        from branespace.data_layer.mysql.database.change_tracking import change_tracking_eligible
        from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections

        owner = self._structural_profile_owner
        if (
            type(self) is MySQLUnitOfWork
            and type(owner) is MySQLRuntimeConnections
            and owner._revision is not None
            and type(self._connection) is LeaseConnection
            and type(owner._history) is CoreHistoryAdmission
            and self._connection._lease._owner is owner._owner
            and type(self._native_observations) is NativeCustodyObservations
            and self._native_observations._key(self._connection) is not None
        ):
            profile = owner.clock_profile(self._connection)
            return profile is not None and profile.context == self._read_token[1].context
        if not self._fixed_read_active or owner is None:
            return change_tracking_eligible(self._connection)
        if self._read_profile is not None:
            return self._read_profile
        head = _head(self._connection, "mysql")
        self._fixed_profile_head = head
        self._fixed_profile_context = self._read_token[1].context
        if head["complete"] != 1:
            return False
        key = (
            owner._revision,
            owner._history,
            self._read_token[1].context,
            tuple(sorted(head.items())),
        )
        self._read_profile = owner._structural_profile == key or change_tracking_eligible(
            self._connection
        )
        if self._read_profile:
            self._structural_profile_candidate = key
        return self._read_profile

    @contextmanager
    def fixed_read_snapshot(self):
        """Withhold fixed facts until a fresh post-snapshot generation agrees.

        MySQL user locks have no shared mode. Reusing them here would serialize
        unrelated readers. The original read-only native witness remains live;
        after its acknowledged rollback a fresh autocommit read detects every
        supported maintenance interval, including a completed change back to
        equivalent data. No application callback runs within this fixed owner.
        """
        if self._fixed_read_active:
            raise TransactionScopeError("Fixed MySQL read custody is already active.")
        self._fixed_read_active = True
        try:
            with self.read_snapshot():
                yield
            if self._fixed_profile_head is not None:
                if in_transaction(self._connection) or not self._connection.get_autocommit():
                    raise TransactionScopeError("MySQL fixed read cleanup has no idle proof.")
                current = row(
                    self._connection,
                    "SELECT core_schema_current.*,DATABASE() AS profile_database,"
                    "CURRENT_USER() AS profile_principal,CURRENT_ROLE() AS profile_roles "
                    "FROM core_schema_current WHERE singleton=1",
                )
                context = (
                    None
                    if current is None
                    else tuple(
                        current.pop(name)
                        for name in ("profile_database", "profile_principal", "profile_roles")
                    )
                )
                if current != self._fixed_profile_head or context != self._fixed_profile_context:
                    raise TransactionScopeError(
                        "MySQL structural profile changed during fixed read."
                    )
        except BaseException:
            self._structural_profile_candidate = None
            self._retire_observation()
            raise
        finally:
            self._fixed_read_active = False
            self._fixed_profile_head = self._read_profile = None
            self._fixed_profile_context = None

    def _native_step(self):
        return row(self._connection, "SELECT @branespace_mutation_count AS value")["value"]

    def _unmodified_writer_after(self, generation):
        self.require_writable(self._connection)
        current = self._require_native_writer()
        return (
            current.mutation == self._scope.native_observation.mutation
            and current.context == self._scope.native_observation.context
            and self._write_generation == generation + 1
            and type(self._admission_step) is int
            and self._admission_step >= 0
            and current.mutation[0] == self._admission_step
        )

    def _require_idle(self) -> None:
        self._unstarted_refusal = None
        if self._observation_retired:
            raise TransactionScopeError("The MySQL observation participant has been retired.")
        if self._uncertain:
            raise TransactionError("MySQL connection has an unresolved transaction outcome.")
        if self._scope is not None or self._reading or in_transaction(self._connection):
            raise TransactionError("Cannot start a nested MySQL transaction.")
        if not self._connection.get_autocommit():
            raise TransactionError(
                "MySQL transaction custody requires explicit transactions on an autocommit session."
            )

    def _retire_observation(self):
        self._observation_retired = True
        self._native_observations.clear()
        self.observations.invalidate()

    def _observation_witness(self):
        if self._observation_retired:
            raise TransactionScopeError("The MySQL observation participant has been retired.")
        if self._scope is not None:
            return self._scope if self.pristine_writer(self._scope) else None
        if self._reading and self._read_token is not None:
            token, native = self._read_token
            try:
                self.require_readable(self._connection)
                unchanged = self._native_observations.observe(self._connection) == native
            except BaseException:
                self._retire_observation()
                raise
            if not unchanged:
                self._retire_observation()
                raise TransactionScopeError("The MySQL read observation changed.")
            return token
        return None

    def _require_native_writer(self):
        scope = self._scope
        if scope is None or scope.native_observation is None:
            raise TransactionScopeError("Native MySQL writer custody is unavailable.")
        if self._observation_retired or scope.native_transaction_replaced:
            raise TransactionScopeError("The MySQL observation participant has been retired.")
        try:
            current = self._native_observations.observe(self._connection)
        except BaseException:
            current = None
        if current is None or current.identity != scope.native_observation.identity:
            scope.native_transaction_replaced = True
            self._retire_observation()
            raise TransactionScopeError("Native MySQL writer custody could not be confirmed.")
        if current.context != scope.native_observation.context:
            scope.native_context_changed = True
        return current

    def _check_writer_before_cleanup(self, scope):
        # Check even when the body threw before a callback checkpoint. Cleaning
        # a replacement transaction cannot establish the original owner's result.
        if scope.native_observation is not None:
            with suppress(BaseException):
                self._require_native_writer()
        return scope.native_transaction_replaced

    def pristine_writer(self, scope: TransactionScope) -> bool:
        """Reuse admission only before any local DML under the serialized writer."""
        self.require_active(scope)
        if not self._unmodified_writer_after(self._write_generation - 1):
            return False
        return self._writer_mutation_profile(scope.native_observation) is not None

    def _writer_mutation_profile(self, current):
        from branespace.data_layer.common.transactions.connections.leased_handles import (
            LeaseConnection,
        )
        from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections

        scope = self._scope
        self.require_active(scope)
        if scope.native_context_changed or current.context != scope.native_observation.context:
            return None
        owner = self._structural_profile_owner
        if (
            type(owner) is MySQLRuntimeConnections
            and owner._revision is not None
            and type(self._connection) is LeaseConnection
            and self._connection._lease._owner is owner._owner
        ):
            owner.clock_profile(self._connection)
        if scope.mutation_profile is None:
            profile = self._acquire_writer_profile(current.context)
            if type(profile) is not MutationProfile or profile.context != current.context:
                return None
            scope.mutation_profile = profile
        profile = scope.mutation_profile
        return (
            profile
            if type(profile) is MutationProfile and profile.context == current.context
            else None
        )

    def _acquire_writer_profile(self, context):
        from branespace.data_layer.common.transactions.connections.leased_handles import (
            LeaseConnection,
        )
        from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections

        owner = self._structural_profile_owner
        connection = self._connection
        if (
            type(self) is not MySQLUnitOfWork
            or type(owner) is not MySQLRuntimeConnections
            or owner._revision is None
            or type(connection) is not LeaseConnection
            or type(owner._history) is not CoreHistoryAdmission
            or connection._lease._owner is not owner._owner
            or type(self._native_observations) is not NativeCustodyObservations
            or self._native_observations._key(connection) is None
            or any(
                actual is not original
                for actual, original in zip(
                    (capture_mutation_profile, writer_profile_dependencies),
                    _WRITER_PROFILE_READERS,
                    strict=True,
                )
            )
        ):
            return capture_mutation_profile(connection)
        profile = owner.clock_profile(connection)
        return profile if profile is not None and profile.context == context else None

    def _require_structure_revision(self, revision):
        from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections

        owner = self._structural_profile_owner
        if type(owner) is MySQLRuntimeConnections and owner._revision is not None:
            owner.require_structure_revision(self._connection, revision)

    def _begin_serialized_writer(self, fail_if_busy):
        execute(self._connection, "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        execute(self._connection, "START TRANSACTION")
        if not acquire_writer_row(self._connection, fail_if_busy=fail_if_busy):
            self._refuse_writer("Core write admission is busy.", acquire_writer_row is _WRITER_ROW)

    def _refuse_writer(self, message, proven):
        if not proven:
            raise TransactionError(message)
        self._scope.admission_refusal = TransactionAdmissionBusy(message)
        raise self._scope.admission_refusal

    def _admit_writer(self, defer_unstarted):
        fail_if_busy = defer_unstarted or not self._wait_for_locks
        self._begin_serialized_writer(fail_if_busy)
        custody = row(
            self._connection,
            "SELECT IS_USED_LOCK(SHA2(CONCAT('branespace:',DATABASE(),':initialization'),256)) "
            "AS owner,CONNECTION_ID() AS current,DATABASE() AS db",
        )
        if custody["owner"] is None or custody["owner"] == custody["current"]:
            return
        if fail_if_busy:
            self._refuse_writer("Core schema maintenance excludes writes.", row is _MAINTENANCE_ROW)

        # A cold runtime connection audits under the same lock as maintenance.
        # Drop the unentered writer before waiting so an actual restorer can
        # drain the row. Reacquire in maintenance order before admitting any work.
        try:
            self._rollback(require_active=True)
        except BaseException:
            self._uncertain = True
            raise TransactionRollbackOutcomeUnknownError(
                "MySQL could not confirm rollback before waiting for writer admission."
            ) from None
        guard = None
        try:
            with session_lock(
                self._connection, custody["db"], "initialization", wait_for_owner=True
            ) as guard:
                self._begin_serialized_writer(False)
        except MySQLNamespaceBusy:
            self._refuse_writer(
                "Core schema maintenance excludes writes.",
                guard is None and session_lock is _MAINTENANCE_LOCK,
            )
        except BaseException:
            if guard is None or guard.failed:
                self._uncertain = True
            raise

    @publishes_storage_changes
    @contextmanager
    def transaction(self, *, defer_unstarted: bool = False) -> Iterator[TransactionScope]:
        if self._readonly:
            raise TransactionScopeError("This MySQL session is read-only.")
        self._require_idle()
        self._next_savepoint = 0
        scope = _MySQLScope(self)
        self._scope = scope
        self.observations.clear()
        entered = False
        try:
            self._admit_writer(defer_unstarted)
            entered = True
            self._write_generation += 1
            self._admission_step = self._native_step()
            scope.native_observation = self._native_observations.begin(self._connection)
            if scope.native_observation is None:
                raise TransactionError("Native MySQL writer custody is unavailable.")
            yield scope
            self.require_command_success(scope)
            self._validate_deferred_references()
        except BaseException as primary:
            if self._check_writer_before_cleanup(scope):
                with suppress(BaseException):
                    self._rollback(require_active=False)
                self._uncertain = True
                scope.outcome = "unknown"
                raise TransactionRollbackOutcomeUnknownError(
                    "The original MySQL writer outcome could not be confirmed."
                ) from None
            try:
                self._rollback(require_active=entered)
            except BaseException:
                self._uncertain = True
                scope.outcome = "unknown"
                raise TransactionRollbackOutcomeUnknownError(
                    "MySQL rollback could not be confirmed."
                ) from None
            scope.outcome = "rolled_back"
            if not entered and primary is scope.admission_refusal:
                if self._uncertain:
                    raise TransactionRollbackOutcomeUnknownError(
                        "MySQL writer admission cleanup could not be confirmed."
                    ) from None
                self._unstarted_refusal = primary
            if entered and isinstance(primary, TransactionAdmissionBusy):
                raise TransactionError("Transaction body failed after admission.") from None
            raise
        else:
            if self._check_writer_before_cleanup(scope):
                with suppress(BaseException):
                    self._rollback(require_active=False)
                self._uncertain = True
                scope.outcome = "unknown"
                raise TransactionCommitOutcomeUnknownError(
                    "The original MySQL writer outcome could not be confirmed."
                ) from None
            if scope.native_context_changed:
                try:
                    self._rollback(require_active=True)
                except BaseException:
                    self._uncertain = True
                    scope.outcome = "unknown"
                    raise TransactionRollbackOutcomeUnknownError(
                        "MySQL context-change rollback could not be confirmed."
                    ) from None
                scope.outcome = "rolled_back"
                raise TransactionScopeError("The MySQL writer context changed.")
            if self._uncertain or not in_transaction(self._connection):
                self._uncertain = True
                scope.outcome = "unknown"
                raise TransactionCommitOutcomeUnknownError(
                    "MySQL transaction ended before COMMIT could be dispatched."
                )
            scope.outcome = "commit_pending"
            try:
                self._connection.commit()
                if in_transaction(self._connection):
                    raise TransactionError("MySQL commit did not end the transaction.")
            except BaseException:
                # Cached connection state and a later successful rollback do
                # not establish whether a dispatched commit reached the server.
                self._uncertain = True
                scope.outcome = "unknown"
                raise TransactionCommitOutcomeUnknownError(
                    "MySQL COMMIT acknowledgement is unavailable."
                ) from None
            scope.outcome = "committed"
        finally:
            self._scope = None
            self.observations.clear()

    def _validate_deferred_references(self):
        # MySQL has no deferred foreign keys. These four participating edges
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
            raise TransactionError("MySQL participating references are incomplete.")

    def _rollback(self, *, require_active: bool) -> None:
        if require_active and not in_transaction(self._connection):
            raise TransactionError("MySQL transaction ended before rollback.")
        self._connection.rollback()
        if in_transaction(self._connection):
            raise TransactionError("MySQL rollback did not end the transaction.")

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
                    "MySQL savepoint rollback could not be confirmed."
                ) from None
            raise
        finally:
            if not self._uncertain and in_transaction(self._connection):
                execute(self._connection, f"RELEASE SAVEPOINT {name}")

    @contextmanager
    def read_snapshot(self) -> Iterator[None]:
        self._require_idle()
        # Override any caller's one-shot isolation setting before START.
        execute(self._connection, "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        execute(self._connection, "START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
        self._reading = True
        self._read_thread = get_ident()
        self.observations.clear()
        try:
            native = self._native_observations.begin(self._connection)
            if native is None or not native.readonly or native.isolation != "REPEATABLE-READ":
                self._retire_observation()
                raise TransactionScopeError("Native MySQL read evidence is unavailable.")
            self._read_token = (object(), native)
            try:
                yield
            finally:
                self._observation_witness()
        finally:
            try:
                self._rollback(require_active=False)
            except BaseException:
                self._uncertain = True
                raise TransactionRollbackOutcomeUnknownError(
                    "MySQL read snapshot rollback could not be confirmed."
                ) from None
            finally:
                self._reading = False
                self._read_thread = None
                self._read_token = None
                self.observations.clear()

    @contextmanager
    def coherent_read(self) -> Iterator[None]:
        """Join only this manager's live snapshot/writer, or open a fresh snapshot."""
        if self._scope is not None:
            self.require_active(self._scope)
            yield
        elif self._reading:
            if (
                self._uncertain
                or self._observation_retired
                or self._read_thread != get_ident()
                or not in_transaction(self._connection)
            ):
                raise TransactionScopeError("MySQL read snapshot is no longer active.")
            yield
        else:
            with self.read_snapshot():
                yield

    def require_active(self, scope: TransactionScope | None) -> None:
        self._require_owned(scope)
        if (
            self._uncertain
            or self._observation_retired
            or scope.outcome != "active"
            or self._scope is not scope
        ):
            raise TransactionScopeError("Transaction scope is no longer active.")
        if not self._native_observations.autocommit(self._connection) or not in_transaction(
            self._connection
        ):
            raise TransactionScopeError("Transaction scope has no active MySQL transaction.")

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
            or self._observation_retired
            or not self._reading
            or self._read_thread != get_ident()
            or not self._native_observations.autocommit(self._connection)
            or not in_transaction(self._connection)
        ):
            raise TransactionScopeError("An owned MySQL snapshot is required.")

    def _callback_witness(self):
        current = self._require_native_writer()
        if self._writer_mutation_profile(current) is None:
            return None
        return current.identity, current.mutation, current.context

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
        if not isinstance(scope, _MySQLScope):
            raise TransactionScopeError("Transaction scope is foreign to MySQL.")
        if scope.manager is not self or scope.connection is not self._connection:
            raise TransactionScopeError("Transaction scope does not belong to this manager.")
        if scope.thread_id != get_ident():
            raise TransactionScopeError("Transaction scope cannot be used from another thread.")


def in_transaction(connection: Connection) -> bool:
    """Native protocol status from the most recent response; no speculative reconnect."""
    return bool(connection.server_status & SERVER_STATUS_IN_TRANS)
