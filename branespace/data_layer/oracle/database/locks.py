"""Oracle session locks that survive DDL commits and belong to one live caller."""

from collections import deque
from contextlib import contextmanager
from hashlib import sha256
from threading import Condition, get_ident

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionError,
)


def _lock_id(namespace, purpose):
    return int.from_bytes(
        sha256(("branespace:" + namespace + ":" + purpose).encode()).digest()[:4], "big"
    ) & ((1 << 30) - 1)


class _MaintenanceAdmissionBusy(TransactionAdmissionBusy):
    """The native pre-body maintenance lock refused this writer."""


class _WriterRowBusy(TransactionError):
    """Oracle declined the singleton SELECT before native writer admission."""


class OracleWriterAdmission:
    """Give local writers one turn each at the database's singleton writer row."""

    def __init__(self, *, service_seconds):
        self._service_seconds = service_seconds
        self._condition = Condition()
        self._tickets = deque()

    @contextmanager
    def turn(self, *, wait):
        ticket = object()
        with self._condition:
            if self._tickets and not wait:
                raise TransactionAdmissionBusy("Core write admission is busy.")
            self._tickets.append(ticket)
            try:
                # The bounded physical pool limits the number of tickets. Let
                # earlier writers clear without spending a native call on each waiter.
                if not self._condition.wait_for(
                    lambda: self._tickets[0] is ticket,
                    timeout=self._service_seconds * len(self._tickets),
                ):
                    raise TransactionAdmissionBusy("Core write admission wait expired.")
            except BaseException:
                self._tickets.remove(ticket)
                self._condition.notify_all()
                raise
        try:
            yield
        finally:
            with self._condition:
                self._tickets.popleft()
                self._condition.notify_all()


def _writer_row_block(wait_for_locks):
    wait = "WAIT 5" if wait_for_locks else "NOWAIT"
    return (
        "BEGIN SELECT singleton INTO gate FROM core_write_serialization WHERE singleton=1 "
        f"FOR UPDATE {wait}; EXCEPTION WHEN NO_DATA_FOUND THEN :status := -1; RETURN; "
        "WHEN OTHERS THEN IF SQLCODE IN (-54,-30006) THEN :status := -3; RETURN; END IF; "
        "RAISE; END; "
    )


def _require_writer_row(status):
    if status == -3:
        raise _WriterRowBusy("Core writer row is busy.")
    if status == -1:
        raise TransactionError("Core write serialization is unavailable.")


def lock_writer_namespace(connection, *, wait_for_locks):
    """Return the schema of the locked row to a writer without a selected profile."""
    from branespace.data_layer.oracle.database.connection import writer_row_timeout

    with (
        writer_row_timeout(connection, wait_for_locks=wait_for_locks),
        connection.cursor() as cursor,
    ):
        status, namespace = cursor.var(int), cursor.var(str, size=128)
        cursor.execute(
            "DECLARE gate NUMBER; BEGIN "
            + _writer_row_block(wait_for_locks)
            + ":namespace := SYS_CONTEXT('USERENV','CURRENT_SCHEMA'); :status := 0; END;",
            status=status,
            namespace=namespace,
        )
        result, name = status.getvalue(), namespace.getvalue()
    _require_writer_row(result)
    if result != 0 or not name:
        raise TransactionError("Oracle writer namespace is unavailable.")
    return name


def begin_selected_writer(connection, namespace, *, wait_for_locks):
    """Start the transaction and acquire the writer row and maintenance lock in one call."""
    from branespace.data_layer.oracle.database.connection import writer_row_timeout

    with (
        writer_row_timeout(connection, wait_for_locks=wait_for_locks),
        connection.cursor() as cursor,
    ):
        status = cursor.var(int)
        cursor.execute(
            "DECLARE gate NUMBER; BEGIN SET TRANSACTION ISOLATION LEVEL READ COMMITTED; "
            "IF SYS_CONTEXT('USERENV','CURRENT_SCHEMA') <> :expected THEN :status := -2; RETURN; END IF; "
            + _writer_row_block(wait_for_locks)
            + ":status := SYS.DBMS_LOCK.REQUEST(id=>:key,lockmode=>4,timeout=>0,release_on_commit=>TRUE); END;",
            expected=namespace,
            key=_lock_id(namespace, "initialization"),
            status=status,
        )
        result = status.getvalue()
    _require_writer_row(result)
    if result == -2 or not connection.transaction_in_progress:
        raise TransactionError("Oracle write admission lost its selected namespace or transaction.")
    if result not in {0, 4}:
        raise TransactionError("Core schema maintenance excludes writes.")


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
    error = _MaintenanceAdmissionBusy if status == 1 and defer_unstarted else TransactionError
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
    joined = _preparation_join(connection, namespace, purpose, shared=shared)
    if joined is not None:
        try:
            yield joined
        except BaseException as primary:
            try:
                joined.close()
            except BaseException:
                primary.add_note("Oracle preparation join cleanup is unconfirmed.")
            raise
        else:
            joined.close()
        return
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


class _PreparationJoin:
    """One logical borrower of a selected lease's existing shared custody."""

    def __init__(self, connection, state, key):
        self._connection, self._state, self._key = connection, state, key
        self._closed, self.failed = False, False
        self.require_held()
        state["joined"].add(key)

    def _check(self):
        state = self._state
        self._connection._require_live()
        if (
            self._closed
            or not state["active"]
            or state["thread"] != get_ident()
            or self._connection._lease is not state["lease"]
            or self._connection.native_for_validation() is not state["native"]
        ):
            raise CoreStorageUnavailable("Oracle preparation custody is unavailable.")

    def require_held(self):
        try:
            self._check()
            if _call(self._connection, "convert", self._key, 4) != 0:
                raise CoreStorageUnavailable("Oracle preparation custody was lost.")
        except BaseException:
            self.failed = True
            self._state["lease"].cleanup_failed()
            raise

    def close(self):
        try:
            self._check()
            self._state["joined"].remove(self._key)
            self._closed = True
        except BaseException:
            self.failed = True
            self._state["lease"].cleanup_failed()
            raise


def _preparation_join(connection, namespace, purpose, *, shared):
    from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
    from branespace.data_layer.oracle.database.connection import OracleConnectionOwner

    if (
        type(connection) is not LeaseConnection
        or not shared
        or purpose
        not in {
            "initialization",
            "managed:barrier",
        }
    ):
        return None
    connection._require_live()
    owner = getattr(connection._lease._owner, "_structural_profile_owner", None)
    if type(owner) is not OracleConnectionOwner:
        return None
    state = owner._preparation.get(connection._lease)
    if state is None:
        return None
    key = _lock_id(namespace, purpose)
    if (
        namespace != owner.destination.namespace
        or key not in state["keys"]
        or key in state["joined"]
    ):
        raise CoreStorageUnavailable("Oracle preparation cannot join foreign or nested custody.")
    return _PreparationJoin(connection, state, key)
