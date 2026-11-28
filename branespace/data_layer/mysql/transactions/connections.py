"""One lazy MySQL runtime owner; every borrower gets a fresh transaction guard."""

from contextlib import contextmanager

import pymysql

from branespace.data_layer.common.transactions.connections import ConnectionOwner
from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
from branespace.data_layer.mysql.database.change_tracking import (
    MutationProfile,
    capture_mutation_profile,
)
from branespace.data_layer.mysql.database.connection import (
    INNODB_LOCK_WAIT_SECONDS,
    SESSION_SQL_MODE,
    open_connection,
    resolve_runtime_binding,
)
from branespace.data_layer.mysql.database.statements import execute
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork, in_transaction
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def reset_runtime_connection(connection, destination):
    """Clear server session state, then restore the adapter's admitted baseline.

    PyMySQL has no public reset method. The MySQL 8.4 protocol's command 0x1f
    returns an OK packet and releases locks, variables, temporary tables and
    prepared statements without reconnecting. Its normal command dispatcher
    also drains outstanding result sets. Never use reset to establish a lost
    transaction outcome; callers must establish that before reaching this step.
    """
    connection._execute_command(0x1F, b"")
    connection._read_ok_packet()
    connection.select_db(destination.database)
    connection.set_character_set("utf8mb4", "utf8mb4_0900_bin")
    connection.autocommit(True)
    execute(
        connection,
        "SET SESSION sql_mode = %s, time_zone = '+00:00', "
        "transaction_isolation = 'REPEATABLE-READ', "
        f"innodb_lock_wait_timeout = {INNODB_LOCK_WAIT_SECONDS}, "
        "lock_wait_timeout = 5, max_execution_time = 5000, @branespace_mutation_count = 0",
        (SESSION_SQL_MODE,),
    )


