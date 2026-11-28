"""One selected SQL Server runtime owns bounded, explicitly cleaned transports.

Lease-bound cursor scopes participate in reuse. A raw native handle exposure
retires its transport instead of asserting a general SQL Server reset.
ODBC's SQL_ATTR_RESET_CONNECTION is reserved for Driver Manager/driver use; this
adapter does not invoke it or the undocumented sp_reset_connection procedure.
"""

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from threading import get_ident

from pyodbc import Error as NativeError

from branespace.data_layer.common.transactions.connections import ConnectionOwner
from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
from branespace.data_layer.sqlserver.database.connection import (
    SQLServerCleanupReceipt,
    SQLServerConnection,
    SQLServerDestination,
    _configure_session,
    open_connection,
)
from branespace.data_layer.sqlserver.database.statements import row
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


@dataclass(frozen=True, slots=True, repr=False)
class _Binding:
    destination: object
    credential: str = field(repr=False)


class SQLServerRuntimeConnections:
    """Shared below all ordinary facets; authority and history remain per borrow."""

    def __init__(self, destination, *, retain=True, expected_revision=None, expected_history=None):
        if type(retain) is not bool:
            raise ValueError("SQL Server resource retention policy is invalid.")
        self._destination, self._retain = destination, retain
        self._revision, self._history = expected_revision, expected_history
        self._structural_profile = None
        self._clock_profiles = {}
        identity = getattr(expected_revision, "identity", None) or getattr(
            expected_history, "identity", None
        )
        self._owner = ConnectionOwner(
            binding=self._binding,
            opener=self._open,
            writer_root_limit=2,
            storage_identity=identity,
        )
        self.changes = self._owner.changes
        self._owner._physical_profile_owner = self

    def _binding(self):
        credential = self._destination.password()
        if type(credential) is not str or not credential or "\x00" in credential:
            raise ConversationStorageError("SQL Server credential is unavailable.")
        return _Binding(self._destination, credential)

    @contextmanager
    def _open(self, profile, binding):
        from branespace.data_layer.common.transactions.schema_current.maintenance import _head
        from branespace.data_layer.sqlserver.database.change_tracking import (
            change_tracking_eligible,
        )
        from branespace.data_layer.sqlserver.database.locks import session_lock

        destination = replace(binding.destination, password=lambda: binding.credential)
        receipt = SQLServerCleanupReceipt()
        with open_connection(
            destination, strict_cleanup=True, cleanup_receipt=receipt
        ) as connection:
            connection._physical_cleanup_receipt = receipt
            if self._revision is not None:
                with (
                    session_lock(connection, destination.namespace, "initialization", shared=True),
                    session_lock(connection, destination.namespace, "managed:barrier", shared=True),
                ):
                    eligible = change_tracking_eligible(connection)
                    head = _head(connection, "sqlserver")
                    if not eligible or head["complete"] != 1:
                        raise ConversationStorageError(
                            "SQL Server runtime mutation profile is unavailable."
                        )
                self._clock_profiles[id(connection)] = (
                    connection,
                    connection._native_identity,
                    connection._principal,
                    self._revision,
                    self._history,
                    head["revision"],
                )
            try:
                yield connection
            finally:
                self._clock_profiles.pop(id(connection), None)

    def clock_profile(self, connection, *, context=None):
        """Use only this exact opened transport's audited structural profile."""
        if self._revision is None:
            return None
        if type(connection) is not LeaseConnection or connection._lease._owner is not self._owner:
            raise TransactionScopeError(
                "SQL Server mutation profile belongs to another connection."
            )
        native = connection._lease.connection
        entry = self._clock_profiles.get(id(native))
        if (
            connection._lease._transport.structure_generation != self.changes.structure_generation
            or entry is None
            or entry[:5]
            != (native, native._native_identity, native._principal, self._revision, self._history)
        ):
            raise TransactionScopeError(
                "SQL Server mutation profile requires a new physical connection."
            )
        if context is not None and context != (*entry[1][:3], native.destination.namespace):
            raise TransactionScopeError(
                "SQL Server native context differs from its physical audit."
            )
        return True

    def require_structure_revision(self, connection, revision):
        if self.clock_profile(connection) is None:
            return
        native = connection._lease.connection
        if type(revision) is not int or self._clock_profiles[id(native)][5] != revision:
            connection._lease.discard()
            self.changes.invalidate_structure()
            raise TransactionScopeError(
                "SQL Server schema changed after the physical mutation audit."
            )

    @property
    def fact_retention(self):
        return self._owner.fact_retention

    def state(self):
        return self._owner.state()

    def close(self):
        self._structural_profile = None
        self._owner.close()

    @staticmethod
    def _locally_clean(connection):
        return (
            not connection._raw_exposed
            and not connection._cursor_count
            and not connection._cursor_failed
            and not connection._session_locks
            and connection.autocommit
        )

    @staticmethod
    def _require_native_idle(connection):
        destination = connection.destination
        state = row(
            connection,
            # Metadata reads can create an autocommit statement transaction.
            # Capture user transaction state before the metadata SELECT starts.
            "DECLARE @depth int=@@TRANCOUNT,@state int=XACT_STATE();"
            "SELECT @depth AS depth,@state AS state,DB_NAME() AS db,"
            "USER_NAME() AS principal,ORIGINAL_LOGIN() AS login,SCHEMA_NAME() AS namespace,"
            "(@@OPTIONS & 2) AS implicit_transactions,DB_ID() AS database_id,"
            "USER_ID() AS user_id,SUSER_SID() AS login_sid,@@SPID AS session_id",
        )
        if state != {
            "depth": 0,
            "state": 0,
            "db": destination.database,
            "principal": connection._principal,
            "login": destination.user,
            "namespace": destination.namespace,
            "implicit_transactions": 0,
            "database_id": connection._native_identity[0],
            "user_id": connection._native_identity[1],
            "login_sid": connection._native_identity[2],
            "session_id": connection._native_identity[3],
        }:
            raise ConversationStorageError("SQL Server borrower cleanup has no native proof.")

    @classmethod
    def _reset(cls, connection):
        cls._require_native_idle(connection)
        _configure_session(connection)

    @contextmanager
    def borrow(
        self,
        destination,
        *,
        readonly=False,
        confirmation=False,
        nonblocking=False,
        cleanup_receipt=None,
        expected_revision=None,
        expected_history=None,
    ):
        if (
            type(destination) is not SQLServerDestination
            or destination != self._destination
            or destination.password is not self._destination.password
            or self._revision is not None
            and expected_revision != self._revision
            or self._history is not None
            and expected_history != self._history
        ):
            raise ConversationStorageError("SQL Server resource destination differs.")
        if cleanup_receipt is not None:
            cleanup_receipt.confirmed = False
        disposable_clean = False
        with self._owner.lease(
            "readonly" if readonly else "writer",
            readonly=readonly,
            confirmation=confirmation,
            nonblocking=nonblocking,
        ) as lease:
            connection = lease.connection
            if type(connection) is not SQLServerConnection or connection._borrowed:
                raise ConversationStorageError("SQL Server transport ownership is inconsistent.")
            connection._runtime_owned = connection._borrowed = True
            connection._borrow_thread = get_ident()
            connection._raw_exposed = False
            # The retained/opened transport starts in the pool's fixed profile.
            # Only a private read starting at this exact activity can return its
            # acknowledged cleanup directly; arbitrary borrower SQL cannot.
            connection._fixed_read_origin = (
                connection._native_activity,
                connection._execution_failures,
            )
            connection._fixed_read_return = None
            connection._structural_profile_owner = self
            connection._units.clear()
            borrowed = LeaseConnection(
                lease, escape_methods=("cursor",), cursor_context_closes=False
            )
            completed = False
            try:
                yield borrowed
                completed = True
            except NativeError, OSError:
                self._structural_profile = None
                lease.discard()
                raise ConversationStorageError("SQL Server storage is unavailable.") from None
            except BaseException:
                self._structural_profile = None
                lease.discard()
                raise
            finally:
                try:
                    clean = completed and not borrowed.discarded and self._locally_clean(connection)
                    candidates = {
                        unit._structural_profile_candidate
                        for unit in connection._units
                        if unit._structural_profile_candidate is not None
                    }
                    for unit in connection._units:
                        clean = unit.retire() and clean
                    borrowed.retire()
                    fixed_return = connection._fixed_read_return == (
                        connection._native_activity,
                        connection._execution_failures,
                    )
                    connection._fixed_read_return = None
                    if clean and self._retain:
                        if not fixed_return:
                            self._reset(connection)
                        lease.mark_reusable()
                        if len(candidates) == 1:
                            self._structural_profile = candidates.pop()
                        if cleanup_receipt is not None:
                            cleanup_receipt.confirmed = True
                    else:
                        self._structural_profile = None
                        if clean and cleanup_receipt is not None:
                            if not fixed_return:
                                self._require_native_idle(connection)
                            disposable_clean = True
                except BaseException:
                    # Acknowledged commits remain committed. The owner is
                    # fenced; its next admission/close reports failed reset.
                    lease.cleanup_failed()
                    self._structural_profile = None
                finally:
                    connection._structural_profile_owner = None
                    connection._fixed_read_origin = connection._fixed_read_return = None
                    connection._units.clear()
                    connection._borrowed = False
                    connection._borrow_thread = None
        if cleanup_receipt is not None:
            # The strict opener closes this exact transport before the lease
            # returns. A clean disposal is distinct from retaining an idle one.
            if self._owner.state().cleanup_failures:
                cleanup_receipt.confirmed = False
            elif disposable_clean:
                cleanup_receipt.confirmed = connection._physical_cleanup_receipt.confirmed is True


def close_owners(*owners):
    failures = []
    for owner in owners:
        try:
            owner.close()
        except BaseException as error:
            failures.append(error)
    if failures:
        raise BaseExceptionGroup("SQL Server resource closure was not confirmed.", failures)
