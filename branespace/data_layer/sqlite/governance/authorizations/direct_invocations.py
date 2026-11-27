"""Direct resource use projected from the existing capability trace family."""

from contextlib import nullcontext

from branespace.data_layer.common.authorization_journal.resource.direct_invocations import (
    DirectResourceInvocationJournal,
    capture_direct_append_implementations,
    replay_direct_resource_invocation,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import (
    is_sqlite_unit_of_work,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE as SOURCE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE as EVENT,
)


class SQLiteDirectResourceInvocationStore(DirectResourceInvocationJournal):
    def __init__(self, connection, *, transactions):
        if not is_sqlite_unit_of_work(transactions) or transactions._connection is not connection:
            raise TypeError("direct_resource_transaction_invalid")
        self._connection = self.connection = connection
        self._transactions = self.transactions = transactions

    def _snapshot(self):
        return (
            nullcontext()
            if self.connection.in_transaction
            else sqlite_read_snapshot(self.connection, transactions=self._transactions)
        )

    def get_if_direct(self, invocation_id):
        with self._snapshot():
            row = self.connection.execute(
                "SELECT 1 FROM events WHERE event_type = ? AND "
                "json_extract(payload_json, '$.invocation_id') = ? AND "
                "json_extract(payload_json, '$.schema_version') = 3 LIMIT 1",
                (EVENT, invocation_id),
            ).fetchone()
            return None if row is None else self.get(invocation_id)

    def get(self, invocation_id):
        with self._snapshot():
            rows = self.connection.execute(
                "SELECT * FROM events WHERE event_type = ? AND "
                "json_extract(payload_json, '$.invocation_id') = ? ORDER BY sequence LIMIT 4",
                (EVENT, invocation_id),
            ).fetchall()
            return replay_direct_resource_invocation(tuple(event_from_row(row) for row in rows))

    def prepare_oauth_fences(self, operation_fields):
        from .resource_use import prepare_resource_fences

        with self._snapshot():
            return prepare_resource_fences(
                self.connection, self.transactions, operation_fields, kind="capability"
            )

    def require_oauth_fence(self, reservation):
        from .resource_use import require_resource_reservation

        with self._snapshot():
            require_resource_reservation(
                self.connection, self.transactions, reservation, kind="capability"
            )

    def _append(self, trace, *, _resource_projection=None):
        return SQLiteEventStore(self.connection).append(
            event_type=EVENT,
            source=SOURCE,
            actor_id=trace["caller_plugin_id"],
            payload=trace,
            _resource_projection=_resource_projection,
        )


_DIRECT_APPEND_IMPLEMENTATIONS = capture_direct_append_implementations(
    globals(),
    SQLiteDirectResourceInvocationStore,
    SQLiteEventStore,
    dialect="sqlite",
)
