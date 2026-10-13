"""SQLServer event ledger implementing the existing Core event-store contract."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from typing import Any

from pyodbc import Connection, Error

from branespace.data_layer.sqlserver.database.statements import execute, row, rows
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.substrate.events import (
    Event,
    EventValidationError,
    require_non_empty,
    validate_decoded_payload,
    validate_event_payload,
    validate_optional_actor_id,
)
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
    to_json_compatible,
)
from branespace.kernel.ports.substrate.events import (
    EVENT_READ_FAILED_REASON,
    EventReadError,
    EventReadResult,
)


class SQLServerEventStore:
    def __init__(self, connection: Connection, transactions: SQLServerUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def head_sequence(self) -> int:
        return int(
            row(self._connection, "SELECT COALESCE(MAX(sequence), 0) AS head FROM events")["head"]
        )

    def append(
        self, *, event_type: str, actor_id: str | None, source: str, payload: Mapping[str, Any]
    ) -> Event:
        self._transactions.require_writable(self._connection)
        event_type = require_non_empty("event_type", event_type)
        source = require_non_empty("source", source)
        actor_id = validate_optional_actor_id(actor_id)
        validate_event_payload(event_type, source, payload)
        event_id = str(uuid.uuid4())
        payload_json = json.dumps(
            to_json_compatible(payload),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        execute(
            self._connection,
            (
                "INSERT INTO events (id, event_type, actor_id, source, payload_json) VALUES "
                "(%(id)s, %(event_type)s, %(actor_id)s, %(source)s, %(payload_json)s)"
            ),
            {
                "id": event_id,
                "event_type": event_type,
                "actor_id": actor_id,
                "source": source,
                "payload_json": payload_json,
            },
        )
        result = self.get_event(event_id)
        if result is None:
            raise EventValidationError("event was not persisted.")
        return result

    def get_event(self, event_id: str) -> Event | None:
        record = row(
            self._connection,
            "SELECT * FROM events WHERE id = %(id)s",
            {"id": require_non_empty("event_id", event_id)},
        )
        return None if record is None else _event(record)

    def get_event_at_sequence(self, sequence: int) -> Event | None:
        if type(sequence) is not int or not 0 < sequence < 2**63:
            raise EventValidationError("event sequence is invalid.")
        record = row(
            self._connection, "SELECT * FROM events WHERE sequence = %(seq)s", {"seq": sequence}
        )
        return None if record is None else _event(record)

    def read_results_after(
        self, *, after_sequence: int, limit: int, event_type: str | None = None
    ) -> tuple[EventReadResult, ...]:
        _boundary(after_sequence)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("event read limit is invalid.")
        if event_type is not None and (type(event_type) is not str or not event_type):
            raise ValueError("event type filter is invalid.")
        parameters = {"seq": after_sequence, "page_limit": limit}
        predicate = ""
        if event_type is not None:
            parameters["event_type"] = event_type
            predicate = " AND event_type = %(event_type)s"
        try:
            records = rows(
                self._connection,
                (
                    f"SELECT * FROM events WHERE sequence > %(seq)s"
                    f"{predicate}"
                    f" ORDER BY sequence OFFSET 0 ROWS FETCH NEXT %(page_limit)s ROWS ONLY"
                ),
                parameters,
            )
        except Error:
            raise EventReadError(EVENT_READ_FAILED_REASON) from None
        return tuple(_read_result(record) for record in records)

    def list_events(self) -> tuple[Event, ...]:
        return self._select("1=1", {})

    def list_events_by_type(
        self,
        *,
        event_types: tuple[str, ...],
        limit: int | None = None,
        move_id: str | None = None,
        invocation_id: str | None = None,
        job_id: str | None = None,
        run_id: str | None = None,
        operation_id: str | None = None,
        parent_operation_id: str | None = None,
        capability_name: str | None = None,
        after_sequence: int | None = None,
    ) -> tuple[Event, ...]:
        if limit is not None and (type(limit) is not int or not 1 <= limit <= 10001):
            raise ValueError("event inventory limit is invalid.")
        parameters = {
            f"kind_{i}": require_non_empty("event_type", kind) for i, kind in enumerate(event_types)
        }
        predicates = [
            "event_type IN (" + ",".join(f"%({key})s" for key in parameters) + ")"
            if parameters
            else "1=0"
        ]
        for field, value in (
            ("move_id", move_id),
            ("invocation_id", invocation_id),
            ("job_id", job_id),
            ("run_id", run_id),
            ("operation_id", operation_id),
            ("parent_operation_id", parent_operation_id),
            ("capability_name", capability_name),
        ):
            if value is not None:
                parameters[field] = require_non_empty(field, value)
                predicates.append(_correlation(field))
        if after_sequence is not None:
            _boundary(after_sequence)
            parameters["after_sequence"] = after_sequence
            predicates.append("sequence > %(after_sequence)s")
        return self._select(" AND ".join(predicates), parameters, limit)

    def list_events_for_job_or_run(self, *, job_id: str, run_id: str) -> tuple[Event, ...]:
        return self._select(
            "(" + _correlation("job_id") + ") OR (" + _correlation("run_id") + ")",
            {
                "job_id": require_non_empty("job_id", job_id),
                "run_id": require_non_empty("run_id", run_id),
            },
        )

    def list_events_for_run_by_type(
        self, *, run_id: str, event_type: str, limit: int, operation_id: str | None = None
    ) -> tuple[Event, ...]:
        if type(limit) is not int or not 1 <= limit <= 1024:
            raise ValueError("event limit is invalid.")
        parameters = {
            "run_id": require_non_empty("run_id", run_id),
            "event_type": require_non_empty("event_type", event_type),
        }
        predicate = f"event_type = %(event_type)s AND {_correlation('run_id')}"
        if operation_id is not None:
            parameters["operation_id"] = require_non_empty("operation_id", operation_id)
            predicate += " AND " + _correlation("operation_id")
        return self._select(predicate, parameters, limit)

    def _select(
        self, predicate: str, parameters: dict, limit: int | None = None
    ) -> tuple[Event, ...]:
        tail = ""
        if limit is not None:
            parameters = {**parameters, "page_limit": limit}
            tail = " OFFSET 0 ROWS FETCH NEXT %(page_limit)s ROWS ONLY"
        return tuple(
            _event(record)
            for record in rows(
                self._connection,
                "SELECT * FROM events WHERE " + predicate + " ORDER BY sequence" + tail,
                parameters,
            )
        )


def _correlation(field: str) -> str:
    # Field names come only from the closed call sites above, never stored data.
    # The type check prevents JSON numbers/arrays from becoming string identities.
    return (
        f"((CASE [__core__].core_json_type(payload_json,N'$',N'"
        f"{field}"
        f"') WHEN 0 THEN 'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' "
        f"WHEN 4 THEN 'array' WHEN 5 THEN 'object' END)='string' AND "
        f"CONVERT(varbinary(max),([__core__].core_json_scalar(payload_json,N'$',N'"
        f"{field}"
        f"',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),%("
        f"{field}"
        f")s))"
    )


def _boundary(sequence: int) -> None:
    if type(sequence) is not int or not 0 <= sequence < 2**63:
        raise ValueError("event sequence boundary is invalid.")


def _event(record: dict) -> Event:
    try:
        payload = json.loads(
            record["payload_json"], object_pairs_hook=json_object_without_duplicate_keys
        )
        payload = to_json_compatible(payload)
    except TypeError, ValueError, RecursionError:
        pass
    else:
        return Event(
            sequence=record["sequence"],
            id=record["id"],
            event_type=record["event_type"],
            actor_id=record["actor_id"],
            source=record["source"],
            payload=validate_decoded_payload(payload),
            created_at=record["created_at"],
        )
    raise EventValidationError("payload must decode from valid JSON.")


def _read_result(record: dict) -> EventReadResult:
    event, error = None, None
    try:
        event = _event(record)
    except EventValidationError as exc:
        error = str(exc).strip() or "event row could not be materialized."
        if len(error) > 200:
            error = error[:197].rstrip() + "..."
    return EventReadResult(
        sequence=record["sequence"],
        event_id=record["id"],
        event_type=record["event_type"],
        created_at=record["created_at"],
        event=event,
        error=error,
    )