class MySQLRuntimeConnections:
    """Selected-runtime transport custody; constructing it performs no I/O."""

    def __init__(self, destination, *, expected_revision=None, expected_history=None):
        self.destination = destination
        self._revision, self._history = expected_revision, expected_history
        self._clock_profiles = {}
        self._owner = ConnectionOwner(
            storage_identity=(
                getattr(expected_revision, "identity", None)
                or getattr(expected_history, "identity", None)
            ),
            binding=lambda: resolve_runtime_binding(destination),
            opener=self._open,
            writer_root_limit=2,
        )
        self.fact_retention = self._owner.fact_retention
        self.changes = self._owner.changes
        self._owner._physical_profile_owner = self
        self._structural_profile_entry = None

    @contextmanager
    def _open(self, _profile, binding):
        """Audit structure once for this exact selected physical connection."""
        from branespace.data_layer.common.transactions.schema_current.maintenance import _head
        from branespace.data_layer.mysql.database.locks import session_lock

        with open_connection(
            self.destination, runtime_binding=binding, strict_cleanup=True
        ) as native:
            if self._revision is not None:
                with (
                    session_lock(native, self.destination.database, "initialization", shared=True),
                    session_lock(native, self.destination.database, "managed:barrier", shared=True),
                ):
                    head = _head(native, "mysql")
                    # Selection's provenance inspection must remain available
                    # to explicit recovery while an earlier DDL is nonready.
                    # Such a transport cannot supply committed-clock evidence.
                    profile = capture_mutation_profile(native) if head["complete"] == 1 else None
                    if head["complete"] == 1 and type(profile) is not MutationProfile:
                        raise CoreStorageUnavailable(
                            "MySQL runtime mutation profile is unavailable."
                        )
                self._clock_profiles[id(native)] = (
                    native,
                    self._revision,
                    self._history,
                    profile,
                    head["revision"],
                )
            try:
                yield native
            finally:
                self._clock_profiles.pop(id(native), None)

    def clock_profile(self, connection):
        """A physical audit grants no authority and survives only this transport."""
        if self._revision is None:
            return None
        if type(connection) is not LeaseConnection or connection._lease._owner is not self._owner:
            raise TransactionScopeError("MySQL mutation profile belongs to another connection.")
        native = connection._lease.connection
        entry = self._clock_profiles.get(id(native))
        if (
            connection._lease._transport.structure_generation != self.changes.structure_generation
            or entry is None
            or entry[:3] != (native, self._revision, self._history)
        ):
            raise TransactionScopeError(
                "MySQL mutation profile requires a new physical connection."
            )
        return entry[3]

    def require_structure_revision(self, connection, revision):
        if self._revision is None:
            return
        self.clock_profile(connection)
        native = connection._lease.connection
        if type(revision) is not int or self._clock_profiles[id(native)][4] != revision:
            connection._lease.discard()
            self.changes.invalidate_structure()
            raise TransactionScopeError("MySQL schema changed after the physical mutation audit.")

    @property
    def _structural_profile(self):
        """Preserve the readonly key view of the one retained profile entry."""
        entry = self._structural_profile_entry
        return None if entry is None else entry[0]

    @_structural_profile.setter
    def _structural_profile(self, value):
        if value is None:
            self._structural_profile_entry = None
        elif type(value) is tuple and len(value) == 2 and type(value[1]) is MutationProfile:
            self._structural_profile_entry = value
        else:
            entry = self._structural_profile_entry
            profile = entry[1] if entry is not None and entry[0] == value else None
            self._structural_profile_entry = value, profile

    @contextmanager
    def session(
        self, *, readonly=False, confirmation=False, wait_for_locks=True, cleanup_receipt=None
    ):
        if cleanup_receipt is not None:
            cleanup_receipt.confirmed = False
        cleaned = False
        with self._owner.lease(
            (readonly, confirmation),
            readonly=readonly,
            confirmation=confirmation,
            nonblocking=not wait_for_locks,
        ) as lease:
            native = lease.connection
            body_failed = consumer_closed = False

            def close_borrower(_native):
                nonlocal consumer_closed
                consumer_closed = True
                lease.discard()

            connection = LeaseConnection(
                lease, on_close=close_borrower, escape_methods=("connect", "ping")
            )
            transactions = MySQLUnitOfWork(
                connection, readonly=readonly, wait_for_locks=wait_for_locks
            )
            transactions._structural_profile_owner = self
            try:
                yield connection, transactions
            except pymysql.Error:
                body_failed = True
                self._structural_profile = None
                raise ConversationStorageError("MySQL storage is unavailable.") from None
            except BaseException:
                body_failed = True
                self._structural_profile = None
                raise
            finally:
                reusable = not (
                    body_failed
                    or consumer_closed
                    or lease.discarded
                    or transactions._uncertain
                    or transactions._observation_retired
                    or transactions._scope is not None
                    or transactions._reading
                    or in_transaction(native)
                    or not native.get_autocommit()
                )
                transactions._retire_observation()
                try:
                    connection.retire()
                except BaseException:
                    reusable = False
                    lease.cleanup_failed()
                if reusable:
                    try:
                        reset_runtime_connection(native, self.destination)
                        lease.mark_reusable()
                        if transactions._structural_profile_candidate is not None:
                            self._structural_profile = transactions._structural_profile_candidate
                        cleaned = True
                    except BaseException:
                        # Acknowledged command results survive cleanup failure.
                        # Admission/shutdown reports the latched unsafe owner.
                        lease.cleanup_failed()
                        self._structural_profile = None
                else:
                    self._structural_profile = None
        # A reset can still be followed by a failed physical close during
        # lease return (e.g. shutdown or a changed structure generation).
        if cleanup_receipt is not None and cleaned:
            cleanup_receipt.confirmed = self._owner.state().cleanup_failures == 0

    def close(self):
        self._structural_profile = None
        self._owner.close()


@contextmanager
def runtime_session(
    destination,
    *,
    resources=None,
    readonly=False,
    confirmation=False,
    wait_for_locks=True,
    cleanup_receipt=None,
    expected_revision=None,
    expected_history=None,
):
    """Use injected selected resources, or an explicit one-shot utility session."""
    if resources is not None:
        if (
            type(resources) is not MySQLRuntimeConnections
            or resources.destination is not destination
            or resources._revision is not None
            and expected_revision != resources._revision
            or resources._history is not None
            and expected_history != resources._history
        ):
            raise CoreStorageUnavailable("MySQL runtime resources belong to another selection.")
        with resources.session(
            readonly=readonly,
            confirmation=confirmation,
            wait_for_locks=wait_for_locks,
            cleanup_receipt=cleanup_receipt,
        ) as value:
            yield value
    else:
        retired = False
        try:
            with open_connection(destination, cleanup_receipt=cleanup_receipt) as connection:
                transactions = MySQLUnitOfWork(
                    connection, readonly=readonly, wait_for_locks=wait_for_locks
                )
                try:
                    yield connection, transactions
                finally:
                    transactions._retire_observation()
                    retired = True
        finally:
            if cleanup_receipt is not None and not retired:
                cleanup_receipt.confirmed = False
