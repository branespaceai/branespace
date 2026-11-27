"""Native direct-resource journal and coherent canonical history reads."""

from branespace.data_layer.common.authorization_journal.resource.direct_invocations import (
    DirectResourceInvocationJournal,
    capture_direct_append_implementations,
    replay_direct_resource_invocation,
)
from branespace.data_layer.postgresql.governance.composition.reads import authority_snapshot
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore, _event
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE as SOURCE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE as EVENT,
)


class PostgreSQLDirectResourceInvocationReader:
    def __init__(self, connection, *, transactions):
        if (
            type(transactions) is not PostgreSQLUnitOfWork
            or transactions._connection is not connection
        ):
            raise TypeError("direct_resource_transaction_invalid")
        self._connection = self.connection = connection
        self._transactions = self.transactions = transactions

    def get_if_direct(self, invocation_id):
        with authority_snapshot(self.connection, self.transactions):
            row = self.connection.execute(
                "SELECT 1 FROM events WHERE event_type = %s AND "
                "(payload_json::jsonb->>'invocation_id') COLLATE \"C\" = %s AND "
                "payload_json::jsonb->'schema_version' = '3'::jsonb LIMIT 1",
                (EVENT, invocation_id),
            ).fetchone()
            return None if row is None else self.get(invocation_id)

    def get(self, invocation_id):
        with authority_snapshot(self.connection, self.transactions):
            rows = self.connection.execute(
                "SELECT * FROM events WHERE event_type = %s AND "
                "(payload_json::jsonb->>'invocation_id') COLLATE \"C\" = %s "
                "ORDER BY sequence LIMIT 4",
                (EVENT, invocation_id),
            ).fetchall()
            return replay_direct_resource_invocation(tuple(_event(row) for row in rows))


class PostgreSQLDirectResourceInvocationStore(
    DirectResourceInvocationJournal, PostgreSQLDirectResourceInvocationReader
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
        return PostgreSQLEventStore(self.connection, self.transactions).append(
            event_type=EVENT,
            source=SOURCE,
            actor_id=trace["caller_plugin_id"],
            payload=trace,
            _resource_projection=_resource_projection,
        )


_DIRECT_APPEND_IMPLEMENTATIONS = capture_direct_append_implementations(
    globals(),
    PostgreSQLDirectResourceInvocationStore,
    PostgreSQLEventStore,
    dialect="postgresql",
)
