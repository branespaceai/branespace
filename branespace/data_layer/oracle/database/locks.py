"""Oracle session locks that survive DDL commits and belong to one live caller."""

from contextlib import contextmanager
from hashlib import sha256
from threading import get_ident

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionError,
)


def _lock_id(namespace, purpose):
    return int.from_bytes(
        sha256(("branespace:" + namespace + ":" + purpose).encode()).digest()[:4], "big"
    ) & ((1 << 30) - 1)


def admit_core_write(connection, namespace, *, defer_unstarted):
    """Exclude native maintenance until this ordinary writer commits or rolls back."""
    if not connection.transaction_in_progress:
        raise TransactionError("Oracle write admission requires its active transaction.")
    with connection.cursor() as cursor:
        result = cursor.var(int)
        cursor.execute(
            "BEGIN :result := SYS.DBMS_LOCK.REQUEST(id=>:key,lockmode=>4,"
            "timeout=>0,release_on_commit=>TRUE); END;",
            result=result,
            key=_lock_id(namespace, "initialization"),
        )
        status = result.getvalue()
    # Already-owned custody is unchanged: in particular the maintenance owner's
    # exclusive session lock must survive its own publication transaction.
    if status in {0, 4}:
        return
    error = TransactionAdmissionBusy if status == 1 and defer_unstarted else TransactionError
    raise error("Core schema maintenance excludes writes.")


def _call(connection, operation, key, mode):
    statements = {
        "request": "BEGIN :result := SYS.DBMS_LOCK.REQUEST(id=>:key,lockmode=>:mode,"
        "timeout=>0,release_on_commit=>FALSE); END;",
        "convert": "BEGIN :result := SYS.DBMS_LOCK.CONVERT(id=>:key,lockmode=>:mode,timeout=>0); END;",
        "release": "BEGIN :result := SYS.DBMS_LOCK.RELEASE(id=>:key); END;",
    }
    with connection.cursor() as cursor:
        result = cursor.var(int)
        bindings = {"result": result, "key": key}
        if operation != "release":
            bindings["mode"] = mode
        cursor.execute(statements[operation], bindings)
        return result.getvalue()


class _SessionLock:
    def __init__(self, connection, key, mode):
        self._connection, self._key, self._mode = connection, key, mode
        self._thread, self._closed = get_ident(), False
        self.failed = False

    def _check(self):
        if self._closed or self._thread != get_ident():
            raise CoreStorageUnavailable("Oracle session lock custody is unavailable.")

    def require_held(self):
        self._check()
        # CONVERT fails if this session does not own the lock. REQUEST would
        # silently reacquire a lost lock and therefore cannot prove custody.
        try:
            if _call(self._connection, "convert", self._key, self._mode) != 0:
                raise CoreStorageUnavailable("Oracle session lock custody was lost.")
        except BaseException:
            self.failed = True
            self._closed = True
            raise

    def close(self):
        self._check()
        self._closed = True
        try:
            if _call(self._connection, "release", self._key, self._mode) != 0:
                raise CoreStorageUnavailable("Oracle session lock release was not confirmed.")
        except BaseException:
            self.failed = True
            raise


@contextmanager
def session_lock(connection, namespace, purpose, *, shared=False):
    # Oracle's user lock number has 30 bits. A collision refuses unrelated
    # availability; it cannot admit two exclusive owners. No allocating routine
    # is used because ALLOCATE_UNIQUE itself commits the caller's transaction.
    key = _lock_id(namespace, purpose)
    mode = 4 if shared else 6
    if _call(connection, "request", key, mode) != 0:
        # In particular, result 4 (already owned) does not create nested custody.
        raise CoreStorageUnavailable("Oracle namespace is already in use.")
    lease = _SessionLock(connection, key, mode)
    try:
        yield lease
    except BaseException as primary:
        try:
            lease.close()
        except BaseException:
            try:
                connection.close()
            except BaseException:
                primary.add_note("Oracle session-lock cleanup could not be confirmed.")
        raise
    else:
        try:
            lease.close()
        except BaseException:
            # Do not leave a still-live lock on a connection that can be reused.
            try:
                connection.close()
            finally:
                raise
