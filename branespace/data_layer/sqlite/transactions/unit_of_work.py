from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, suppress
from threading import get_ident
from time import monotonic, sleep

from branespace.data_layer.common.transactions import AtomicCommands
from branespace.data_layer.common.transactions.connections import publishes_storage_changes
from branespace.data_layer.common.transactions.observations import TransactionObservations
from branespace.data_layer.sqlite.transactions.admission import unchanged_contention
from branespace.data_layer.sqlite.transactions.native import (
    _SQLiteRuntimeLease,
    native_sqlite_connection,
)
from branespace.data_layer.sqlite.transactions.write_queue import (
    SQLiteWriterAdmissionTimeout,
    _queued_fixed_writer,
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

# Stop may have to outlive a Shell reload's existing read snapshots. Only probe
# for admission while waiting; release the process writer queue between probes.
_CANCELLATION_ADMISSION_SECONDS = 30.0
_CANCELLATION_PROBE_SECONDS = 0.1


def is_sqlite_unit_of_work(value):
    if type(value) is SQLiteUnitOfWork:
        return True
    from branespace.data_layer.sqlite.transactions.fixed_refresh import _FixedRefreshUnitOfWork

    return type(value) is _FixedRefreshUnitOfWork


class _SQLiteTransactionScope(TransactionScope):
    __slots__ = (
        "_active",
        "_connection",
        "_manager",
        "_outcome",
        "_thread_id",
        "_initial_changes",
        "_initial_schema",
        "_command_depth",
        "_model_start_commit",
    )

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
        self._model_start_commit = False
        self._initial_changes = (
            connection.total_changes
            if type(native_sqlite_connection(connection)) is sqlite3.Connection
            else None
        )
        self._initial_schema = None

    def _finish(self, outcome: str) -> None:
        self._active = False
        self._outcome = outcome
        if outcome == "unknown":
            self._manager._uncertain = True
        elif outcome == "committed":
            self._manager._acknowledged_commit = True


class SQLiteUnitOfWork(AtomicCommands):
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection
        self._uncertain = False
        self._retired = False
        self._acknowledged_commit = False
        self._write_generation = 0
        self._cancellation_writer = False
        self._scope = self._read_token = None
        self._storage_phase = None
        self._phase_guard = None
        self._phase_guard_active = False
        self._phase_guard_thread = None
        self._phase_denials = 0
        self._savepoint_rollbacks = 0
        self._transaction_permit = self._phase_transaction = None
        self._writer_settings = self._writer_timeout = self._writer_timeout_permit = None
        self._writer_setting_changes = 0
        self.observations = TransactionObservations(self._observation_witness)

    def model_start_applied(self, scope):
        self.require_active(scope)
        scope._model_start_commit = True

    def select_cancellation_writer(self):
        """Reserve exclusion before the next cancellation body on this fresh lease."""
        if (
            not self._phase_guard_active
            or self._phase_guard_thread != get_ident()
            or self._retired
            or self._uncertain
            or self._write_generation
            or self._connection.in_transaction
        ):
            raise TransactionScopeError("Cancellation requires an unopened guarded writer.")
        self._cancellation_writer = True

    def _require_structure_revision(self, revision):
        from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner

        if type(self._connection) is _SQLiteRuntimeLease:
            owner = getattr(self._connection._lease._owner, "_physical_profile_owner", None)
            if type(owner) is SQLiteConnectionOwner:
                owner.require_structure_revision(self._connection, revision)

    def _install_phase_guard(self):
        """Restrict a freshly leased, fully configured provider-owned connection.

        The provider opens this connection with cached_statements=0 and alone
        owns this installation seam: SQLite cannot retrieve
        another owner's authorizer. No caller-owned connection uses it, and no cleanup
        restores an earlier callback over a stronger discard guard.
        """
        from branespace.data_layer.sqlite.runtime.schema import runtime_authorizer

        if (
            type(native_sqlite_connection(self._connection)) is not sqlite3.Connection
            or self._connection.in_transaction
            or self._uncertain
            or self._phase_guard is not None
        ):
            raise TransactionScopeError("Phase mutation guard requires a fresh owned connection.")
        self._phase_guard_thread = get_ident()
        writer_settings = (
            self._connection._take_writer_settings()
            if type(self._connection) is _SQLiteRuntimeLease
            else None
        )

        def authorize(*arguments):
            if not self._phase_guard_active or self._phase_guard_thread != get_ident():
                return sqlite3.SQLITE_DENY
            if arguments[0] == sqlite3.SQLITE_SAVEPOINT and arguments[1] == "ROLLBACK":
                # total_changes does not advance when a savepoint restores old rows.
                self._savepoint_rollbacks += 1
            result = runtime_authorizer(*arguments)
            if arguments[0] == sqlite3.SQLITE_PRAGMA and not self._allow_phase_pragma(
                arguments[1], arguments[2]
            ):
                result = sqlite3.SQLITE_DENY
            if arguments[0] == sqlite3.SQLITE_TRANSACTION:
                permitted = arguments[1] == self._transaction_permit
                # Consume before execution/trace callbacks, not after execute.
                self._transaction_permit = None
                if not permitted:
                    result = sqlite3.SQLITE_DENY
            if result == sqlite3.SQLITE_DENY:
                # A callback cannot catch denied DDL and leave its checkpoint
                # unchanged. This counter is independent of SQL savepoints.
                self._phase_denials += 1
            return result

        self._phase_guard_active = True
        try:
            sqlite3.Connection.set_authorizer(native_sqlite_connection(self._connection), authorize)
        except BaseException:
            self._phase_guard_active = False
            raise
        self._phase_guard = object()
        if writer_settings is not None and type(self) is SQLiteUnitOfWork:
            self._writer_settings, self._writer_timeout = writer_settings, writer_settings[1]

    def _allow_phase_pragma(self, first, second):
        if isinstance(first, str) and first.lower() == "busy_timeout" and second is not None:
            self._writer_setting_changes += 1
            if second != self._writer_timeout_permit:
                # Preserve ordinary PRAGMA behavior, but a caller's change loses
                # the owner's settings proof even if subsequently restored.
                self._writer_timeout = None
            self._writer_timeout_permit = None
        return True

    def _set_writer_timeout(self, milliseconds):
        if (
            not self._phase_guard_active
            or self._phase_guard_thread != get_ident()
            or self._writer_settings is None
            or type(milliseconds) is not int
            or not 0 <= milliseconds <= self._writer_settings[1]
        ):
            raise TransactionScopeError("Writer settings lost their original owner.")
        self._connection.require_runtime_profile()
        if milliseconds == self._writer_timeout:
            return
        self._writer_timeout = None
        self._writer_timeout_permit = str(milliseconds)
        before = self._writer_setting_changes
        try:
            self._connection.execute(f"PRAGMA busy_timeout = {milliseconds}").close()
            self._connection.require_runtime_profile()
            if (
                self._writer_timeout_permit is not None
                or self._writer_setting_changes != before + 1
            ):
                raise TransactionScopeError("Writer timeout change was not observed.")
            self._writer_timeout = milliseconds
        finally:
            self._writer_timeout_permit = None

    def _close_phase_guard(self):
        self._phase_guard_active = False

    @property
    def acknowledged_commit(self):
        return self._acknowledged_commit

    def retire(self):
        """Expire logical custody before the unchanged transport can be reused."""
        try:
            clean = (
                not self._uncertain
                and not self._connection.in_transaction
                and self._scope is None
                and self._read_token is None
                and self._storage_phase is None
                and (
                    self._writer_settings is None
                    or self._writer_timeout == self._writer_settings[1]
                )
            )
        except sqlite3.Error, TransactionScopeError:
            clean = False
        self._retired = True
        self._close_phase_guard()
        self.observations.clear()
        return clean

    def _execute_owned_transaction(self, statement):
        """Authorize one exact native boundary on an uncached owned transport."""
        if statement == "BEGIN":
            self._unstarted_refusal = None
        actions = {
            "BEGIN": "BEGIN",
            "BEGIN IMMEDIATE": "BEGIN",
            "BEGIN EXCLUSIVE": "BEGIN",
            "COMMIT": "COMMIT",
            "ROLLBACK": "ROLLBACK",
        }
        if statement not in actions:
            raise TransactionScopeError("Unsupported owner transaction boundary.")
        if self._phase_guard is None:
            return self._connection.execute(statement)
        if (
            self._uncertain
            or not self._phase_guard_active
            or self._phase_guard_thread != get_ident()
            or self._transaction_permit is not None
        ):
            raise TransactionScopeError("The owner transaction boundary is unavailable.")
        self._transaction_permit = actions[statement]
        try:
            try:
                result = self._connection.execute(statement)
            except sqlite3.OperationalError as error:
                if (
                    statement in ("BEGIN IMMEDIATE", "BEGIN EXCLUSIVE")
                    and self._transaction_permit is None
                ):
                    # The authorizer saw this BEGIN. Admission also checks the native state.
                    self._unstarted_refusal = error
                if statement != "COMMIT" or not self._model_commit_still_pending(error):
                    raise
                # A reader refused this COMMIT. SQLite still owns the same active
                # transaction. Give it one more native wait, without rerunning its body.
                self._transaction_permit = "COMMIT"
                result = self._connection.execute(statement)
            if self._transaction_permit is not None:
                # A cached statement must never become an unobserved boundary.
                discard_after_unconfirmed_rollback(self._connection, transactions=self)
                raise TransactionScopeError("The owner transaction boundary was not observed.")
            self._phase_transaction = object() if actions[statement] == "BEGIN" else None
            return result
        finally:
            self._transaction_permit = None

    def _model_commit_still_pending(self, error):
        from branespace.data_layer.sqlite.database.manager import DATABASE_BUSY_TIMEOUT_MS

        return (
            type(error) is sqlite3.OperationalError
            and getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_BUSY
            and self._scope is not None
            and self._scope._model_start_commit
            and self._scope._outcome == "commit_pending"
            and self._transaction_permit is None
            and self._phase_transaction is not None
            and self._writer_timeout == DATABASE_BUSY_TIMEOUT_MS
            and not self._connection.discarded
            and self._connection.in_transaction
        )

    def mutation_witness(self):
        """Use local counters only under the permanent phase DDL restriction."""
        if (
            self._uncertain
            or type(native_sqlite_connection(self._connection)) is not sqlite3.Connection
            or not self._connection.in_transaction
        ):
            return None
        if self._phase_guard is not None:
            if type(self._connection) is _SQLiteRuntimeLease:
                self._connection.require_runtime_profile()
            if (
                not self._phase_guard_active
                or self._phase_guard_thread != get_ident()
                or self._phase_transaction is None
            ):
                return None
            return self._connection.total_changes, (
                self._phase_guard,
                self._phase_denials,
                self._phase_transaction,
                self._savepoint_rollbacks,
            )
        return (
            self._connection.total_changes,
            self._connection.execute("PRAGMA main.schema_version").fetchone()[0],
        )

    def _observation_witness(self):
        # Generic caller-owned connections have no trustworthy transaction ID.
        # Preserve their callbacks and perform fresh reads instead of reuse.
        if self._uncertain or self._phase_guard is None:
            return None
        if type(native_sqlite_connection(self._connection)) is not sqlite3.Connection:
            return None
        if self._scope is not None:
            return self._scope if self.pristine_writer(self._scope) else None
        if self._read_token is not None:
            token, thread_id, changes, schema = self._read_token
            if (
                self._connection.in_transaction
                and thread_id == get_ident()
                and self.mutation_witness() == (changes, schema)
            ):
                return token
        return None

    @contextmanager
    def observed_snapshot(self):
        """A caller-owned snapshot; writes permanently invalidate its observations."""
        if self._scope is not None or self._read_token is not None:
            raise TransactionScopeError("Snapshot observations are already active.")
        if not self._connection.in_transaction:
            raise TransactionScopeError("Snapshot observations require an active transaction.")
        self.observations.clear()
        if (
            type(native_sqlite_connection(self._connection)) is sqlite3.Connection
            and self._phase_guard is not None
        ):
            witness = self.mutation_witness()
            if witness is None:
                raise TransactionScopeError("The participant has no trustworthy write witness.")
            self._read_token = (object(), get_ident(), *witness)
        else:
            self._read_token = (object(), get_ident(), None, None)
        try:
            yield
        finally:
            self._read_token = None
            self.observations.clear()

    @publishes_storage_changes
    @contextmanager
    def transaction(self, *, defer_unstarted: bool = False) -> Iterator[TransactionScope]:
        self._unstarted_refusal = None
        if type(defer_unstarted) is not bool:
            raise TransactionScopeError("Invalid SQLite writer admission option.")
        if self._retired:
            raise TransactionScopeError("The SQLite transaction owner is no longer active.")
        if self._uncertain:
            raise TransactionRollbackOutcomeUnknownError(
                "The transaction participant is retired after uncertainty."
            )
        if self._connection.in_transaction:
            raise TransactionError("Cannot start a nested SQLite transaction.")

        exclusive, self._cancellation_writer = self._cancellation_writer, False
        with ExitStack() as writer:
            deadline = monotonic() + _CANCELLATION_ADMISSION_SECONDS if exclusive else None
            while True:
                try:
                    admission = writer.enter_context(
                        self._begin_writer(
                            defer_unstarted=defer_unstarted or exclusive, exclusive=exclusive
                        )
                    )
                    break
                except sqlite3.OperationalError as error:
                    if deadline is None or self._unstarted_refusal is not error:
                        raise
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise
                    sleep(min(_CANCELLATION_PROBE_SECONDS, remaining))
                    if monotonic() >= deadline:
                        raise
            # No body, COMMIT, rollback, or cleanup failure can re-enter admission.
            yield from self._transaction(admission)

    @contextmanager
    def _begin_writer(self, *, defer_unstarted, exclusive):
        self._unstarted_refusal = None
        native = native_sqlite_connection(self._connection)
        initial_changes = native.total_changes if type(native) is sqlite3.Connection else None
        begin_attempted = False
        admission = None
        with ExitStack() as writer:
            try:
                try:
                    admission = writer.enter_context(
                        self._writer_queue(defer_unstarted=defer_unstarted)
                    )
                    if admission is not None:
                        admission.begin_timeout()
                    begin_attempted = True
                    self._execute_owned_transaction(
                        "BEGIN EXCLUSIVE" if exclusive else "BEGIN IMMEDIATE"
                    )
                except sqlite3.OperationalError as error:
                    if (
                        (
                            error is self._unstarted_refusal
                            or (not begin_attempted and type(error) is SQLiteWriterAdmissionTimeout)
                            or (defer_unstarted and self._phase_guard is None and begin_attempted)
                        )
                        and initial_changes is not None
                        and unchanged_contention(native, error, initial_changes)
                    ):
                        self._unstarted_refusal = error
                    else:
                        self._unstarted_refusal = None
                    raise
                yield admission
            except BaseException as primary_error:
                if admission is not None:
                    try:
                        admission.restore_timeout()
                    except BaseException:
                        self._unstarted_refusal = None
                        # Timeout cleanup cannot replace a BEGIN failure or a
                        # more important unknown commit/rollback outcome.
                        primary_error.add_note(
                            "SQLite busy timeout could not be restored; discard this connection."
                        )
                raise

    def _writer_queue(self, *, defer_unstarted=False):
        if self._writer_settings is not None and self._writer_timeout is not None:
            if self._connection.discarded:
                self._writer_timeout = None
                return queued_writer(self._connection, defer_unstarted=defer_unstarted)
            self._connection.require_runtime_profile()
            filename, timeout = self._writer_settings
            if self._writer_timeout != timeout:
                raise TransactionScopeError("Writer timeout did not settle.")
            return _queued_fixed_writer(
                self._connection,
                filename=filename,
                timeout_ms=timeout,
                set_timeout=self._set_writer_timeout,
                defer_unstarted=defer_unstarted,
            )
        return queued_writer(self._connection, defer_unstarted=defer_unstarted)

    def _transaction(self, admission: _WriterAdmission | None) -> Iterator[TransactionScope]:
        self._write_generation += 1
        scope = _SQLiteTransactionScope(manager=self, connection=self._connection)
        self._scope = scope
        self.observations.clear()
        try:
            if admission is not None:
                # A failure here is a body failure: BEGIN already succeeded,
                # so the existing rollback/outcome machinery must handle it.
                admission.restore_timeout()
            if type(native_sqlite_connection(self._connection)) is sqlite3.Connection:
                witness = self.mutation_witness()
                if witness is None:
                    raise TransactionScopeError("The participant has no trustworthy write witness.")
                scope._initial_schema = witness[1]
            yield scope
            self.require_command_success(scope)
        except BaseException as body_exc:
            if self._uncertain:
                scope._finish("unknown")
                raise TransactionRollbackOutcomeUnknownError(
                    "A savepoint rollback remains unconfirmed."
                ) from None
            try:
                active = self._connection.in_transaction
            except sqlite3.Error, TransactionScopeError:
                scope._finish("unknown")
                raise TransactionRollbackOutcomeUnknownError(
                    "SQLite participant is unavailable; rollback could not be confirmed."
                ) from body_exc
            if not active:
                scope._finish("unknown")
                raise TransactionRollbackOutcomeUnknownError(
                    "SQLite transaction ended before rollback could be dispatched."
                ) from body_exc
            try:
                rollback_active_transaction(self._connection, transactions=self)
            except BaseException as exc:
                scope._finish("unknown")
                raise TransactionRollbackOutcomeUnknownError(
                    "SQLite transaction rollback could not be confirmed after a body failure."
                ) from exc
            scope._finish("rolled_back")
            raise
        else:
            if self._uncertain:
                scope._finish("unknown")
                raise TransactionRollbackOutcomeUnknownError(
                    "A savepoint rollback remains unconfirmed."
                )
            try:
                active = self._connection.in_transaction
            except sqlite3.Error, TransactionScopeError:
                scope._finish("unknown")
                raise TransactionRollbackOutcomeUnknownError(
                    "SQLite participant was discarded before its outcome was confirmed."
                ) from None
            if not active:
                scope._finish("unknown")
                raise TransactionCommitOutcomeUnknownError(
                    "SQLite transaction ended before COMMIT could be dispatched."
                )
            scope._finish("commit_pending")
            try:
                self._execute_owned_transaction("COMMIT")
            except BaseException as exc:
                try:
                    active = self._connection.in_transaction
                except sqlite3.Error, TransactionScopeError:
                    scope._finish("unknown")
                    raise TransactionCommitOutcomeUnknownError(
                        "SQLite COMMIT participant became unavailable."
                    ) from exc
                if active:
                    try:
                        rollback_active_transaction(self._connection, transactions=self)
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
            try:
                active = self._connection.in_transaction
            except sqlite3.Error, TransactionScopeError:
                scope._finish("unknown")
                raise TransactionCommitOutcomeUnknownError(
                    "SQLite COMMIT participant became unavailable."
                ) from None
            if active:
                scope._finish("unknown")
                raise TransactionCommitOutcomeUnknownError(
                    "SQLite COMMIT returned without ending the active transaction."
                )
            scope._finish("committed")
        finally:
            self._scope = None
            self.observations.clear()

    def mark_rollback_uncertain(self, connection):
        """Permanently deny reuse after an unconfirmed owned savepoint rollback."""
        if connection is not self._connection:
            raise TransactionScopeError("Uncertain rollback belongs to another participant.")
        self._uncertain = True
        self.observations.clear()

    def require_active(self, scope: TransactionScope | None) -> None:
        if self._retired:
            raise TransactionScopeError("The SQLite transaction owner is no longer active.")
        if self._uncertain:
            raise TransactionScopeError("The transaction participant has an unconfirmed outcome.")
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

    def pristine_writer(self, scope: TransactionScope) -> bool:
        """Prove no DML since admission, including writes rolled back to a savepoint."""
        self.require_active(scope)
        return type(
            native_sqlite_connection(self._connection)
        ) is sqlite3.Connection and self.mutation_witness() == (
            scope._initial_changes,
            scope._initial_schema,
        )

    def _confirm_dirty_writer_participants(self, session, scope):
        """Revisit a generic writer after DML or a rollback to an earlier savepoint."""
        if self._storage_phase is not None:
            return
        witness = self.mutation_witness() if self._phase_guard else None
        if witness is not None and witness == (scope._initial_changes, scope._initial_schema):
            return
        key = (scope, witness)
        if witness is None or session._checked_writer_state != key:
            session._checked_writer_state = None
            session.require_participants(scope)
            if witness is not None:
                session._checked_writer_state = key

    def phase_checkpoint(self, scope):
        from branespace.data_layer.common.transactions.phase import owned_storage_phase

        phase = owned_storage_phase(self, scope)
        if phase is not None:
            return phase.checkpoint(scope)
        self.require_active(scope)
        if type(native_sqlite_connection(self._connection)) is not sqlite3.Connection:
            raise TransactionScopeError("The participant has no trustworthy write witness.")
        witness = self.mutation_witness()
        if witness is None:
            raise TransactionScopeError("The participant has no trustworthy write witness.")
        return scope, *witness

    def require_phase_unchanged(self, scope, checkpoint):
        from branespace.data_layer.common.transactions.phase import owned_storage_phase

        phase = owned_storage_phase(self, scope)
        if phase is not None:
            phase.require_unchanged(scope, checkpoint)
            return
        self.require_active(scope)
        if checkpoint != self.phase_checkpoint(scope):
            raise TransactionScopeError("A storage participant changed the observed phase.")

    def accept_phase_owned_writes(self, scope):
        """Only the owning event/projection command may acknowledge its known writes."""
        self.require_active(scope)
        if self._storage_phase is not None:
            self._storage_phase.accept_owned_writes(scope)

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


def rollback_active_transaction(connection: sqlite3.Connection, *, transactions=None) -> None:
    if not connection.in_transaction:
        return
    if transactions is None:
        connection.execute("ROLLBACK")
    else:
        if transactions._connection is not connection:
            raise TransactionScopeError("Rollback belongs to another storage participant.")
        transactions._execute_owned_transaction("ROLLBACK")
    if connection.in_transaction:
        raise TransactionError("SQLite ROLLBACK did not end the active transaction.")


def discard_after_unconfirmed_rollback(connection, *, transactions=None):
    """Retire this participant; closing does not certify the rollback outcome."""
    if transactions is not None:
        transactions.mark_rollback_uncertain(connection)
    # The native authorizer also retires connection-only event-port callers if
    # disposal fails. Call the base implementation for native subclasses so an
    # override cannot restore SQL access. No ordinary path resets this guard.
    with suppress(BaseException):
        if isinstance(native_sqlite_connection(connection), sqlite3.Connection):
            sqlite3.Connection.set_authorizer(
                native_sqlite_connection(connection), _deny_discarded_statement
            )
        else:
            connection.set_authorizer(_deny_discarded_statement)
    # Preserve the unconfirmed rollback error even if disposal also fails.
    with suppress(BaseException):
        connection.close()


def _deny_discarded_statement(*_args):
    return sqlite3.SQLITE_DENY
