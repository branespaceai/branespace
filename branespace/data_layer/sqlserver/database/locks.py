"""Database-scoped SQL Server application locks held by exact session custody."""

import sys
from contextlib import contextmanager
from hashlib import sha256
from threading import get_ident

from branespace.data_layer.sqlserver.database.statements import row
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionError,
)


def _lock_key(namespace, purpose):
    return sha256(("branespace:" + namespace + ":" + purpose).encode()).hexdigest()


def admit_core_write(connection, namespace, *, defer_unstarted):
    """Retain maintenance exclusion until this ordinary writer commits or rolls back."""
    key = _lock_key(namespace, "initialization")
    state = row(
        connection,
        "SELECT @@TRANCOUNT AS depth,APPLOCK_MODE('public',%(key)s,'Session') AS mode",
        {"key": key},
    )
    if state["depth"] < 1:
        raise TransactionError("SQLServer write admission requires its active transaction.")
    if state["mode"] == "Exclusive":
        # Maintenance already owns exclusion across its own publication commits.
        # Do not acquire a second, transaction-owned lock against that same session.
        return
    acquired = row(
        connection,
        "DECLARE @result int; EXEC @result=sys.sp_getapplock @Resource=%(key)s,"
        "@LockMode='Shared',@LockOwner='Transaction',@LockTimeout=0,@DbPrincipal='public'; "
        "SELECT @result AS result",
        {"key": key},
    )["result"]
    if acquired in (0, 1):
        return
    error = (
        TransactionAdmissionBusy if acquired in (-1, -3) and defer_unstarted else TransactionError
    )
    raise error("Core schema maintenance excludes writes.")


class _SessionLock:
    def __init__(self, connection, key, mode, session):
        self.connection, self.key, self.mode, self.session = connection, key, mode, session
        self.thread, self.closed, self.failed = get_ident(), False, False

    def require_held(self):
        if self.closed or self.failed or self.thread != get_ident():
            raise CoreStorageUnavailable("SQL Server exclusion custody is unavailable.")
        try:
            observed = row(
                self.connection,
                "SELECT @@SPID AS session,APPLOCK_MODE('public',%(key)s,'Session') AS mode",
                {"key": self.key},
            )
            if observed != {"session": self.session, "mode": self.mode}:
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
    before = row(
        connection, "SELECT APPLOCK_MODE('public',%(key)s,'Session') AS mode", {"key": key}
    )
    if before["mode"] != "NoLock":
        raise CoreStorageUnavailable("SQL Server exclusion already belongs to this session.")
    acquired = row(
        connection,
        "DECLARE @result int; EXEC @result=sys.sp_getapplock @Resource=%(key)s,"
        "@LockMode=%(mode)s,@LockOwner='Session',@LockTimeout=0,@DbPrincipal='public'; "
        "SELECT @result AS result,@@SPID AS session",
        {"key": key, "mode": mode},
    )
    if acquired["result"] not in (0, 1):
        raise CoreStorageUnavailable("SQL Server namespace operation is busy or unavailable.")
    lease = _SessionLock(connection, key, mode, acquired["session"])
    try:
        yield lease
    finally:
        primary = sys.exception()
        if not lease.closed:
            try:
                lease.require_held()
                released = row(
                    connection,
                    "DECLARE @result int; EXEC @result=sys.sp_releaseapplock "
                    "@Resource=%(key)s,@LockOwner='Session',@DbPrincipal='public'; SELECT @result AS result",
                    {"key": key},
                )
                lease.closed = True
                if released["result"] != 0:
                    raise CoreStorageUnavailable("SQL Server exclusion release was not confirmed.")
            except BaseException:
                lease.closed = lease.failed = True
                if primary is not None:
                    primary.add_note("SQL Server exclusion cleanup could not be confirmed.")
                else:
                    raise
