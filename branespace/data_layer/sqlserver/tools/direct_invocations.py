"""Native direct-resource journal and coherent canonical history reads."""

from branespace.data_layer.common.authorization_journal.resource.direct_invocations import (
    DirectResourceInvocationJournal,
    capture_direct_append_implementations,
    replay_direct_resource_invocation,
)
from branespace.data_layer.sqlserver.database.snapshots import authority_snapshot
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.database.statements import rows as native_rows
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore, _event
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE as SOURCE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE as EVENT,
)


class SQLServerDirectResourceInvocationReader:
    def __init__(self, connection, *, transactions):
        if (
            type(transactions) is not SQLServerUnitOfWork
            or transactions._connection is not connection
        ):
            raise TypeError("direct_resource_transaction_invalid")
        self._connection = self.connection = connection
        self._transactions = self.transactions = transactions

    def get_if_direct(self, invocation_id):
        with authority_snapshot(self.connection, self.transactions):
            row = native_row(
                self.connection,
                (
                    "SELECT TOP (1) 1 FROM events WHERE event_type = %(1)s AND (CASE WHEN "
                    "(LEN((([__core__].core_json_scalar(payload_json,N'$',N'invocation_id',N'1'"
                    ") COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=4000 THEN "
                    "([__core__].core_json_scalar(payload_json,N'$',N'invocation_id',N'1') "
                    "COLLATE Latin1_General_100_BIN2_UTF8) END) = %(2)s AND ((CASE "
                    "[__core__].core_json_type(payload_json,N'$',N'schema_version') WHEN 0 "
                    "THEN 'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN "
                    "'boolean' WHEN 4 THEN 'array' WHEN 5 THEN 'object' END)='number' AND "
                    "TRY_CONVERT(decimal(38,10),([__core__].core_json_scalar(payload_json,N'$',"
                    "N'schema_version',N'2') COLLATE Latin1_General_100_BIN2_UTF8))=3) "
                ),
                (EVENT, invocation_id),
            )
            return None if row is None else self.get(invocation_id)

    def get(self, invocation_id):
        with authority_snapshot(self.connection, self.transactions):
            rows = native_rows(
                self.connection,
                (
                    "SELECT * FROM events WHERE event_type = %(1)s AND (CASE WHEN "
                    "(LEN((([__core__].core_json_scalar(payload_json,N'$',N'invocation_id',N'1'"
                    ") COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=4000 THEN "
                    "([__core__].core_json_scalar(payload_json,N'$',N'invocation_id',N'1') "
                    "COLLATE Latin1_General_100_BIN2_UTF8) END) = %(2)s ORDER BY sequence "
                    "OFFSET 0 ROWS FETCH NEXT 4 ROWS ONLY"
                ),
                (EVENT, invocation_id),
            )
            return replay_direct_resource_invocation(tuple(_event(row) for row in rows))


class SQLServerDirectResourceInvocationStore(
    DirectResourceInvocationJournal, SQLServerDirectResourceInvocationReader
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
        return SQLServerEventStore(self.connection, self.transactions).append(
            event_type=EVENT,
            source=SOURCE,
            actor_id=trace["caller_plugin_id"],
            payload=trace,
            _resource_projection=_resource_projection,
        )


_DIRECT_APPEND_IMPLEMENTATIONS = capture_direct_append_implementations(
    globals(),
    SQLServerDirectResourceInvocationStore,
    SQLServerEventStore,
    dialect="sqlserver",
)
