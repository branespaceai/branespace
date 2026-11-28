"""Exclusive MySQL session locks survive DDL's implicit commits."""

from contextlib import contextmanager
from hashlib import sha256
from threading import get_ident

from pymysql import DatabaseError
from pymysql.constants import ER
from pymysql.cursors import DictCursor

from branespace.data_layer.mysql.database.connection import writer_row_timeout
from branespace.data_layer.mysql.database.statements import row
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionError


class MySQLNamespaceBusy(CoreStorageUnavailable):
    """A different MySQL session holds the requested namespace lock."""


def acquire_writer_row(connection, *, fail_if_busy):
    """Return False only for a native lock refusal from the fixed, read-only lock procedure."""
    with (
        writer_row_timeout(connection, wait_for_locks=not fail_if_busy),
        connection.cursor(DictCursor) as cursor,
    ):
        try:
            cursor.execute("CALL core_acquire_writer(%s)", (fail_if_busy,))
        except DatabaseError as error:
            # 3572 is ER_LOCK_NOWAIT, not defined in PyMySQL's ER constants.
            if error.args and error.args[0] in (ER.LOCK_WAIT_TIMEOUT, ER.LOCK_DEADLOCK, 3572):
                return False
            raise
        if cursor.fetchone() != {"singleton": 1}:
            raise TransactionError("Core write serialization is unavailable.")
        return True


class _SessionLock:
    def __init__(self, connection, key, connection_id):
        self.connection, self.key, self.connection_id = connection, key, connection_id
        self.thread, self.closed = get_ident(), False
        self.failed = False

    def require_held(self):
        if self.closed or self.thread != get_ident():
            raise CoreStorageUnavailable("MySQL session lock custody is unavailable.")
        try:
            facts = row(
                self.connection,
                "SELECT IS_USED_LOCK(%s) AS owner, CONNECTION_ID() AS current",
                (self.key,),
            )
            if facts["owner"] != self.connection_id or facts["current"] != self.connection_id:
                raise CoreStorageUnavailable("MySQL session lock custody was lost.")
        except BaseException:
            self.closed = self.failed = True
            raise


@contextmanager
def session_lock(connection, database, purpose, *, shared=False, wait_for_owner=False):
    # MySQL user locks have no shared mode. The first profile conservatively
    # serializes these short admission intervals. Ordinary contended writer
    # admission can wait once. Custody survives DDL, with no takeover.
    if type(shared) is not bool or type(wait_for_owner) is not bool:
        raise CoreStorageUnavailable("MySQL lock mode is invalid.")
    key = sha256(("branespace:" + database + ":" + purpose).encode()).hexdigest()
    # Recursive acquisition would hide ownership depth. Never reacquire to check
    # custody; absence after a lost lock is failure even if reacquisition could win.
    state = row(connection, "SELECT IS_USED_LOCK(%s) AS owner,CONNECTION_ID() AS current", (key,))
    if state["owner"] == state["current"]:
        raise CoreStorageUnavailable("MySQL namespace operation is already owned.")
    timeout = 2 if wait_for_owner else 0
    facts = row(
        connection, f"SELECT GET_LOCK(%s,{timeout}) AS acquired, CONNECTION_ID() AS current", (key,)
    )
    if facts["acquired"] == 0:
        raise MySQLNamespaceBusy("MySQL namespace operation is busy.")
    if facts["acquired"] != 1:
        raise CoreStorageUnavailable("MySQL namespace lock acquisition is unavailable.")
    lease = _SessionLock(connection, key, facts["current"])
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
                lease.closed = True
                if row(connection, "SELECT RELEASE_LOCK(%s) AS released", (key,))["released"] != 1:
                    raise CoreStorageUnavailable("MySQL session lock release was not confirmed.")
            except BaseException:
                lease.closed = lease.failed = True
                if primary is not None:
                    primary.add_note("MySQL session lock cleanup could not be confirmed.")
                else:
                    raise
