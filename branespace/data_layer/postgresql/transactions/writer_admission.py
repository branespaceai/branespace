"""Acquire the PostgreSQL maintenance and singleton locks before entering a writer."""

from psycopg import sql
from psycopg.errors import LockNotAvailable

from branespace.kernel.ports.substrate.transactions import TransactionError

# Give the runtime's five-second lock wait its full interval ahead of the
# general statement deadline. Both settings revert on rollback. The writer
# restores the statement deadline before handing control to any caller.
_BEGIN = (
    "BEGIN ISOLATION LEVEL READ COMMITTED; "
    "SELECT CASE WHEN pg_catalog.current_setting('lock_timeout')='5s' "
    "AND pg_catalog.current_setting('statement_timeout')='5s' "
    "THEN pg_catalog.set_config('statement_timeout','6s',true) END AS writer_statement_budget"
)


def begin_writer(connection):
    cursor = connection.execute(_BEGIN, prepare=False)
    try:
        if not cursor.nextset():
            raise TransactionError("Core writer admission settings are unavailable.")
        row = cursor.fetchone()
        if row is None:
            raise TransactionError("Core writer admission settings are unavailable.")
        return row["writer_statement_budget"] is not None
    finally:
        cursor.close()


class WriterLockRefused(Exception):
    """The native writer acquisition was explicitly refused before body entry."""


def _lock_row(connection, statement, *parameters):
    try:
        cursor = connection.execute(statement, *parameters)
    except LockNotAvailable as exc:
        if type(exc) is not LockNotAvailable:
            raise
        raise WriterLockRefused("Core write admission is busy.") from exc
    return cursor.fetchone()


def acquire_writer(connection, namespace_pin, *, defer_unstarted):
    if namespace_pin is None:
        gate = connection.execute(
            "SELECT pg_try_advisory_xact_lock_shared(hashtextextended("
            "'branespace.core-initialization:' || current_schema(), 0)) AS admitted"
        ).fetchone()
        _require_maintenance_admission(gate)
        return _lock_row(
            connection,
            "SELECT singleton,pg_catalog.pg_current_xact_id()::text AS transaction_id "
            "FROM core_write_serialization WHERE singleton = 1 FOR UPDATE"
            + (" NOWAIT" if defer_unstarted else ""),
        )

    # The pinned routine resolves the replaceable table only after taking the
    # maintenance gate. Both locks stay in their existing single round trip.
    statement = sql.SQL("SELECT admitted,singleton,transaction_id FROM {}(%s)").format(
        sql.Identifier(namespace_pin.namespace, "core_admit_refresh_writer")
    )
    row = _lock_row(connection, statement, (namespace_pin.namespace,))
    _require_maintenance_admission(row)
    return row


def _require_maintenance_admission(row):
    if row is not None and row["admitted"] is False:
        raise WriterLockRefused("Core schema maintenance excludes writes.")
    if row is None or row["admitted"] is not True:
        raise TransactionError("Core schema maintenance admission is unavailable.")
