"""Canonical, content-free custody for the existing query-operation lifecycle."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.relevance.query_history import (
    QUERY_OPERATION_BRANE as BRANE_TYPE,
)
from branespace.kernel.domain.relevance.query_history import (
    QUERY_OPERATION_EVENT as EVENT_TYPE,
)
from branespace.kernel.domain.relevance.query_history import (
    QUERY_OPERATION_SOURCE as SOURCE,
)
from branespace.kernel.domain.relevance.query_history import (
    invalid_query_history as _invalid,
)
from branespace.kernel.domain.relevance.query_history import (
    query_fact_payload,
    query_record_from_event,
)
from branespace.kernel.domain.relevance.query_history import (
    require_query_transition as _transition,
)
from branespace.kernel.domain.relevance.query_operations import RelevanceQueryOperationRecord
from branespace.kernel.ports.substrate.transactions import TransactionRollbackOutcomeUnknownError


@contextmanager
def query_mutation(connection: sqlite3.Connection) -> Iterator[None]:
    """Join the caller's writer without allowing a caught failure to publish half a fact."""
    if not connection.in_transaction:
        with SQLiteUnitOfWork(connection).transaction():
            yield
        return
    connection.execute("SAVEPOINT relevance_query_mutation")
    try:
        yield
        connection.execute("RELEASE SAVEPOINT relevance_query_mutation")
    except BaseException:
        try:
            connection.execute("ROLLBACK TO SAVEPOINT relevance_query_mutation")
            connection.execute("RELEASE SAVEPOINT relevance_query_mutation")
        except BaseException as exc:
            raise TransactionRollbackOutcomeUnknownError(
                "Query-operation rollback could not be confirmed."
            ) from exc
        raise


class SQLiteQueryJournal:
    def __init__(self, connection: sqlite3.Connection):
        self._connection = connection
        self._events = SQLiteEventStore(connection)
        self._branes = SQLiteBraneStore(connection)

    def read(self, operation_id: str):
        """Read only this operation's chain, in the caller's coherent snapshot."""
        cursor = self._connection.execute(
            """
            SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
            FROM events
            WHERE (event_type = ? OR source = ?)
              AND json_extract(payload_json, '$.operation_id') = ?
            ORDER BY sequence
            """,
            (EVENT_TYPE, SOURCE, operation_id),
        )
        previous, head, first_id = None, None, None
        try:
            for row in cursor:
                event = event_from_row(row)
                record = query_record_from_event(event)
                if record.operation_id != operation_id or event.payload["previous_event_id"] != (
                    None if head is None else head.id
                ):
                    _invalid()
                _transition(previous, record)
                previous, head = record, event
                if first_id is None:
                    first_id = event.id
        finally:
            cursor.close()
        brane = self._branes.get_brane(operation_id)
        if head is None:
            if brane is not None:
                _invalid()
        elif brane is None or brane.brane_type != BRANE_TYPE or brane.source_event_id != first_id:
            _invalid()
        return previous, head

    def require_projection(self, operation_id: str, projection):
        record, _ = self.read(operation_id)
        if record != projection:
            _invalid()
        return record

    def append(self, record: RelevanceQueryOperationRecord, previous):
        retained, head = self.read(record.operation_id)
        if retained != previous:
            _invalid()
        _transition(previous, record)
        event = self._events.append(
            event_type=EVENT_TYPE,
            source=SOURCE,
            actor_id=record.caller_plugin_id,
            payload=query_fact_payload(record, None if head is None else head.id),
        )
        if head is None:
            self._branes.create_brane(
                brane_id=record.operation_id, brane_type=BRANE_TYPE, source_event_id=event.id
            )

    def pending_ids(self, *, runtime_generation: str, limit: int) -> tuple[str, ...]:
        # Include both populations: a missing/divergent projection must not hide
        # canonical pending work, nor may an orphan mutable row acquire custody.
        rows = self._connection.execute(
            """
            WITH heads AS (
                SELECT MAX(sequence) AS sequence FROM events
                WHERE event_type = ? OR source = ?
                GROUP BY json_extract(payload_json, '$.operation_id')
            ), pending AS (
                SELECT operation_id FROM relevance_query_operations
                WHERE runtime_generation != ? AND state IN ('prepared', 'in_flight')
                UNION
                SELECT json_extract(payload_json, '$.operation_id') AS operation_id
                FROM events JOIN heads USING (sequence)
                WHERE json_extract(payload_json, '$.record.runtime_generation') != ?
                  AND json_extract(payload_json, '$.record.state') IN ('prepared', 'in_flight')
            )
            SELECT operation_id FROM pending ORDER BY operation_id LIMIT ?
            """,
            (EVENT_TYPE, SOURCE, runtime_generation, runtime_generation, limit),
        ).fetchall()
        return tuple(row["operation_id"] for row in rows)
