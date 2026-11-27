"""Database-serialized Oracle writes and coherent read-only snapshots."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, suppress
from functools import partial
from threading import get_ident

from oracledb import Connection, DatabaseError

from branespace.data_layer.common.transactions import AtomicCommands
from branespace.data_layer.common.transactions.connections import publishes_storage_changes
from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
from branespace.data_layer.common.transactions.observations import TransactionObservations
from branespace.data_layer.common.transactions.phase import (
    StorageObservationPhase,
    require_read_observation,
)
from branespace.data_layer.oracle.database.locks import (
    _MaintenanceAdmissionBusy,
    admit_core_write,
    begin_selected_writer,
    session_lock,
)
from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommitOutcomeUnknownError,
    TransactionError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScope,
    TransactionScopeError,
)

_SERIALIZATION_ROW = row
_MAINTENANCE_ADMISSION = admit_core_write
_SELECTED_WRITER_ENTRY = begin_selected_writer


class _OracleScope(TransactionScope):
    def __init__(self, manager: OracleUnitOfWork) -> None:
        self.manager = manager
        self.connection = manager._connection
        self.thread_id = get_ident()
        self.outcome = "active"
        self.native_transaction_id = None
        self.native_transaction_replaced = False
        self._storage_changed = None


class OracleUnitOfWork(AtomicCommands):
    def __init__(
        self,
        connection: Connection,
        *,
        readonly: bool = False,
        wait_for_locks: bool = True,
        local_changes=None,
    ) -> None:
        if type(readonly) is not bool or type(wait_for_locks) is not bool:
            raise ValueError("Oracle transaction policy is invalid.")
        self._connection = connection
        self._unstarted_refusal = None
        self._local_changes = local_changes
        self._storage_phase = None
        self._read_token = None
        self.observations = TransactionObservations(self._observation_witness)
        self._readonly, self._wait_for_locks = readonly, wait_for_locks
        self._scope: _OracleScope | None = None
        self._reading = False
        self._read_thread: int | None = None
        self._uncertain = False
        self._next_savepoint = 0
        self._write_generation = 0
        self._admission_step = None
        self._observation_retired = False
        self._read_exclusion = self._read_profile = None
        self._structural_profile_candidate = None
        self._writer_structural_candidate = None
        self._visit_native_context = None
        self._phase_read_exit = None
        self._structural_profile_owner = (
            getattr(connection._lease._owner, "_structural_profile_owner", None)
            if type(connection) is LeaseConnection
            else None
        )

    def _native_witness(self, *, begin_read=False):
        """One native RPC binds mutation evidence to its actual transaction."""
        exclusion, expected_context = self._read_exclusion, None
        owner = self._structural_profile_owner
        if owner is not None and type(self._connection) is LeaseConnection:
            expected_context = (
                owner.destination.user,
                owner.destination.namespace,
                owner.destination.user,
            )
            if owner._lifecycle_profile:
                state = owner._preparation.get(self._connection._lease)
                if (
                    state is None
                    or not state["active"]
                    or state["thread"] != get_ident()
                    or state["lease"] is not self._connection._lease
                ):
                    return None
                exclusion = exclusion if exclusion is not None else state["keys"]
        with self._connection.cursor() as cursor:
            identity, step = cursor.var(str, size=128), cursor.var(int)
            bindings = {"identity": identity, "step": step}
            context = tuple(cursor.var(str, size=128) for _ in range(3))
            roles = cursor.var(int)
            bindings.update(zip(("principal", "namespace", "current_user"), context, strict=True))
            bindings["roles"] = roles
            context_sql = (
                ":principal := SYS_CONTEXT('USERENV','SESSION_USER'); "
                ":namespace := SYS_CONTEXT('USERENV','CURRENT_SCHEMA'); "
                ":current_user := SYS_CONTEXT('USERENV','CURRENT_USER'); "
                "SELECT COUNT(*) INTO :roles FROM session_roles; "
            )
            if exclusion is not None:
                bindings.update(schema_lock=exclusion[0], barrier_lock=exclusion[1])
                context_sql += (
                    "IF SYS.DBMS_LOCK.CONVERT(id=>:schema_lock,lockmode=>4,timeout=>0) <> 0 "
                    "OR SYS.DBMS_LOCK.CONVERT(id=>:barrier_lock,lockmode=>4,timeout=>0) <> 0 "
                    "THEN RAISE_APPLICATION_ERROR(-20023,'Visit maintenance custody changed'); END IF; "
                )
            cursor.execute(
                "BEGIN "
                + ("SET TRANSACTION READ ONLY; " if begin_read else "")
                + ":identity := SYS.DBMS_TRANSACTION.LOCAL_TRANSACTION_ID(FALSE); "
                ":step := SYS.DBMS_TRANSACTION.STEP_ID; " + context_sql + "END;",
                bindings,
            )
            identity, step = identity.getvalue(), step.getvalue()
            profile_context = tuple(value.getvalue() for value in context) + (roles.getvalue(),)
        if type(identity) is not str or not identity or type(step) is not int or step < 0:
            return None
        role_count = profile_context[3]
        if (
            any(type(value) is not str or not value for value in profile_context[:3])
            or type(role_count) is not int
            or role_count < 0
            or expected_context is not None
            and profile_context[:3] != expected_context
        ):
            return None
        enabled_roles = (
            tuple(
                value["role"]
                for value in rows(self._connection, "SELECT role FROM session_roles ORDER BY role")
            )
            if role_count
            else ()
        )
        if len(enabled_roles) != role_count or any(
            type(role) is not str or not role for role in enabled_roles
        ):
            return None
        current_context = profile_context[:3] + (enabled_roles,)
        if self._visit_native_context is not None and self._visit_native_context != current_context:
            return None
        self._visit_native_context = current_context
        if self._read_exclusion is not None:
            return identity, step, current_context
        return identity, step

    def _require_structure_revision(self, revision):
        owner = self._structural_profile_owner
        if owner is not None and getattr(owner, "_lifecycle_profile", False):
            owner._require_structure_revision(self._connection, revision)

    def _read_profile_eligible(self):
        from branespace.data_layer.common.transactions.schema_current.maintenance import _head
        from branespace.data_layer.oracle.database.change_tracking import change_tracking_eligible

        owner = self._structural_profile_owner
        if owner is not None and getattr(owner, "_lifecycle_profile", False):
            return owner._physical_profile(self._connection) is True
        if self._read_exclusion is None or owner is None:
            return change_tracking_eligible(self._connection)
        if self._read_profile is not None:
            return self._read_profile
        head = _head(self._connection, "oracle")
        if head["complete"] != 1:
            return False
        key = (owner._revision, owner._history, self._read_token[1][2], tuple(sorted(head.items())))
        self._read_profile = owner._structural_profile == key or change_tracking_eligible(
            self._connection
        )
        if self._read_profile:
            self._structural_profile_candidate = key
        return self._read_profile

    def _writer_change_tracking(self):
        """Fresh structural dependencies; no retained writer authority or clock."""
        from branespace.data_layer.oracle.database.change_tracking import writer_clock_eligible

        self.require_active(self._scope)
        return writer_clock_eligible(self)

    @contextmanager
    def fixed_read_snapshot(self):
        """Closed acquisition under fresh shared Core maintenance exclusion."""
        owner = self._structural_profile_owner
        if owner is None:
            with self.read_snapshot():
                yield
            return
        self._require_idle()
        with (
            session_lock(
                self._connection, owner.destination.namespace, "initialization", shared=True
            ) as schema,
            session_lock(
                self._connection, owner.destination.namespace, "managed:barrier", shared=True
            ) as barrier,
        ):
            self._read_exclusion = schema._key, barrier._key
            try:
                with self.read_snapshot():
                    yield
            except BaseException:
                self._structural_profile_candidate = None
                self._retire_observation()
                raise
            finally:
                self._read_exclusion = self._read_profile = None

    def _retire_observation(self):
        self._observation_retired = True
        self.observations.invalidate()

    def _unmodified_writer_after(self, generation):
        """Native DML evidence survives rollback to a savepoint."""
        self.require_writable(self._connection)
        return (
            self._write_generation == generation + 1
            and type(self._admission_step) is int
            and self._admission_step > 0
            and self._callback_witness()[1] == self._admission_step
        )

    def _require_idle(self) -> None:
        self._unstarted_refusal = None
        if self._observation_retired:
            raise TransactionScopeError("The Oracle observation participant has been retired.")
        if self._uncertain:
            raise TransactionError("Oracle connection has an unresolved transaction outcome.")
        if self._scope is not None or self._reading or self._connection.transaction_in_progress:
            raise TransactionError("Cannot start a nested Oracle transaction.")
        if self._connection.autocommit:
            raise TransactionError("Oracle transaction custody requires autocommit to be disabled.")
        self._visit_native_context = None

    def _observation_witness(self):
        if self._observation_retired:
            raise TransactionScopeError("The Oracle observation participant has been retired.")
        if self._scope is not None:
            return self._scope if self.pristine_writer(self._scope) else None
        if self._reading and self._read_token is not None:
            self._require_read_snapshot()
            return self._read_token[0]
        return None

    def _phase_entry_witness(self, boundary, scope):
        """Lend only the exact native boundary's just-acquired entry check."""
        if (
            type(boundary) is partial
            and not boundary.args
            and boundary.keywords == {"defer_unstarted": True}
        ):
            boundary = boundary.func
        if getattr(boundary, "__self__", None) is not self:
            return NotImplemented
        selected = getattr(boundary, "__func__", None)
        if scope is None and selected is _PHASE_BOUNDARIES[1] and self._reading:
            return self._read_token[0] if self._read_token is not None else NotImplemented
        if scope is self._scope and scope is not None and selected is _PHASE_BOUNDARIES[0]:
            self.require_active(scope)
            tracked = getattr(self, "_prompt_write_interval", None)
            if tracked is not None:
                from branespace.data_layer.common.transactions.observations import (
                    _PromptWriteInterval,
                )

                if (
                    type(tracked) is not _PromptWriteInterval
                    or tracked.transactions is not self
                    or tracked.scope is not scope
                    or tracked.session._connection is not self._connection
                    or tracked.dialect != "oracle"
                    or not tracked.safe
                    or tracked.depth
                ):
                    return NotImplemented
                return tracked.last  # The protected-clock lock may have advanced STEP_ID.
            return scope.native_transaction_id, self._admission_step
        return NotImplemented

    def _seal_phase_read_exit(self, phase):
        """Bind the final native check to the immediate callback-free read exit."""
        if type(phase) is not StorageObservationPhase:
            raise TransactionScopeError("Oracle read exit has no exact admitted phase.")
        phase.require_scope(None)
        if (
            self._phase_read_exit is not None
            or self._read_token is None
            or phase.session.transactions is not self
            or phase._record_checkpoint is not self._read_token[0]
        ):
            raise TransactionScopeError("Oracle read exit has no exact final witness.")
        self._phase_read_exit = phase, self._read_token, get_ident()

    def _consume_phase_read_exit(self):
        receipt, self._phase_read_exit = self._phase_read_exit, None
        if receipt is None:
            return False
        phase, token, thread = receipt
        if (
            not phase._closed
            or self._storage_phase is not None
            or token is not self._read_token
            or phase.session.transactions is not self
            or phase.session._connection is not self._connection
            or thread != get_ident()
            or thread != self._read_thread
            or self._uncertain
            or self._observation_retired
            or not self._reading
            or self._connection.autocommit
            or not self._connection.transaction_in_progress
        ):
            raise TransactionScopeError("Oracle read exit changed its exact checked owner.")
        return True

    def pristine_writer(self, scope: TransactionScope) -> bool:
        """Reuse admission only before any local DML under the serialized writer."""
        self.require_active(scope)
        return self._unmodified_writer_after(self._write_generation - 1)

    def _verify_writer_exit(self, scope, *, closed=False):
        """Certify the original native owner before committing or rolling back."""
        try:
            if closed:
                from branespace.data_layer.common.transactions.phase import (
                    consume_closed_writer_exit,
                )

                receipt = getattr(scope, "_closed_writer_exit", None)
                if consume_closed_writer_exit(self, scope):
                    self._agent_work_exit = receipt.native_witness
                    return
            witness = self._callback_witness()
            if closed:
                self._agent_work_exit = witness
            if witness is None:
                raise TransactionScopeError("Oracle writer identity is unavailable.")
        except BaseException:
            scope.native_transaction_replaced = True
            self._retire_observation()
            raise

    @contextmanager
    def transaction(self, *, defer_unstarted: bool = False) -> Iterator[TransactionScope]:
        if self._readonly:
            raise TransactionScopeError("This Oracle session is read-only.")
        self._require_idle()
        owner = self._structural_profile_owner
        with ExitStack() as admission:
            if owner is not None:
                try:
                    admission.enter_context(
                        owner.writer_admission.turn(
                            wait=self._wait_for_locks and not defer_unstarted,
                        )
                    )
                except TransactionAdmissionBusy as error:
                    self._unstarted_refusal = error
                    raise
            with self._native_transaction(defer_unstarted=defer_unstarted) as scope:
                yield scope

    @publishes_storage_changes
    @contextmanager
    def _native_transaction(self, *, defer_unstarted: bool) -> Iterator[TransactionScope]:
        self._next_savepoint = 0
        scope = _OracleScope(self)
        self._scope = scope
        self.observations.clear()
        entered = False
        body_started = False
        native_busy = False
        try:
            owner = self._structural_profile_owner
            if (
                not defer_unstarted
                and owner is not None
                and owner._lifecycle_profile
                and type(self._connection) is LeaseConnection
                and owner._physical_profile(self._connection) is not None
                and execute is _SNAPSHOT_EXECUTE
                and row is _SERIALIZATION_ROW
                and admit_core_write is _MAINTENANCE_ADMISSION
                and begin_selected_writer is _SELECTED_WRITER_ENTRY
            ):
                begin_selected_writer(
                    self._connection,
                    owner.destination.namespace,
                    wait_for_locks=self._wait_for_locks,
                )
            else:
                execute(self._connection, "SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                # Only the native row/maintenance lock can prove a deferrable
                # refusal. Ordinary transaction failures retain their outcome.
                try:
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
                    admit_core_write(
                        self._connection, record["namespace"], defer_unstarted=defer_unstarted
                    )
                except DatabaseError as error:
                    native_busy = (
                        row is _SERIALIZATION_ROW
                        and admit_core_write is _MAINTENANCE_ADMISSION
                        and bool(error.args)
                        and getattr(error.args[0], "code", None) in (54, 30006)
                    )
                    raise
                except _MaintenanceAdmissionBusy:
                    native_busy = admit_core_write is _MAINTENANCE_ADMISSION
                    raise
            entered = True
            self._write_generation += 1
            witness = self._native_witness()
            if witness is None:
                raise TransactionError("Oracle writer transaction identity is unavailable.")
            scope.native_transaction_id, self._admission_step = witness
            body_started = True
            yield scope
            self.require_command_success(scope)
            if not self._uncertain:
                self._verify_writer_exit(scope, closed=True)
        except BaseException as primary:
            if body_started and not scope.native_transaction_replaced and not self._uncertain:
                with suppress(BaseException):
                    self._verify_writer_exit(scope)
            if scope.native_transaction_replaced:
                with suppress(BaseException):
                    self._rollback(require_active=False)
                self._uncertain = True
                scope.outcome = "unknown"
                raise TransactionRollbackOutcomeUnknownError(
                    "The Oracle writer transaction was replaced outside its owner."
                ) from None
            try:
                self._rollback(require_active=entered)
            except BaseException:
                self._uncertain = True
                scope.outcome = "unknown"
                raise TransactionRollbackOutcomeUnknownError(
                    "Oracle rollback could not be confirmed."
                ) from None
            scope.outcome = "rolled_back"
            if defer_unstarted and not entered and native_busy:
                refusal = TransactionAdmissionBusy("Core write admission is busy.")
                self._unstarted_refusal = refusal
                raise refusal from None
            if entered and isinstance(primary, TransactionAdmissionBusy):
                raise TransactionError("Transaction body failed after admission.") from None
            raise
        else:
            if scope.native_transaction_replaced:
                with suppress(BaseException):
                    self._rollback(require_active=False)
                self._uncertain = True
                scope.outcome = "unknown"
                raise TransactionCommitOutcomeUnknownError(
                    "The Oracle writer transaction was replaced outside its owner."
                ) from None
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
            self.observations.clear()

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
        fixed = (
            type(self) is OracleUnitOfWork
            and type(self._connection) is LeaseConnection
            and getattr(self._structural_profile_owner, "_lifecycle_profile", False)
            and execute is _SNAPSHOT_EXECUTE
            and self._native_witness == _NATIVE_WITNESS.__get__(self)
        )
        if not fixed:
            execute(self._connection, "SET TRANSACTION READ ONLY")
        self._reading = True
        self._read_thread = get_ident()
        self.observations.clear()
        try:
            witness = self._native_witness(begin_read=True) if fixed else self._native_witness()
            if witness is None:
                self._retire_observation()
                raise TransactionScopeError("Oracle read transaction identity is unavailable.")
            self._read_token = object(), witness
            yield
            if not self._consume_phase_read_exit():
                self._require_read_snapshot()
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
                self._read_token = None
                self._phase_read_exit = None
                self.observations.clear()

    @contextmanager
    def coherent_read(self) -> Iterator[None]:
        """Join only this manager's live snapshot/writer, or open a fresh snapshot."""
        if self._scope is not None:
            self.require_active(self._scope)
            yield
        elif self._reading:
            self.require_readable(self._connection)
            yield
        else:
            with self.read_snapshot():
                yield

    def require_active(self, scope: TransactionScope | None) -> None:
        if self._observation_retired:
            raise TransactionScopeError("The Oracle observation participant has been retired.")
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
        if self._observation_retired:
            raise TransactionScopeError("The Oracle observation participant has been retired.")
        if connection is not self._connection:
            raise TransactionScopeError("Read snapshot belongs to another connection.")
        if self._scope is not None:
            self.require_active(self._scope)
        else:
            self._require_read_snapshot(allow_observed=True)

    def _require_read_snapshot(self, *, allow_observed=False):
        # A rejected foreign-thread caller has no custody of this observation.
        # Refuse it before native access without retiring its legitimate owner.
        if self._read_thread is not None and self._read_thread != get_ident():
            raise TransactionScopeError("An owned Oracle snapshot is required.")
        if (
            self._uncertain
            or self._observation_retired
            or not self._reading
            or self._connection.autocommit
            or not self._connection.transaction_in_progress
        ):
            self._retire_observation()
            raise TransactionScopeError("An owned Oracle snapshot is required.")
        try:
            unchanged = self._read_token is not None and (
                allow_observed
                and require_read_observation(self, self._connection)
                or self._native_witness() == self._read_token[1]
            )
        except BaseException:
            self._retire_observation()
            raise
        if not unchanged:
            self._retire_observation()
            raise TransactionScopeError("The Oracle read observation changed.")

    def _callback_witness(self):
        scope = self._scope
        self.require_active(scope)
        try:
            value = self._native_witness()
        except BaseException:
            scope.native_transaction_replaced = True
            self._retire_observation()
            raise
        if value is None or value[0] != scope.native_transaction_id:
            scope.native_transaction_replaced = True
            self._retire_observation()
            raise TransactionScopeError("The Oracle writer transaction was replaced.")
        if self._admission_step is not None:
            scope._storage_changed = (
                bool(scope._storage_changed) or value[1] != self._admission_step
            )
        return value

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
        if not isinstance(scope, _OracleScope):
            raise TransactionScopeError("Transaction scope is foreign to Oracle.")
        if scope.manager is not self or scope.connection is not self._connection:
            raise TransactionScopeError("Transaction scope does not belong to this manager.")
        if scope.thread_id != get_ident():
            raise TransactionScopeError("Transaction scope cannot be used from another thread.")


_NATIVE_WITNESS = OracleUnitOfWork._native_witness
_CALLBACK_WITNESS = OracleUnitOfWork._callback_witness
_WRITER_PROFILE = OracleUnitOfWork._writer_change_tracking
_SNAPSHOT_EXECUTE = execute
_PHASE_BOUNDARIES = OracleUnitOfWork.transaction, OracleUnitOfWork.read_snapshot
