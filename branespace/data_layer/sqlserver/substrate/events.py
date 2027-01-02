"""SQLServer event ledger implementing the existing Core event-store contract."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from contextlib import nullcontext
from typing import Any

from pyodbc import Connection, Error

from branespace.data_layer.common.agent_custody.routing_profiles.current import (
    project_event as project_routing_event,
)
from branespace.data_layer.common.authorization_journal.resource.current_facts import (
    resource_event_candidate,
)
from branespace.data_layer.common.authorization_journal.resource.current_projection import (
    project_event as project_resource_event,
)
from branespace.data_layer.common.authorization_journal.resource.current_projection import (
    require_direct_projection_witness,
)
from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
    recipient_rejection_binding,
    recipient_rejection_candidate,
    recipient_rejection_parent,
)
from branespace.data_layer.common.transactions.canonical_commands.event_commands import (
    ObservedEventCommands,
    capture_event_implementations,
    read_stored_event,
)
from branespace.data_layer.common.transactions.fact_retention import retain_event_read
from branespace.data_layer.sqlserver.database.statements import execute, row, rows
from branespace.data_layer.sqlserver.extensions.plugins import project_activation_event
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.agents.presets.routing_presets import ROUTING_PROFILE_EVENT_SOURCE
from branespace.kernel.domain.substrate.events import (
    Event,
    EventValidationError,
    require_non_empty,
    validate_event_payload,
    validate_optional_actor_id,
)
from branespace.kernel.domain.substrate.json_values import (
    to_json_compatible,
)
from branespace.kernel.ports.substrate.events import (
    EVENT_READ_FAILED_REASON,
    EventReadError,
    EventReadResult,
)
from branespace.kernel.services.extensions.plugins.activation_current import ACTIVATION_EVENT_TYPES


class SQLServerEventStore(ObservedEventCommands):
    def __init__(self, connection: Connection, transactions: SQLServerUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def read_context_record_window(self, *, namespace, event_type, before_sequence=None):
        from branespace.data_layer.common.agent_custody.context_journal.records import (
            read_record_window,
        )

        return read_record_window(
            self._connection,
            namespace=namespace,
            event_type=event_type,
            before_sequence=before_sequence,
            store=self,
            dialect="sqlserver",
            decode=_event,
        )

    def read_latest_correlated_events(self, *, parent_operation_id, event_type, limit):
        from branespace.data_layer.common.transactions.fact_readers.correlated_events import (
            read_latest_correlated_events,
        )

        return read_latest_correlated_events(
            self._connection,
            parent_operation_id=parent_operation_id,
            event_type=event_type,
            limit=limit,
            dialect="sqlserver",
            decode=_event,
        )

    def head_sequence(self) -> int:
        return int(
            row(self._connection, "SELECT COALESCE(MAX(sequence), 0) AS head FROM events")["head"]
        )

    def append(
        self,
        *,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: Mapping[str, Any],
        _resource_projection=None,
    ) -> Event:
        self._transactions.require_writable(self._connection)
        event_type = require_non_empty("event_type", event_type)
        source = require_non_empty("source", source)
        actor_id = validate_optional_actor_id(actor_id)
        validate_event_payload(event_type, source, payload)
        event_id = str(uuid.uuid4())
        payload = to_json_compatible(payload)
        payload_json = json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        if _resource_projection is not None:
            require_direct_projection_witness(
                _resource_projection,
                self._connection,
                event_type=event_type,
                actor_id=actor_id,
                source=source,
                payload=payload,
                dialect="sqlserver",
            )
        rejected = recipient_rejection_candidate(event_type, payload)
        resource = resource_event_candidate(event_type, payload)
        routing = source == ROUTING_PROFILE_EVENT_SOURCE
        projected = rejected or resource or routing or event_type in ACTIVATION_EVENT_TYPES
        with (
            self._prompt_event_write(event_type, source, payload),
            self._projection_boundary(_resource_projection, self._transactions.savepoint)
            if projected
            else nullcontext(),
        ):
            binding = self._rejection_binding(event_type, source, payload) if rejected else None
            # The INSTEAD OF INSERT trigger assigns the canonical sequence;
            # OUTPUT INSERTED would expose its provisional zero instead. Read
            # the trigger's actual row in the same native batch/round trip.
            # Style 126 omits .000 at whole seconds. Keep the native UTC
            # clock and millisecond rounding, including all three digits.
            record = row(
                self._connection,
                "INSERT INTO events (id, event_type, actor_id, source, payload_json, created_at) "
                "VALUES (%(id)s, %(event_type)s, %(actor_id)s, %(source)s, %(payload_json)s, "
                "REPLACE(CONVERT(nchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),121), "
                "N' ',N'T')+N'Z'); "
                "SELECT sequence, id, event_type, actor_id, source, payload_json, created_at "
                "FROM events WHERE id = %(id)s",
                {
                    "id": event_id,
                    "event_type": event_type,
                    "actor_id": actor_id,
                    "source": source,
                    "payload_json": payload_json,
                },
            )
            if record is None:
                raise EventValidationError("event was not persisted.")
            result = _event(record)
            if binding is not None:
                execute(
                    self._connection,
                    "INSERT INTO oauth_recipient_rejections (binding_digest, source_event_id) "
                    "VALUES (%(binding)s, %(event_id)s)",
                    {"binding": binding, "event_id": result.id},
                )
            if event_type in ACTIVATION_EVENT_TYPES:
                project_activation_event(self._connection, result)
            if resource:
                project_resource_event(
                    self._connection, result, dialect="sqlserver", _witness=_resource_projection
                )
            if routing:
                project_routing_event(self._connection, result, dialect="sqlserver")
            return result

    def _rejection_binding(self, event_type, source, payload):
        parent = recipient_rejection_parent(event_type, payload)
        reservations = ()
        if parent is not None:
            records = rows(
                self._connection,
                "SELECT TOP (2) * FROM events WHERE event_type = %(event_type)s "
                "AND oauth_resource_identity = %(identity)s",
                {"event_type": parent[0], "identity": parent[2]},
            )
            reservations = tuple(_event(record) for record in records)
        return recipient_rejection_binding(
            event_type, source, payload, reservation_payloads=reservations
        )

    def read_agent_relation_events(self, targets):
        from branespace.data_layer.common.agent_custody.graph_sets.events import (
            read_agent_relation_events,
        )

        return read_agent_relation_events(
            self._connection, targets, dialect="sqlserver", decode=_event
        )

    def read_model_run_candidates(self, runtime, roots, child_types, *, relations, move_id):
        from branespace.data_layer.common.agent_custody.terminal.run_events import (
            model_run_candidates,
        )

        if type(self) is not SQLServerEventStore or not all(
            getattr(getattr(self, name), "__func__", None) is original
            for name, original in _MODEL_EVENT_READERS
        ):
            return NotImplemented
        self._transactions.require_readable(self._connection)
        return model_run_candidates(
            self._connection,
            runtime,
            roots,
            child_types,
            relations=relations,
            move_id=move_id,
            dialect="sqlserver",
            decode=_event,
        )

    def read_event_windows(self, windows):
        from branespace.data_layer.common.agent_custody.graph_sets.events import read_event_windows

        if type(windows) is tuple and not windows:
            return ()
        self._transactions.require_readable(self._connection)
        return read_event_windows(self._connection, windows, dialect="sqlserver", decode=_event)

    @retain_event_read
    def get_events(self, event_ids):
        from branespace.data_layer.common.agent_custody.graph_sets.read import read_exact_events

        self._transactions.require_readable(self._connection)
        return read_exact_events(self._connection, event_ids, dialect="sqlserver", decode=_event)

    @retain_event_read
    def get_event(self, event_id: str) -> Event | None:
        record = row(
            self._connection,
            "SELECT * FROM events WHERE id = %(id)s",
            {"id": require_non_empty("event_id", event_id)},
        )
        return None if record is None else _event(record)

    @retain_event_read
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
    exact = (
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
    if field in (
        "move_id",
        "invocation_id",
        "job_id",
        "run_id",
        "operation_id",
        "parent_operation_id",
        "capability_name",
        "agent_run_invocation_id",
        "child_model_invocation_id",
        "turn_id",
        "conversation_id",
        "brane_id",
        "relation_id",
        "source_id",
        "failure_id",
        "session_id",
        "input_id",
        "attempt_id",
        "generation_id",
        "request_key_digest",
    ):
        return (
            f"correlation_{field}=CONVERT(binary(32),"
            f"HASHBYTES('SHA2_256',CONVERT(varbinary(max),%({field})s))) AND " + exact
        )
    return exact


def _boundary(sequence: int) -> None:
    if type(sequence) is not int or not 0 <= sequence < 2**63:
        raise ValueError("event sequence boundary is invalid.")


def _event(record: dict) -> Event:
    return read_stored_event(record)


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


_EVENT_COMMAND_IMPLEMENTATIONS = capture_event_implementations(globals(), dialect="sqlserver")


_SCALAR_EVENT_READ = SQLServerEventStore.get_event


_MODEL_EVENT_STORE = SQLServerEventStore
_MODEL_EVENT_READERS = tuple(
    (name, getattr(SQLServerEventStore, name))
    for name in (
        "read_event_windows",
        "list_events_by_type",
        "get_event",
        "read_agent_relation_events",
        "read_model_run_candidates",
    )
)
