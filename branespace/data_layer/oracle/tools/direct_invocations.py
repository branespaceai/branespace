"""Native direct-resource journal and coherent canonical history reads."""

from branespace.data_layer.common.authorization_journal.resource.direct_invocations import (
    DirectResourceInvocationJournal,
    capture_direct_append_implementations,
    replay_direct_resource_invocation,
)
from branespace.data_layer.oracle.database.snapshots import authority_snapshot
from branespace.data_layer.oracle.database.statements import row as native_row
from branespace.data_layer.oracle.database.statements import rows as native_rows
from branespace.data_layer.oracle.substrate.events import OracleEventStore, _event
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE as SOURCE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE as EVENT,
)


class OracleDirectResourceInvocationReader:
    def __init__(self, connection, *, transactions):
        if type(transactions) is not OracleUnitOfWork or transactions._connection is not connection:
            raise TypeError("direct_resource_transaction_invalid")
        self._connection = self.connection = connection
        self._transactions = self.transactions = transactions

    def get_if_direct(self, invocation_id):
        with authority_snapshot(self.connection, self.transactions):
            row = native_row(
                self.connection,
                "SELECT 1 FROM events WHERE event_type = :1 AND (JSON_VALUE(payload_json, "
                "'$.invocation_id.stringOnly()' RETURNING VARCHAR2(4000))) = :2 AND JSON_EXISTS(payload_json, "
                "'$?(@.schema_version.type() == \"number\" && @.schema_version == 3)') FETCH FIRST 1 ROWS ONLY",
                (EVENT, invocation_id),
            )
            return None if row is None else self.get(invocation_id)

    def get(self, invocation_id):
        with authority_snapshot(self.connection, self.transactions):
            rows = native_rows(
                self.connection,
                "SELECT * FROM events WHERE event_type = :1 AND (JSON_VALUE(payload_json, "
                "'$.invocation_id.stringOnly()' RETURNING VARCHAR2(4000))) = :2 ORDER BY sequence FETCH FIRST 4"
                " ROWS ONLY",
                (EVENT, invocation_id),
            )
            return replay_direct_resource_invocation(tuple(_event(row) for row in rows))


class OracleDirectResourceInvocationStore(
    DirectResourceInvocationJournal, OracleDirectResourceInvocationReader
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
        return OracleEventStore(self.connection, self.transactions).append(
            event_type=EVENT,
            source=SOURCE,
            actor_id=trace["caller_plugin_id"],
            payload=trace,
            _resource_projection=_resource_projection,
        )


_DIRECT_APPEND_IMPLEMENTATIONS = capture_direct_append_implementations(
    globals(),
    OracleDirectResourceInvocationStore,
    OracleEventStore,
    dialect="oracle",
)
