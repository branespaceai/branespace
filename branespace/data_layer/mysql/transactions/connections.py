"""One lazy MySQL runtime owner; every borrower gets a fresh transaction guard."""

from contextlib import contextmanager

import pymysql

from branespace.data_layer.mysql.database.change_tracking import MutationProfile
from branespace.data_layer.mysql.database.connection import (
    SESSION_SQL_MODE,
    open_connection,
    resolve_runtime_binding,
)
from branespace.data_layer.mysql.database.statements import execute
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork, in_transaction
from branespace.data_layer.transactions.connections import ConnectionOwner
from branespace.data_layer.transactions.leased_handles import LeaseConnection
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError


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
        "transaction_isolation = 'REPEATABLE-READ', innodb_lock_wait_timeout = 5, "
        "lock_wait_timeout = 5, max_execution_time = 5000, @branespace_mutation_count = 0",
        (SESSION_SQL_MODE,),
    )


class MySQLRuntimeConnections:
    """Selected-runtime transport custody; constructing it performs no I/O."""

    def __init__(self, destination, *, expected_revision=None, expected_history=None):
        self.destination = destination
        self._revision, self._history = expected_revision, expected_history
        self._owner = ConnectionOwner(
            storage_identity=(getattr(expected_revision, "identity", None)
                              or getattr(expected_history, "identity", None)),
            binding=lambda: resolve_runtime_binding(destination),
            opener=lambda _profile, binding: open_connection(
                destination, runtime_binding=binding, strict_cleanup=True
            ),
        )
        self.fact_retention = self._owner.fact_retention
        self.changes = self._owner.changes
        self._structural_profile_entry = None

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
                        if cleanup_receipt is not None:
                            cleanup_receipt.confirmed = True
                    except BaseException:
                        # Acknowledged command results survive cleanup failure.
                        # Admission/shutdown reports the latched unsafe owner.
                        lease.cleanup_failed()
                        self._structural_profile = None
                else:
                    self._structural_profile = None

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
        with open_connection(destination, cleanup_receipt=cleanup_receipt) as connection:
            transactions = MySQLUnitOfWork(
                connection, readonly=readonly, wait_for_locks=wait_for_locks
            )
            try:
                yield connection, transactions
            finally:
                transactions._retire_observation()
