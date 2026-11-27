"""Native direct-resource journal and coherent canonical history reads."""

from branespace.data_layer.common.authorization_journal.resource.direct_invocations import (
    DirectResourceInvocationJournal,
    capture_direct_append_implementations,
    replay_direct_resource_invocation,
)
from branespace.data_layer.mysql.database.snapshots import authority_snapshot
from branespace.data_layer.mysql.database.statements import row as native_row
from branespace.data_layer.mysql.database.statements import rows as native_rows
from branespace.data_layer.mysql.substrate.events import MySQLEventStore, _event
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE as SOURCE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE as EVENT,
)


class MySQLDirectResourceInvocationReader:
    def __init__(self, connection, *, transactions):
        if type(transactions) is not MySQLUnitOfWork or transactions._connection is not connection:
            raise TypeError("direct_resource_transaction_invalid")
        self._connection = self.connection = connection
        self._transactions = self.transactions = transactions

    def get_if_direct(self, invocation_id):
        with authority_snapshot(self.connection, self.transactions):
            row = native_row(
                self.connection,
                (
                    "SELECT 1 FROM events WHERE event_type = %(1)s AND ((CASE WHEN "
                    "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
                    "'$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
                    "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE "
                    "utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                    "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE "
                    "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_jso"
                    "n, '$.invocation_id')) COLLATE utf8mb4_0900_bin) END END)) = %(2)s "
                    "AND ((CASE (JSON_TYPE(JSON_EXTRACT(payload_json, '$.schema_version')) "
                    "COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' "
                    "THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE "
                    "LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, '$.schema_version')) "
                    "COLLATE utf8mb4_0900_bin)) END)='number' AND "
                    "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.schema_version')) COLLATE "
                    "utf8mb4_0900_bin) IN ('INTEGER','DOUBLE','DECIMAL') AND "
                    "JSON_EXTRACT(payload_json, '$.schema_version')=3) LIMIT 1"
                ),
                (EVENT, invocation_id),
            )
            return None if row is None else self.get(invocation_id)

    def get(self, invocation_id):
        with authority_snapshot(self.connection, self.transactions):
            rows = native_rows(
                self.connection,
                (
                    "SELECT * FROM events WHERE event_type = %(1)s AND ((CASE WHEN "
                    "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
                    "'$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
                    "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE "
                    "utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                    "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE "
                    "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_jso"
                    "n, '$.invocation_id')) COLLATE utf8mb4_0900_bin) END END)) = %(2)s "
                    "ORDER BY sequence LIMIT 4"
                ),
                (EVENT, invocation_id),
            )
            return replay_direct_resource_invocation(tuple(_event(row) for row in rows))


class MySQLDirectResourceInvocationStore(
    DirectResourceInvocationJournal, MySQLDirectResourceInvocationReader
):
    def prepare_oauth_fences(self, operation_fields):
        from .authorization_resources import prepare_resource_fences

        return prepare_resource_fences(
            self.connection, self.transactions, operation_fields, kind="capability"
        )

    def require_oauth_fence(self, reservation):
        from .authorization_resources import require_resource_reservation

        require_resource_reservation(
            self.connection, self.transactions, reservation, kind="capability"
        )

    def _append(self, trace, *, _resource_projection=None):
        return MySQLEventStore(self.connection, self.transactions).append(
            event_type=EVENT,
            source=SOURCE,
            actor_id=trace["caller_plugin_id"],
            payload=trace,
            _resource_projection=_resource_projection,
        )


_DIRECT_APPEND_IMPLEMENTATIONS = capture_direct_append_implementations(
    globals(),
    MySQLDirectResourceInvocationStore,
    MySQLEventStore,
    dialect="mysql",
)
