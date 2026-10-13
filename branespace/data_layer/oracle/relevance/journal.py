"""Native query facts and exact projection agreement, without provider execution."""

from contextlib import closing, contextmanager

from branespace.data_layer.oracle.database.event_queries import identity_key, identity_match
from branespace.data_layer.oracle.database.statements import iter_rows, rows
from branespace.data_layer.oracle.substrate.branes import OracleBraneStore
from branespace.data_layer.oracle.substrate.events import OracleEventStore, _event
from branespace.kernel.domain.relevance.query_history import (
    QUERY_OPERATION_BRANE,
    QUERY_OPERATION_EVENT,
    QUERY_OPERATION_SOURCE,
    invalid_query_history,
    query_fact_payload,
    query_record_from_event,
    require_query_transition,
)


@contextmanager
def query_mutation(connection, transactions):
    transactions.require_writable(connection)
    with transactions.savepoint():
        yield


class OracleQueryJournal:
    def __init__(self, connection, transactions):
        self._connection = connection
        self._events = OracleEventStore(connection, transactions)
        self._branes = OracleBraneStore(connection, transactions)

    def read(self, operation_id):
        previous = head = first_id = None
        with closing(
            iter_rows(
                self._connection,
                "SELECT * FROM events WHERE (event_type=:event_type OR source=:source) AND "
                + identity_match("operation_id", "identity")
                + " ORDER BY sequence",
                {
                    "event_type": QUERY_OPERATION_EVENT,
                    "source": QUERY_OPERATION_SOURCE,
                    "identity": operation_id,
                },
            )
        ) as cursor:
            for row in cursor:
                event = _event(row)
                record = query_record_from_event(event)
                if record.operation_id != operation_id or event.payload["previous_event_id"] != (
                    None if head is None else head.id
                ):
                    invalid_query_history()
                require_query_transition(previous, record)
                previous, head = (record, event)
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
        return (previous, head)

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
        records = rows(
            self._connection,
            "WITH heads AS (SELECT payload_json, ROW_NUMBER() OVER (PARTITION BY "
            + identity_key("operation_id")
            + " ORDER BY sequence DESC) AS ordinal FROM events WHERE event_type=:event_type OR "
            "source=:source), pending AS (SELECT operation_id FROM relevance_query_operations WHERE "
            "runtime_generation<>:generation AND state IN ('prepared','in_flight') UNION SELECT "
            + identity_key("operation_id")
            + " FROM heads WHERE ordinal=1 AND NOT JSON_EXISTS(payload_json, "
            '\'$?(@.record.runtime_generation.type() == "string" && @.record.runtime_generation == '
            '$generation)\' PASSING :generation AS "generation") AND JSON_VALUE(payload_json, '
            "'$.record.state.stringOnly()' RETURNING VARCHAR2(32) NULL ON ERROR) IN "
            "('prepared','in_flight')) SELECT operation_id FROM pending ORDER BY operation_id NULLS FIRST "
            "FETCH FIRST :row_limit ROWS ONLY",
            {
                "event_type": QUERY_OPERATION_EVENT,
                "source": QUERY_OPERATION_SOURCE,
                "generation": runtime_generation,
                "row_limit": limit,
            },
        )
        return tuple(record["operation_id"] for record in records)
