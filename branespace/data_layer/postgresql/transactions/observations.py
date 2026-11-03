"""Native transaction identity, snapshot mode and local mutation evidence.

Pristine-writer reuse requires a DML-only role and zero writes. Callback and
read-snapshot guards compare transaction-local counters, including rolled-back
savepoint writes, and fail closed when native evidence is unavailable.
"""


class NativeTransactionReplaced(RuntimeError):
    """The callback observation no longer identifies its admitted writer."""


def dml_observation(connection):
    return connection.execute(
        """
        SELECT pg_current_snapshot()::text AS snapshot,
               pg_current_xact_id()::text AS transaction_id,
               current_setting('track_counts') = 'on' AS tracking,
               (SELECT COALESCE(SUM(n_tup_ins+n_tup_upd+n_tup_del), 0)::bigint
                FROM pg_stat_xact_all_tables) AS writes,
               NOT has_schema_privilege(current_schema(), 'CREATE')
               AND NOT EXISTS (
                   SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                   WHERE n.nspname=current_schema() AND c.relkind='r'
                     AND has_table_privilege(c.oid, 'TRUNCATE')
               ) AS dml_only
        """
    ).fetchone()


def pristine_dml(row):
    return (
        row is not None
        and type(row["snapshot"]) is str
        and row["tracking"] is True
        and row["dml_only"] is True
        and type(row["writes"]) is int
        and row["writes"] == 0
    )


def callback_dml_observation(connection, *, expected_transaction_id=None):
    """Transaction-local DML witness, including rolled-back savepoint writes.

    The current transaction ID is assigned before its first checkpoint so its
    later assignment cannot masquerade as a write. These counters cover native
    DML under the existing trusted operator boundary, not hostile DDL or DBA
    interference. Runtime admission owns that separate privilege boundary.
    """
    row = connection.execute(
        "SELECT pg_current_xact_id()::text AS transaction_id, "
        "current_setting('track_counts') = 'on' AS tracking, "
        "(SELECT COALESCE(SUM(n_tup_ins+n_tup_upd+n_tup_del),0)::bigint "
        "FROM pg_stat_xact_all_tables) AS writes"
    ).fetchone()
    if expected_transaction_id is not None and (
        row is None or row["transaction_id"] != expected_transaction_id
    ):
        raise NativeTransactionReplaced
    if (
        row is None
        or row["tracking"] is not True
        or type(row["transaction_id"]) is not str
        or type(row["writes"]) is not int
        or row["writes"] < 0
    ):
        return None
    return row["transaction_id"], row["writes"]


def readonly_observation(connection):
    """Bind a read proof to one native snapshot and its unchanged local writes.

    Unlike SHOW, this SELECT establishes a snapshot, after which PostgreSQL
    rejects changes to its read-only mode. Assign the transaction ID before the
    first proof so COMMIT/BEGIN cannot impersonate the original read scope.
    Temporary-table DML is legal in READ ONLY transactions; its counters must
    also remain unchanged, including after a savepoint rollback.
    """
    row = connection.execute(
        "SELECT pg_current_xact_id()::text AS transaction_id, "
        "current_setting('transaction_isolation') AS isolation, "
        "current_setting('transaction_read_only') AS readonly, "
        "current_setting('track_counts') = 'on' AS tracking, "
        "(SELECT COALESCE(SUM(n_tup_ins+n_tup_upd+n_tup_del),0)::bigint "
        "FROM pg_stat_xact_all_tables) AS writes"
    ).fetchone()
    if (
        row is None
        or type(row["transaction_id"]) is not str
        or not row["transaction_id"]
        or row["isolation"] not in ("repeatable read", "serializable")
        or row["readonly"] != "on"
        or row["tracking"] is not True
        or type(row["writes"]) is not int
        or row["writes"] < 0
    ):
        return None
    return tuple(
        row[name] for name in ("transaction_id", "isolation", "readonly", "tracking", "writes")
    )
