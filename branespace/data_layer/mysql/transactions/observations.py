"""Native MySQL transaction custody and non-rollback callback evidence.

Control counters identify transaction boundaries under the admitted runtime
role. A server-generated scope nonce also detects session reset, whose counters
restart. This protects trusted-host ownership mistakes, not hostile arbitrary
SQL deliberately forging session variables. It grants no new database access.
"""

from dataclasses import dataclass
from uuid import UUID

from branespace.data_layer.mysql.database.statements import execute, row, rows

# MySQL's native protocol flag; PyMySQL does not currently name this bit.
_IN_TRANS_READONLY = 8192
_BOUNDARIES = (
    "Com_begin",
    "Com_commit",
    "Com_rollback",
    "Com_reset",
    "Com_flush",
    "Com_xa_start",
    "Com_xa_end",
    "Com_xa_prepare",
    "Com_xa_commit",
    "Com_xa_rollback",
    "Com_lock_tables",
    "Com_unlock_tables",
)
_MUTATIONS = (
    # SET runs inside Core mutation triggers too: it is mutation evidence,
    # not a native transaction-boundary counter.
    "Com_set_option",
    # Restoring the original context must not hide an intervening USE or role
    # change. These counters survive a savepoint rollback, like DML counters.
    "Com_change_db",
    "Com_set_role",
    "Com_insert",
    "Com_insert_select",
    "Com_update",
    "Com_update_multi",
    "Com_delete",
    "Com_delete_multi",
    "Com_replace",
    "Com_replace_select",
    "Com_load",
)


@dataclass(frozen=True)
class NativeObservation:
    identity: tuple
    mutation: tuple
    readonly: bool
    isolation: str
    context: tuple[str, str, str]


def begin_custody(connection):
    """A session reset cannot reproduce this scope's database-generated nonce."""
    execute(connection, "SET @branespace_transaction_custody = UUID()")
    return observe(connection)


def observe(connection):
    record = row(
        connection,
        "SELECT CONNECTION_ID() AS connection_id, "
        "@branespace_transaction_custody AS custody, "
        "@branespace_mutation_count AS mutations, "
        "@@session.transaction_isolation AS isolation_level, "
        "DATABASE() AS database_name,CURRENT_USER() AS principal,CURRENT_ROLE() AS roles",
    )
    names = _BOUNDARIES + _MUTATIONS
    counters = {
        item["Variable_name"]: item["Value"]
        for item in rows(
            connection,
            "SHOW SESSION STATUS WHERE Variable_name IN (" + ",".join("%s" for _ in names) + ")",
            names,
        )
    }
    if (
        record is None
        or type(record["connection_id"]) is not int
        or record["connection_id"] <= 0
        or type(record["custody"]) is not str
        or type(record["mutations"]) is not int
        or record["mutations"] < 0
        or type(record["isolation_level"]) is not str
        or any(
            type(record[name]) is not str or not record[name]
            for name in ("database_name", "principal", "roles")
        )
        or set(counters) != set(names)
        or any(
            type(value) is not str or not value.isascii() or not value.isdecimal()
            for value in counters.values()
        )
        or not connection.get_autocommit()
        or not connection.server_status & 1
    ):
        return None
    try:
        UUID(record["custody"])
    except ValueError:
        return None
    return NativeObservation(
        identity=(
            record["connection_id"],
            record["custody"],
            tuple(int(counters[name]) for name in _BOUNDARIES),
        ),
        mutation=(record["mutations"], tuple(int(counters[name]) for name in _MUTATIONS)),
        readonly=bool(connection.server_status & _IN_TRANS_READONLY),
        isolation=record["isolation_level"],
        context=(record["database_name"], record["principal"], record["roles"]),
    )
