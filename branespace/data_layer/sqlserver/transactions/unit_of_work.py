"""Database-serialized SQLServer writes and coherent read-only snapshots."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, suppress
from threading import get_ident

from pyodbc import Connection

from branespace.data_layer.common.transactions import AtomicCommands
from branespace.data_layer.common.transactions.connections import publishes_storage_changes
from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
from branespace.data_layer.common.transactions.observations import TransactionObservations
from branespace.data_layer.common.transactions.phase import require_read_observation
from branespace.data_layer.sqlserver.database.change_tracking import change_tracking_eligible
from branespace.data_layer.sqlserver.database.connection import (
    SQLServerConnection,
    writer_row_timeout,
)
from branespace.data_layer.sqlserver.database.locks import (
    _MaintenanceAdmissionBusy,
    admit_core_write,
    session_lock,
)
from branespace.data_layer.sqlserver.database.statements import execute, row
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommitOutcomeUnknownError,
    TransactionError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScope,
    TransactionScopeError,
)

_CONTEXT_SQL = (
    "DB_ID() AS database_id,USER_ID() AS user_id,SUSER_SID() AS login_sid,"
    "SCHEMA_NAME() AS namespace"
)
_MAINTENANCE_ADMISSION = admit_core_write
_READ_STATE_SQL = (
    "CURRENT_TRANSACTION_ID() AS transaction_id,@@TRANCOUNT AS nesting,"
    "XACT_STATE() AS state,s.transaction_isolation_level AS isolation,"
    "CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8)) AS writes," + _CONTEXT_SQL
)


def _native_context(observed):
    if observed is None:
        return None
    values = tuple(
        observed.get(key) for key in ("database_id", "user_id", "login_sid", "namespace")
    )
    if (
        type(values[0]) is not int
        or values[0] <= 0
        or type(values[1]) is not int
        or values[1] <= 0
        or type(values[2]) is not bytes
        or not values[2]
        or type(values[3]) is not str
        or not values[3]
    ):
        return None
    return values


class _SQLServerScope(TransactionScope):
    def __init__(self, manager: SQLServerUnitOfWork) -> None:
        self.manager = manager
        self.connection = manager._connection
        self.thread_id = get_ident()
        self.outcome = "active"
        self.native_identity = None
        self.native_context = None
        self.native_failure_epoch = None
        self.mutation_profile = None


class SQLServerUnitOfWork(AtomicCommands):
    def __init__(
        self, connection: Connection, *, readonly: bool = False, wait_for_locks: bool = True
    ) -> None:
        if type(readonly) is not bool or type(wait_for_locks) is not bool:
            raise ValueError("SQLServer transaction policy is invalid.")
        self._connection = connection
        self._storage_phase = None
        self._read_token = None
        self._read_retired = False
        self._retired = False
        self._read_exclusion = self._read_profile = None
        self._read_state_observation = None
        self._structural_profile_owner = None
        self._structural_profile_candidate = None
        self.observations = TransactionObservations(self._observation_witness)
        self._readonly, self._wait_for_locks = readonly, wait_for_locks
        self._scope: _SQLServerScope | None = None
        self._reading = False
        self._read_thread: int | None = None
        self._uncertain = False
        self._next_savepoint = 0
        self._write_generation = 0
        self._unstarted_refusal = None
        self._admission_step = None
        native = (
            connection.native_for_validation()
            if type(connection) is LeaseConnection
            else connection
        )
        self._owned_connection = native if type(native) is SQLServerConnection else None
        if type(native) is SQLServerConnection and native._runtime_owned:
            native._require_borrower()
            self._structural_profile_owner = getattr(native, "_structural_profile_owner", None)
            native._units.append(self)

    def retire(self) -> bool:
        """Fence this logical owner and report settled local custody, without SQL.

        A true result certifies only this owner's local lifetime. Native idle,
        cursor, lock and session-profile cleanup remain the transport owner's
        responsibility. Existing scope outcomes are never reclassified here.
        """
        clean = (
            not self._retired
            and not self._read_retired
            and not self._uncertain
            and self._scope is None
            and not self._reading
            and self._read_thread is None
            and self._read_token is None
            and self._read_exclusion is None
            and self._read_profile is None
            and self._storage_phase is None
            and getattr(self, "_read_acquisition", None) is None
            and getattr(self, "_closed_writer_lifetime", None) is None
        )
        self._retired = True
        self._unstarted_refusal = None
        self._retire_read()
        return clean

    def _require_live(self):
        if self._retired:
            raise TransactionScopeError("The SQLServer transaction owner has been retired.")

    def _owns_native_transport(self):
        """Exclusive custody lets this owner trust acknowledged native commands.

        This is local ownership, never a transaction or authorization result.
        Raw handles and outstanding cursors retain independent native checks.
        """
        native, connection = self._owned_connection, self._connection
        if type(connection) is LeaseConnection:
            connection = connection.native_for_validation()
        if type(native) is not SQLServerConnection or connection is not native:
            return False
        native._require_borrower()
        return native._runtime_owned and not (
            native._raw_exposed or native._cursor_failed or native._cursor_count
        )

    def _native_step(self):
        self._require_live()
        # CONTEXT_INFO returns 128 right-padded bytes; our counter occupies the
        # first eight. Converting the entire value would discard the counter.
        observed = row(
            self._connection,
            "SELECT CURRENT_TRANSACTION_ID() AS transaction_id,@@TRANCOUNT AS nesting,"
            "XACT_STATE() AS state,s.transaction_isolation_level AS isolation,"
            "CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8)) AS value," + _CONTEXT_SQL + " "
            "FROM sys.dm_exec_sessions s WHERE s.session_id=@@SPID",
        )
        if self._scope is not None and self._scope.native_identity is not None:
            self._require_writer_identity(observed)
            self._accept_native_failure_epoch(self._scope)
        return observed["value"]

    def _accept_native_failure_epoch(self, scope):
        if self._owned_connection is not None:
            scope.native_failure_epoch = self._owned_connection._execution_failures

    def _require_writer_identity(self, observed):
        scope = self._scope
        identity = None
        if observed is not None:
            identity = tuple(
                observed[key] for key in ("transaction_id", "nesting", "state", "isolation")
            )
        if (
            scope is None
            or scope.native_identity is None
            or identity != scope.native_identity
            or any(type(value) is not int for value in identity)
            or scope.native_context is None
            or _native_context(observed) != scope.native_context
        ):
            self._uncertain = True
            self._read_retired = True
            self.observations.invalidate()
            raise TransactionScopeError("The SQLServer writer transaction changed.")

    def _unmodified_writer_after(self, generation):
        self._require_active_local(self._scope)
        return (
            self._write_generation == generation + 1
            and type(self._admission_step) is int
            and self._admission_step >= 0
            and self._native_step() == self._admission_step
        )

    def _require_idle(self) -> None:
        self._require_idle_local()
        if in_transaction(self._connection):
            raise TransactionError("Cannot start a nested SQLServer transaction.")

    def _require_idle_local(self) -> None:
        """Local owner checks; native admission remains the caller's obligation."""
        self._require_live()
        self._unstarted_refusal = None
        if self._read_retired:
            raise TransactionScopeError("The SQLServer read participant has been retired.")
        if self._uncertain:
            raise TransactionError("SQLServer connection has an unresolved transaction outcome.")
        if self._scope is not None or self._reading:
            raise TransactionError("Cannot start a nested SQLServer transaction.")
        if not self._connection.autocommit:
            raise TransactionError(
                "SQLServer transaction custody requires explicit transactions on an autocommit session."
            )

    def _observation_witness(self):
        if self._read_retired:
            raise TransactionScopeError("The SQLServer read participant has been retired.")
        if self._scope is not None:
            return self._scope if self.pristine_writer(self._scope) else None
        if self._reading and self._read_token is not None:
            # Checkpoints must observe native changes, even while getters share
            # this phase's already admitted snapshot owner.
            self._require_read_snapshot()
            try:
                physical = self._physical_clock_profile(self._read_token[1][4:8])
                if physical is not None:
                    eligible = physical
                elif self._read_exclusion is None:
                    eligible = change_tracking_eligible(self._connection)
                else:
                    if self._read_profile is None:
                        self._read_profile = self._retained_read_profile()
                        self._require_read_snapshot()
                    eligible = self._read_profile
            except BaseException:
                self._retire_read()
                raise
            if not eligible:
                # Maintenance owners can read coherent snapshots but cannot
                # prove the restricted runtime's mutation profile. Refuse reuse;
                # a phase requiring a trusted witness still rejects None.
                self.observations.invalidate()
                return None
            return self._read_token[0]
        return None

    def _retained_read_profile(self):
        """Reuse one selected owner's audited profile under both fresh barriers.

        The snapshot starts after shared maintenance locks. The fresh native
        witness binds principal/schema and lock custody; the complete protected
        generation binds every supported Core and declared-record mutation.
        Nothing here retains a permission decision or online vector slot proof.
        """
        from branespace.data_layer.common.transactions.schema_current.maintenance import _head

        physical = self._physical_clock_profile(self._read_token[1][4:8])
        if physical is not None:
            return physical
        owner = self._structural_profile_owner
        if owner is None:
            return change_tracking_eligible(self._connection)
        head = _head(self._connection, "sqlserver")
        if head["complete"] != 1:
            return False
        key = (
            owner._revision,
            owner._history,
            self._read_token[1][4:-1],
            tuple(sorted(head.items())),
        )
        if owner._structural_profile == key:
            return True
        if not change_tracking_eligible(self._connection):
            return False
        # Only a successfully cleaned borrower may publish this candidate.
        self._structural_profile_candidate = key
        return True

    def _physical_clock_profile(self, context=None):
        from branespace.data_layer.sqlserver.transactions.ownership import (
            SQLServerRuntimeConnections,
        )

        owner = self._structural_profile_owner
        if type(owner) is not SQLServerRuntimeConnections or owner._revision is None:
            return None
        return owner.clock_profile(self._connection, context=context)

    def _require_structure_revision(self, revision):
        from branespace.data_layer.sqlserver.transactions.ownership import (
            SQLServerRuntimeConnections,
        )

        owner = self._structural_profile_owner
        if type(owner) is SQLServerRuntimeConnections and owner._revision is not None:
            owner.require_structure_revision(self._connection, revision)

    def _read_state_key(self):
        self._require_live()
        native = self._owned_connection
        connection = self._connection
        if type(connection) is LeaseConnection:
            connection = connection.native_for_validation()
        reusable = type(native) is SQLServerConnection and connection is native
        if reusable:
            native._require_borrower()
            reusable = not (native._raw_exposed or native._cursor_failed or native._cursor_count)
        return (
            None
            if not reusable
            else (
                native,
                get_ident(),
                native._native_activity,
                native._execution_failures,
                self._read_exclusion,
            )
        )

    def _native_read_state(self):
        """One native transaction, snapshot mode and non-rollback DML counter.

        Native transaction and database/principal coordinates require no extra
        server-wide privilege. Neither a replacement transaction nor a USE or
        impersonation change can inherit the original CONTEXT_INFO proof.
        With exclusive cursor custody, no intervening native activity means
        the same observation. An open cursor or raw handle disables that reuse;
        all statement activity invalidates it without classifying the SQL.
        """
        key = self._read_state_key()
        if key is not None and self._read_state_observation is not None:
            previous, observed = self._read_state_observation
            if previous == key:
                return observed
        self._read_state_observation = None
        locks, parameters = "", None
        if self._read_exclusion is not None:
            parameters = dict(zip(("initialization", "barrier"), self._read_exclusion, strict=True))
            locks = (
                ",APPLOCK_MODE('public',%(initialization)s,'Session') AS initialization_mode"
                ",APPLOCK_MODE('public',%(barrier)s,'Session') AS barrier_mode"
            )
        value = row(
            self._connection,
            "SELECT " + _READ_STATE_SQL + locks + " "
            "FROM sys.dm_exec_sessions s WHERE s.session_id=@@SPID",
            parameters,
        )
        return self._remember_native_read_state(value)

    def _remember_native_read_state(self, value):
        """Decode this adapter's completed native SELECT before lending its witness."""
        self._read_state_observation = None
        context = _native_context(value)
        if (
            value is None
            or context is None
            or any(
                type(value[key]) is not int
                for key in ("transaction_id", "nesting", "state", "isolation", "writes")
            )
            or value["transaction_id"] <= 0
            or value["nesting"] != 1
            or value["state"] != 1
            or value["isolation"] != 5
            or value["writes"] < 0
            or self._read_exclusion is not None
            and (value.get("initialization_mode"), value.get("barrier_mode"))
            != ("Shared", "Shared")
        ):
            return None
        observed = (
            tuple(value[key] for key in ("transaction_id", "nesting", "state", "isolation"))
            + context
            + (value["writes"],)
        )
        key = self._read_state_key()
        if key is not None:
            self._read_state_observation = key, observed
        return observed

    def _retire_read(self):
        self._read_retired = True
        self.observations.invalidate()

    def _require_read_snapshot(self, *, allow_observed=False):
        # A refused foreign caller cannot retire the legitimate reader's
        # observation or touch its native transport.
        if self._read_thread != get_ident():
            raise TransactionScopeError("An owned SQLServer snapshot is required.")
        try:
            unchanged = (
                not self._read_retired
                and not self._uncertain
                and self._reading
                and self._connection.autocommit
                and self._read_token is not None
                and (
                    allow_observed
                    and require_read_observation(self, self._connection)
                    or self._native_read_state() == self._read_token[1]
                )
            )
        except BaseException:
            self._retire_read()
            raise
        if not unchanged:
            self._retire_read()
            raise TransactionScopeError("The SQLServer read observation changed.")

    def pristine_writer(self, scope: TransactionScope) -> bool:
        """Reuse admission only before any local DML under the serialized writer."""
        self._require_active_local(scope)
        return (
            self._unmodified_writer_after(self._write_generation - 1)
            and self._writer_change_tracking()
        )

    def _writer_change_tracking(self):
        """Retain metadata after the caller's fresh native identity/counter read.

        Ordinary runtime has no DDL, grant or impersonation authority. The
        writer's initialization lock excludes supported personal maintenance;
        managed maintenance publishes a non-ready phase under the writer gate
        before its DDL. Direct administrator changes are outside that boundary.
        Nothing survives commit, and no permission decision is retained here.
        """
        scope = self._scope
        self._require_active_local(scope)
        physical = self._physical_clock_profile(scope.native_context)
        if physical is not None:
            return physical
        if scope.mutation_profile is None:
            namespace = row(
                self._connection,
                "SELECT TOP(1) phase FROM managed_namespace_history ORDER BY revision DESC",
            )
            if namespace is not None and namespace["phase"] != "ready":
                return False
            if not change_tracking_eligible(self._connection):
                return False
            self.require_active(scope)
            scope.mutation_profile = scope.native_context
        return scope.mutation_profile == scope.native_context

    @publishes_storage_changes
    @contextmanager
    def transaction(self, *, defer_unstarted: bool = False) -> Iterator[TransactionScope]:
        if self._readonly:
            raise TransactionScopeError("This SQLServer session is read-only.")
        self._require_idle()
        self._next_savepoint = 0
        scope = _SQLServerScope(self)
        self._scope = scope
        self.observations.clear()
        entered = False
        native_busy = False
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
            if record.get("singleton") == -1:
                native_busy = True
                raise TransactionError("The SQL Server writer row is busy.")
            try:
                admit_core_write(
                    self._connection, record["namespace"], defer_unstarted=defer_unstarted
                )
            except _MaintenanceAdmissionBusy:
                native_busy = admit_core_write is _MAINTENANCE_ADMISSION
                raise
            identity = tuple(
                record[key] for key in ("transaction_id", "nesting", "state", "isolation")
            )
            if (
                any(type(value) is not int for value in identity)
                or identity[0] <= 0
                or identity[1:] != (1, 1, 2)
            ):
                raise TransactionError("SQLServer writer admission has no native evidence.")
            scope.native_identity = identity
            scope.native_context = _native_context(record)
            if scope.native_context is None:
                raise TransactionError("SQLServer writer context has no native evidence.")
            entered = True
            self._write_generation += 1
            self._admission_step = self._native_step()
            yield scope
            self.require_command_success(scope)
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
            if not entered and native_busy:
                self._unstarted_refusal = TransactionAdmissionBusy("Core write admission is busy.")
                raise self._unstarted_refusal from None
            if isinstance(primary, TransactionAdmissionBusy):
                if entered:
                    raise TransactionError("Transaction body failed after admission.") from None
                raise TransactionError(
                    "SQL Server writer refusal has no admission proof."
                ) from None
            raise
        else:
            try:
                from branespace.data_layer.common.transactions.phase import (
                    consume_closed_writer_exit,
                )

                if not consume_closed_writer_exit(self, scope):
                    self._require_native_active(scope)
            except BaseException:
                with suppress(BaseException):
                    self._rollback(require_active=False)
                self._uncertain = True
                scope.outcome = "unknown"
                raise TransactionCommitOutcomeUnknownError(
                    "SQLServer original transaction could not be confirmed before COMMIT."
                ) from None
            scope.outcome = "commit_pending"
            try:
                execute(self._connection, "COMMIT TRANSACTION")
                # The final witness established one original transaction. The
                # owned cursor consumes every native completion before return;
                # acknowledged COMMIT ends it without a second status query.
                if not self._owns_native_transport() and in_transaction(self._connection):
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
            self.observations.clear()

    def _acquire_writer_gate(self, *, nonblocking: bool):
        self._require_live()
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
            with writer_row_timeout(self._connection, wait_for_locks=not nonblocking):
                return row(
                    self._connection,
                    "DECLARE @gate int; BEGIN TRY SELECT @gate=singleton "
                    "FROM core_write_serialization WITH (TABLOCKX,HOLDLOCK) WHERE singleton=1; "
                    "END TRY BEGIN CATCH IF ERROR_NUMBER() NOT IN (1205,1222) THROW; "
                    "SET @gate=-1; END CATCH; "
                    "SELECT @gate AS singleton," + _CONTEXT_SQL + ","
                    "CURRENT_TRANSACTION_ID() AS transaction_id,@@TRANCOUNT AS nesting,"
                    "XACT_STATE() AS state,s.transaction_isolation_level AS isolation "
                    "FROM sys.dm_exec_sessions s WHERE s.session_id=@@SPID AND @gate IS NOT NULL",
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
        self._require_live()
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
        self._require_live()
        original_unproved = False
        if require_active:
            try:
                self._require_owned(self._scope)
                # A doomed transaction can still be rolled back conclusively.
                # Writable state and isolation are admission conditions, not
                # evidence that this native transaction is a different one.
                original = self._scope.native_identity
                current = row(
                    self._connection,
                    "SELECT CURRENT_TRANSACTION_ID() AS transaction_id,@@TRANCOUNT AS nesting",
                )
                original_unproved = (
                    original is None
                    or current is None
                    or type(current["transaction_id"]) is not int
                    or current["transaction_id"] != original[0]
                    or type(current["nesting"]) is not int
                    or current["nesting"] <= 0
                )
            except BaseException:
                original_unproved = True
            if original_unproved:
                self._read_retired = True
                self.observations.invalidate()
        execute(self._connection, "IF @@TRANCOUNT>0 ROLLBACK TRANSACTION")
        # A completed full rollback ends every nested transaction. No callback
        # runs between that acknowledgement and this owner's local settlement.
        if not self._owns_native_transport() and in_transaction(self._connection):
            raise TransactionError("SQLServer rollback did not end the transaction.")
        if original_unproved:
            raise TransactionError("SQLServer original transaction rollback could not be proved.")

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
    def fixed_read_snapshot(self):
        try:
            with self.observed_read_snapshot():
                yield
        except BaseException:
            self._structural_profile_candidate = None
            self._retire_read()
            raise

    def _owns_read_admission(self):
        return (
            type(self) is SQLServerUnitOfWork
            and self._structural_profile_owner is not None
            and self._owns_native_transport()
            and not self._owned_connection._session_locks
            and self._read_exclusion is None
            and "read_snapshot" not in vars(self)
            and vars(type(self)).get("read_snapshot") is _ORIGINAL_READ_SNAPSHOT
        )

    @contextmanager
    def observed_read_snapshot(self):
        """Retain only the mutation profile under explicit maintenance exclusion.

        Personal/schema maintenance uses initialization exclusion; managed
        maintenance and privilege provisioning use the namespace barrier.
        Ordinary writers remain concurrent. Every witness still checks the
        native transaction, principal, DML counter and both lock modes. The
        surrounding observation owner independently confirms current facts.
        Unowned snapshots and ineligible principals never retain this profile.
        Direct administrator changes outside these gates are not contained.
        """
        if self._owns_read_admission():
            with self.read_snapshot():
                yield
            return
        if self._owns_native_transport():
            # Lock acquisition is private adapter work. read_snapshot owns the
            # single native idle check immediately before BEGIN, after locks.
            self._require_idle_local()
        else:
            self._require_idle()
        namespace = self._connection.destination.namespace
        with (
            session_lock(self._connection, namespace, "initialization", shared=True) as schema,
            session_lock(self._connection, namespace, "managed:barrier", shared=True) as barrier,
        ):
            self._read_exclusion = schema.key, barrier.key
            try:
                with self.read_snapshot():
                    state = row(
                        self._connection,
                        "SELECT TOP(1) phase FROM managed_namespace_history ORDER BY revision DESC",
                    )
                    if state is not None and state["phase"] != "ready":
                        raise TransactionScopeError("SQLServer schema maintenance is not settled.")
                    yield
            finally:
                self._read_exclusion = self._read_profile = None

    @contextmanager
    def read_snapshot(self) -> Iterator[None]:
        if self._owns_read_admission():
            from branespace.data_layer.sqlserver.transactions.fixed_reads import observed_snapshot

            with observed_snapshot(self):
                yield
            return
        self._require_idle()
        try:
            execute(self._connection, "SET TRANSACTION ISOLATION LEVEL SNAPSHOT")
            execute(self._connection, "BEGIN TRANSACTION")
        except BaseException:
            # A lost BEGIN reply cannot establish snapshot custody. Do not
            # issue a speculative rollback or let a caller catch this failure
            # and certify the transport as clean from idle local flags alone.
            self._uncertain = True
            self._retire_read()
            raise
        self._reading = True
        self._read_thread = get_ident()
        self.observations.clear()
        primary = None
        try:
            try:
                native = self._native_read_state()
            except BaseException:
                self._retire_read()
                raise
            if native is None:
                self._retire_read()
                raise TransactionScopeError("SQLServer read observation has no native evidence.")
            self._read_token = (object(), native)
            yield
        except BaseException as error:
            primary = error
            raise
        finally:
            try:
                if self._read_token is not None:
                    try:
                        self._require_read_snapshot()
                    except BaseException:
                        if primary is None:
                            raise
                        primary.add_note("SQLServer read observation could not be retained.")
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
                    self._read_token = None
                    self.observations.clear()

    @contextmanager
    def coherent_read(self) -> Iterator[None]:
        """Join only this manager's live snapshot/writer, or open a fresh snapshot."""
        if self._scope is not None:
            self.require_readable(self._connection)
            yield
        elif self._reading:
            self._require_read_snapshot(allow_observed=True)
            yield
        else:
            with self.read_snapshot():
                yield

    def _require_active_local(self, scope: TransactionScope | None) -> None:
        self._require_owned(scope)
        if (
            self._uncertain
            or self._read_retired
            or scope.outcome != "active"
            or self._scope is not scope
        ):
            raise TransactionScopeError("Transaction scope is no longer active.")
        if not self._connection.autocommit:
            raise TransactionScopeError("Transaction scope has no active SQLServer transaction.")

    def require_active(self, scope: TransactionScope | None) -> None:
        """Check local ownership; native failures and escapes invalidate it.

        Only this adapter owns ordinary statement execution. Callback witnesses
        and transaction exit still observe native identity explicitly. Native
        handles outside that custody retain the conservative query path.
        """
        from branespace.data_layer.common.transactions.phase import closed_writer_lifetime_active

        self._require_active_local(scope)
        native = self._owned_connection
        if native is not None:
            native._require_borrower()
            if (
                not native._raw_exposed
                and not native._cursor_failed
                and scope.native_failure_epoch == native._execution_failures
            ):
                return
        elif closed_writer_lifetime_active(self, scope):
            return
        self._require_native_active(scope)

    def _require_native_active(self, scope):
        self._require_active_local(scope)
        try:
            self._require_writer_identity(
                row(
                    self._connection,
                    "SELECT CURRENT_TRANSACTION_ID() AS transaction_id,@@TRANCOUNT AS nesting,"
                    "XACT_STATE() AS state,s.transaction_isolation_level AS isolation,"
                    + _CONTEXT_SQL
                    + " "
                    "FROM sys.dm_exec_sessions s WHERE s.session_id=@@SPID",
                )
            )
            self._accept_native_failure_epoch(scope)
        except BaseException:
            self._uncertain = True
            self._read_retired = True
            self.observations.invalidate()
            raise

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
        self._require_live()
        if connection is not self._connection:
            raise TransactionScopeError("Read snapshot belongs to another connection.")
        if self._scope is not None:
            if self._owned_connection is not None or not require_read_observation(
                self, connection, allow_writer=True
            ):
                self.require_active(self._scope)
        else:
            if not self._reading and not self._read_retired:
                raise TransactionScopeError("An owned SQLServer snapshot is required.")
            self._require_read_snapshot(allow_observed=True)

    def _callback_witness(self):
        self._require_active_local(self._scope)
        value = self._native_step()
        if not self._writer_change_tracking():
            return None
        return value if type(value) is int and value >= 0 else None

    def phase_checkpoint(self, scope):
        """Bind callback DML evidence to the exact live transaction owner."""
        from branespace.data_layer.common.transactions.phase import owned_storage_phase

        phase = owned_storage_phase(self, scope)
        if phase is not None:
            # The phase checks its native owner before taking the mutation
            # witness. No participant runs between delegation and that check.
            return phase.checkpoint(scope)
        self._require_active_local(scope)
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
        self._require_active_local(scope)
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
        self._require_active_local(scope)
        if self._storage_phase is not None:
            self._storage_phase.accept_owned_writes(scope)
        else:
            self.require_active(scope)

    def require_rolled_back(self, scope: TransactionScope | None) -> None:
        self._require_owned(scope)
        if scope.outcome != "rolled_back":
            raise TransactionScopeError("Transaction scope has no confirmed rollback.")

    def _require_owned(self, scope: TransactionScope | None) -> None:
        self._require_live()
        if not isinstance(scope, _SQLServerScope):
            raise TransactionScopeError("Transaction scope is foreign to SQLServer.")
        if scope.manager is not self or scope.connection is not self._connection:
            raise TransactionScopeError("Transaction scope does not belong to this manager.")
        if scope.thread_id != get_ident():
            raise TransactionScopeError("Transaction scope cannot be used from another thread.")


_ORIGINAL_READ_SNAPSHOT = SQLServerUnitOfWork.read_snapshot


def in_transaction(connection: Connection) -> bool:
    """Native transaction nesting on the exact connection; no speculative reconnect."""
    return row(connection, "SELECT @@TRANCOUNT AS nesting,XACT_STATE() AS state")["nesting"] > 0
