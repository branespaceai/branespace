"""Native MySQL transaction custody and non-rollback callback evidence.

Control counters identify transaction boundaries under the admitted runtime
role. A server-generated scope nonce also detects session reset, whose counters
restart. This protects trusted-host ownership mistakes, not hostile arbitrary
SQL deliberately forging session variables. It grants no new database access.
"""

from dataclasses import dataclass
from types import FunctionType
from uuid import UUID

from pymysql import Connection
from pymysql.constants.SERVER_STATUS import SERVER_STATUS_AUTOCOMMIT
from pymysql.cursors import Cursor, DictCursor

from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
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
_NATIVE_IMPLEMENTATIONS = tuple(
    (
        cls,
        tuple(
            (name, getattr(cls, name))
            for name in dir(cls)
            if type(getattr(cls, name)) is FunctionType
        ),
    )
    for cls in (Connection, Cursor, DictCursor)
)


@dataclass(frozen=True)
class NativeObservation:
    identity: tuple
    mutation: tuple
    readonly: bool
    isolation: str
    context: tuple[str, str, str]


class NativeCustodyObservations:
    """One UOW's typed session evidence between acknowledged native calls.

    This stores no database facts, structural admission or liveness proof.
    Raw handles and untracked cursors retain the ordinary fresh observations.
    Enabled roles are excluded because another session may revoke them.
    Commit, rollback and borrower cleanup still require acknowledgement.
    """

    def __init__(self, connection):
        self.clear()
        self._key(connection)

    def clear(self):
        self._retained = None

    @staticmethod
    def _key(connection):
        if type(connection) is not LeaseConnection or any(
            actual is not original
            for actual, original in zip(
                (begin_custody, observe, execute, row, rows),
                _NATIVE_READERS,
                strict=True,
            )
        ):
            return None
        return connection.native_observation_key(
            Connection,
            implementations=_NATIVE_IMPLEMENTATIONS,
            cursor_factories=(Cursor, DictCursor),
            default_cursor_factory="cursorclass",
        )

    def autocommit(self, connection):
        # The installed PyMySQL getter is exactly this local protocol-bit read.
        # Substituted/untracked drivers retain their original callable getter.
        if self._key(connection) is not None:
            return bool(connection.server_status & SERVER_STATUS_AUTOCOMMIT)
        return connection.get_autocommit()

    def _remember(self, connection, value):
        self.clear()
        key = self._key(connection)
        if key is not None and type(value) is NativeObservation and value.context[2] == "NONE":
            self._retained = key, value
        return value

    def begin(self, connection):
        self.clear()
        return self._remember(connection, begin_custody(connection))

    def observe(self, connection):
        key = self._key(connection)
        if key is not None and self._retained is not None and self._retained[0] == key:
            return self._retained[1]
        self.clear()
        return self._remember(connection, observe(connection))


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


_NATIVE_READERS = begin_custody, observe, execute, row, rows
