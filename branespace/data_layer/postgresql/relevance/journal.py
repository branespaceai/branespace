"""Native query facts and exact projection agreement, without provider execution."""

from contextlib import contextmanager

from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore, _event
from branespace.data_layer.postgresql.substrate.graph import PostgreSQLBraneStore
from branespace.kernel.domain.relevance.query_history import (
    QUERY_OPERATION_BRANE,
    QUERY_OPERATION_EVENT,
    QUERY_OPERATION_SOURCE,
    invalid_query_history,
    query_fact_payload,
    query_record_from_event,
    require_query_transition,
)
from branespace.kernel.ports.substrate.transactions import TransactionRollbackOutcomeUnknownError


@contextmanager
def query_mutation(connection, transactions):
    transactions.require_writable(connection)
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
                "Native query-operation rollback could not be confirmed."
            ) from exc
        raise


class PostgreSQLQueryJournal:
    def __init__(self, connection, transactions):
        self._connection = connection
        self._events = PostgreSQLEventStore(connection, transactions)
        self._branes = PostgreSQLBraneStore(connection, transactions)

    def read(self, operation_id):
        previous = head = first_id = None
        with self._connection.execute(
            "SELECT * FROM events WHERE (event_type=%s OR source=%s) "
            "AND payload_json::jsonb->>'operation_id' COLLATE \"C\"=%s ORDER BY sequence",
            (QUERY_OPERATION_EVENT, QUERY_OPERATION_SOURCE, operation_id),
        ) as cursor:
            for row in cursor:
                event = _event(row)
                record = query_record_from_event(event)
                if record.operation_id != operation_id or event.payload["previous_event_id"] != (
                    None if head is None else head.id
                ):
                    invalid_query_history()
                require_query_transition(previous, record)
                previous, head = record, event
                if first_id is None:
                    first_id = event.id
        brane = self._branes.get_brane(operation_id)
        if head is None:
            if brane is not None:
                invalid_query_history()
        elif (
            brane is None
            or brane.brane_type != QUERY_OPERATION_BRANE
            or brane.source_event_id != first_id
        ):
            invalid_query_history()
        return previous, head

    def require_projection(self, operation_id, projection):
        record, _ = self.read(operation_id)
        if record != projection:
            invalid_query_history()
        return record

    def append(self, record, previous):
        retained, head = self.read(record.operation_id)
        if retained != previous:
            invalid_query_history()
        require_query_transition(previous, record)
        event = self._events.append(
            event_type=QUERY_OPERATION_EVENT,
            source=QUERY_OPERATION_SOURCE,
            actor_id=record.caller_plugin_id,
            payload=query_fact_payload(record, None if head is None else head.id),
        )
        if head is None:
            self._branes.create_brane(
                brane_id=record.operation_id,
                brane_type=QUERY_OPERATION_BRANE,
                source_event_id=event.id,
            )

    def pending_ids(self, *, runtime_generation, limit):
        rows = self._connection.execute(
            """
            WITH heads AS (
                SELECT DISTINCT ON (payload_json::jsonb->>'operation_id' COLLATE "C")
                       payload_json::jsonb AS payload
                FROM events WHERE event_type=%s OR source=%s
                ORDER BY payload_json::jsonb->>'operation_id' COLLATE "C", sequence DESC
            ), pending AS (
                SELECT operation_id FROM relevance_query_operations
                WHERE runtime_generation <> %s AND state IN ('prepared', 'in_flight')
                UNION
                SELECT payload->>'operation_id' COLLATE "C" FROM heads
                WHERE payload->'record'->>'runtime_generation' <> %s
                  AND payload->'record'->>'state' IN ('prepared', 'in_flight')
            )
            SELECT operation_id FROM pending ORDER BY operation_id COLLATE "C" LIMIT %s
            """,
            (
                QUERY_OPERATION_EVENT,
                QUERY_OPERATION_SOURCE,
                runtime_generation,
                runtime_generation,
                limit,
            ),
        ).fetchall()
        return tuple(row["operation_id"] for row in rows)
