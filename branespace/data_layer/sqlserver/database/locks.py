"""Database-scoped native locks retained by the exact maintenance session.

Explicit database qualification preserves the original lock scope when native
RESTORE temporarily requires the caller's current database to be master.
"""

from contextlib import contextmanager
from hashlib import sha256
from threading import get_ident

from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
from branespace.data_layer.sqlserver.database.connection import SQLServerConnection
from branespace.data_layer.sqlserver.database.statements import identifier, row
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionError,
)


class _MaintenanceAdmissionBusy(TransactionAdmissionBusy):
    """The native maintenance lock returned an explicit pre-body refusal."""


def _lock_key(namespace, purpose):
    return sha256(("branespace:" + namespace + ":" + purpose).encode()).hexdigest()


def _lock_state(connection, key):
    # The selected database remains the authority scope, even while the same
    # native session temporarily selects master for whole-database restoration.
    return row(
        connection,
        "EXEC "
        + identifier(connection.destination.database)
        + ".sys.sp_executesql N'SELECT @@SPID AS session,@@TRANCOUNT AS depth,"
        "APPLOCK_MODE(''public'',@key,''Session'') AS mode',N'@key nvarchar(255)',@key=%(key)s",
        {"key": key},
    )


def admit_core_write(connection, namespace, *, defer_unstarted):
    """Retain maintenance exclusion until this ordinary writer commits or rolls back."""
    key = _lock_key(namespace, "initialization")
    state = _lock_state(connection, key)
    if state["depth"] < 1:
        raise TransactionError("SQLServer write admission requires its active transaction.")
    if state["mode"] == "Exclusive":
        # Maintenance already owns exclusion across its own publication commits.
        # Do not acquire a second, transaction-owned lock against that same session.
        return
    acquired = row(
        connection,
        "DECLARE @result int; EXEC @result="
        + identifier(connection.destination.database)
        + ".sys.sp_getapplock @Resource=%(key)s,"
        "@LockMode='Shared',@LockOwner='Transaction',@LockTimeout=0,@DbPrincipal='public'; "
        "SELECT @result AS result",
        {"key": key},
    )["result"]
    if acquired in (0, 1):
        return
    error = _MaintenanceAdmissionBusy if acquired in (-1, -3) else TransactionError
    raise error("Core schema maintenance excludes writes.")


class _SessionLock:
    def __init__(self, connection, key, mode, session):
        self.connection, self.key, self.mode, self.session = connection, key, mode, session
        self.thread, self.closed, self.failed = get_ident(), False, False

    def require_held(self):
        if self.closed or self.failed or self.thread != get_ident():
            raise CoreStorageUnavailable("SQL Server exclusion custody is unavailable.")
        try:
            observed = _lock_state(self.connection, self.key)
            if (observed["session"], observed["mode"]) != (self.session, self.mode):
                raise CoreStorageUnavailable("SQL Server session exclusion was lost.")
        except BaseException:
            self.closed = self.failed = True
            raise


@contextmanager
def session_lock(connection, namespace, purpose, *, shared=False):
    if type(shared) is not bool:
        raise CoreStorageUnavailable("SQL Server exclusion mode is invalid.")
    key = _lock_key(namespace, purpose)
    mode = "Shared" if shared else "Exclusive"
    before = _lock_state(connection, key)
    if before["mode"] != "NoLock":
        raise CoreStorageUnavailable("SQL Server exclusion already belongs to this session.")
    acquired = row(
        connection,
        "DECLARE @result int; EXEC @result="
        + identifier(connection.destination.database)
        + ".sys.sp_getapplock @Resource=%(key)s,"
        "@LockMode=%(mode)s,@LockOwner='Session',@LockTimeout=0,@DbPrincipal='public'; "
        "SELECT @result AS result,@@SPID AS session",
        {"key": key, "mode": mode},
    )
    if acquired["result"] not in (0, 1):
        raise CoreStorageUnavailable("SQL Server namespace operation is busy or unavailable.")
    native = (
        connection.native_for_validation() if type(connection) is LeaseConnection else connection
    )
    if type(native) is SQLServerConnection:
        native._session_locks.add(key)
    lease = _SessionLock(connection, key, mode, acquired["session"])
    primary = None
    try:
        yield lease
    except BaseException as error:
        primary = error
        raise
    finally:
        if not lease.closed:
            try:
                lease.require_held()
                released = row(
                    connection,
                    "DECLARE @result int; EXEC @result="
                    + identifier(connection.destination.database)
                    + ".sys.sp_releaseapplock "
                    "@Resource=%(key)s,@LockOwner='Session',@DbPrincipal='public'; SELECT @result AS result",
                    {"key": key},
                )
                lease.closed = True
                if released["result"] != 0:
                    raise CoreStorageUnavailable("SQL Server exclusion release was not confirmed.")
                if type(native) is SQLServerConnection:
                    native._session_locks.remove(key)
            except BaseException:
                lease.closed = lease.failed = True
                if primary is not None:
                    primary.add_note("SQL Server exclusion cleanup could not be confirmed.")
                else:
                    raise
