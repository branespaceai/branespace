"""Native query facts and exact projection agreement, without provider execution."""

from contextlib import closing, contextmanager

from branespace.data_layer.mysql.database.event_queries import identity_key, identity_match
from branespace.data_layer.mysql.database.statements import iter_rows, rows
from branespace.data_layer.mysql.substrate.branes import MySQLBraneStore
from branespace.data_layer.mysql.substrate.events import MySQLEventStore, _event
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


class MySQLQueryJournal:
    def __init__(self, connection, transactions):
        self._connection = connection
        self._events = MySQLEventStore(connection, transactions)
        self._branes = MySQLBraneStore(connection, transactions)

    def read(self, operation_id):
        previous = head = first_id = None
        with closing(
            iter_rows(
                self._connection,
                (
                    f"SELECT * FROM events WHERE (event_type=%(event_type)s OR "
                    f"source=%(source)s) AND "
                    f"{identity_match('operation_id', 'identity')}"
                    f" ORDER BY sequence"
                ),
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
            (
                f"WITH heads AS (SELECT payload_json, ROW_NUMBER() OVER (PARTITION BY "
                f"{identity_key('operation_id')}"
                f" ORDER BY sequence DESC) AS ordinal FROM events WHERE "
                f"event_type=%(event_type)s OR source=%(source)s), pending AS (SELECT "
                f"operation_id FROM relevance_query_operations WHERE "
                f"runtime_generation<>%(generation)s AND state IN ('prepared','in_flight') "
                f"UNION SELECT "
                f"{identity_key('operation_id')}"
                f" FROM heads WHERE ordinal=1 AND NOT ((CASE "
                f"(JSON_TYPE(JSON_EXTRACT(payload_json, '$.record.runtime_generation')) "
                f"COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN "
                f"'number' WHEN 'DECIMAL' THEN 'number' ELSE "
                f"LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, "
                f"'$.record.runtime_generation')) COLLATE utf8mb4_0900_bin)) END)='string' "
                f"AND (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                f"'$.record.runtime_generation')) COLLATE utf8mb4_0900_bin) COLLATE "
                f"utf8mb4_0900_bin = %(generation)s) AND (CASE WHEN CHAR_LENGTH(CASE WHEN "
                f"(JSON_TYPE(JSON_EXTRACT(payload_json, '$.record.state')) COLLATE "
                f"utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                f"'$.record.state')) COLLATE utf8mb4_0900_bin) END)<=32 THEN CASE WHEN "
                f"(JSON_TYPE(JSON_EXTRACT(payload_json, '$.record.state')) COLLATE "
                f"utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                f"'$.record.state')) COLLATE utf8mb4_0900_bin) END END) IN "
                f"('prepared','in_flight')) SELECT operation_id FROM pending ORDER BY "
                f"operation_id LIMIT %(row_limit)s"
            ),
            {
                "event_type": QUERY_OPERATION_EVENT,
                "source": QUERY_OPERATION_SOURCE,
                "generation": runtime_generation,
                "row_limit": limit,
            },
        )
        return tuple(record["operation_id"] for record in records)
