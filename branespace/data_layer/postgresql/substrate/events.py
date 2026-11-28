"""Append-only PostgreSQL event ledger for the conversation storage proof."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from contextlib import contextmanager, nullcontext
from typing import Any

from psycopg import Connection, Error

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
from branespace.data_layer.postgresql.extensions.plugins import project_activation_event
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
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
from branespace.kernel.ports.substrate.transactions import (
    TransactionRollbackOutcomeUnknownError,
)
from branespace.kernel.services.extensions.plugins.activation_current import ACTIVATION_EVENT_TYPES


class PostgreSQLEventStore(ObservedEventCommands):
    def __init__(self, connection: Connection, transactions: PostgreSQLUnitOfWork) -> None:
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
            dialect="postgresql",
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
            dialect="postgresql",
            decode=_event,
        )

    def head_sequence(self) -> int:
        row = self._connection.execute(
            "SELECT COALESCE(MAX(sequence), 0) AS sequence FROM events"
        ).fetchone()
        return int(row["sequence"])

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
                dialect="postgresql",
            )
        rejected = recipient_rejection_candidate(event_type, payload)
        resource = resource_event_candidate(event_type, payload)
        routing = source == ROUTING_PROFILE_EVENT_SOURCE
        projected = rejected or resource or routing or event_type in ACTIVATION_EVENT_TYPES
        with (
            self._prompt_event_write(event_type, source, payload),
            self._projection_boundary(_resource_projection, self._recipient_mutation)
            if projected
            else nullcontext(),
        ):
            binding = self._rejection_binding(event_type, source, payload) if rejected else None
            row = self._connection.execute(
                "INSERT INTO events (id, event_type, actor_id, source, payload_json) "
                "VALUES (%s, %s, %s, %s, %s) RETURNING *",
                (str(uuid.uuid4()), event_type, actor_id, source, payload_json),
            ).fetchone()
            result = _event(row)
            if binding is not None:
                self._connection.execute(
                    "INSERT INTO oauth_recipient_rejections (binding_digest, source_event_id) "
                    "VALUES (%s, %s)",
                    (binding, result.id),
                )
            if event_type in ACTIVATION_EVENT_TYPES:
                project_activation_event(self._connection, result)
            if resource:
                project_resource_event(
                    self._connection, result, dialect="postgresql", _witness=_resource_projection
                )
            if routing:
                project_routing_event(self._connection, result, dialect="postgresql")
            return result

    def _rejection_binding(self, event_type, source, payload):
        parent = recipient_rejection_parent(event_type, payload)
        reservations = ()
        if parent is not None:
            records = self._connection.execute(
                "SELECT * FROM events WHERE event_type = %s AND oauth_resource_identity = %s "
                "LIMIT 2",
                (parent[0], parent[2]),
            ).fetchall()
            reservations = tuple(_event(record) for record in records)
        return recipient_rejection_binding(
            event_type, source, payload, reservation_payloads=reservations
        )

    @contextmanager
    def _recipient_mutation(self):
        self._connection.execute("SAVEPOINT event_recipient_projection")
        try:
            yield
            self._connection.execute("RELEASE SAVEPOINT event_recipient_projection")
        except BaseException:
            try:
                self._connection.execute("ROLLBACK TO SAVEPOINT event_recipient_projection")
                self._connection.execute("RELEASE SAVEPOINT event_recipient_projection")
            except BaseException:
                from branespace.data_layer.postgresql.transactions.unit_of_work import (
                    discard_after_unconfirmed_rollback,
                )

                discard_after_unconfirmed_rollback(
                    self._connection, transactions=self._transactions
                )
                raise TransactionRollbackOutcomeUnknownError(
                    "event_recipient_projection_rollback_unknown"
                ) from None
            raise

    def read_agent_relation_events(self, targets):
        from branespace.data_layer.common.agent_custody.graph_sets.events import (
            read_agent_relation_events,
        )

        return read_agent_relation_events(
            self._connection, targets, dialect="postgresql", decode=_event
        )

    def read_model_run_candidates(self, runtime, roots, child_types, *, relations, move_id):
        from branespace.data_layer.common.agent_custody.terminal.run_events import (
            model_run_candidates,
        )

        if type(self) is not PostgreSQLEventStore or not all(
            getattr(getattr(self, name), "__func__", None) is original
            for name, original in _MODEL_EVENT_READERS
        ):
            return NotImplemented
        return model_run_candidates(
            self._connection,
            runtime,
            roots,
            child_types,
            relations=relations,
            move_id=move_id,
            dialect="postgresql",
            decode=_event,
        )

    def read_event_windows(self, windows):
        from branespace.data_layer.common.agent_custody.graph_sets.events import read_event_windows

        return read_event_windows(self._connection, windows, dialect="postgresql", decode=_event)

    @retain_event_read
    def get_events(self, event_ids):
        from branespace.data_layer.common.agent_custody.graph_sets.read import read_exact_events

        return read_exact_events(self._connection, event_ids, dialect="postgresql", decode=_event)

    @retain_event_read
    def get_event(self, event_id: str) -> Event | None:
        row = self._connection.execute(
            "SELECT * FROM events WHERE id = %s", (require_non_empty("event_id", event_id),)
        ).fetchone()
        return None if row is None else _event(row)

    @retain_event_read
    def get_event_at_sequence(self, sequence: int) -> Event | None:
        if type(sequence) is not int or not 0 < sequence < 2**63:
            raise EventValidationError("event sequence is invalid.")
        row = self._connection.execute(
            "SELECT * FROM events WHERE sequence = %s", (sequence,)
        ).fetchone()
        return None if row is None else _event(row)

    def read_results_after(
        self, *, after_sequence: int, limit: int, event_type: str | None = None
    ) -> tuple[EventReadResult, ...]:
        if type(after_sequence) is not int or not 0 <= after_sequence < 2**63:
            raise ValueError("event sequence boundary is invalid.")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("event read limit is invalid.")
        if event_type is not None and (type(event_type) is not str or not event_type):
            raise ValueError("event type filter is invalid.")
        predicate = " AND event_type = %s" if event_type is not None else ""
        parameters = (
            (after_sequence, event_type, limit)
            if event_type is not None
            else (after_sequence, limit)
        )
        try:
            rows = self._connection.execute(
                "SELECT sequence, id, event_type, actor_id, source, payload_json, created_at "
                "FROM events WHERE sequence > %s" + predicate + " ORDER BY sequence LIMIT %s",
                parameters,
            ).fetchall()
        except Error:
            raise EventReadError(EVENT_READ_FAILED_REASON) from None
        return tuple(_event_read_result(row) for row in rows)

    def list_events(self) -> tuple[Event, ...]:
        rows = self._connection.execute("SELECT * FROM events ORDER BY sequence").fetchall()
        return tuple(_event(row) for row in rows)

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
        predicates, arguments = [], [list(event_types)]
        for event_type in event_types:
            require_non_empty("event_type", event_type)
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
                require_non_empty(field, value)
                predicates.append(
                    f" AND jsonb_typeof(payload_json::jsonb->'{field}') = 'string'"
                    f" AND (payload_json::jsonb->>'{field}') COLLATE \"C\" = %s"
                )
                arguments.append(value)
        if after_sequence is not None:
            if type(after_sequence) is not int or not 0 <= after_sequence < 2**63:
                raise ValueError("event sequence boundary is invalid.")
            predicates.append(" AND sequence > %s")
            arguments.append(after_sequence)
        rows = self._connection.execute(
            "SELECT * FROM events WHERE event_type = ANY(%s)"
            + "".join(predicates)
            + " ORDER BY sequence"
            + (" LIMIT %s" if limit is not None else ""),
            arguments if limit is None else (*arguments, limit),
        ).fetchall()
        return tuple(_event(row) for row in rows)

    def list_events_for_job_or_run(self, *, job_id: str, run_id: str) -> tuple[Event, ...]:
        """Complete correlated history; JSON numbers are not string identities."""
        job_id = require_non_empty("job_id", job_id)
        run_id = require_non_empty("run_id", run_id)
        rows = self._connection.execute(
            "SELECT * FROM events WHERE "
            "(jsonb_typeof(payload_json::jsonb->'job_id') = 'string' "
            "AND (payload_json::jsonb->>'job_id') COLLATE \"C\" = %s) OR "
            "(jsonb_typeof(payload_json::jsonb->'run_id') = 'string' "
            "AND (payload_json::jsonb->>'run_id') COLLATE \"C\" = %s) ORDER BY sequence",
            (job_id, run_id),
        ).fetchall()
        return tuple(_event(row) for row in rows)

    def list_events_for_run_by_type(
        self, *, run_id: str, event_type: str, limit: int, operation_id: str | None = None
    ) -> tuple[Event, ...]:
        run_id = require_non_empty("run_id", run_id)
        event_type = require_non_empty("event_type", event_type)
        if type(limit) is not int or not 1 <= limit <= 1024:
            raise ValueError("event limit is invalid.")
        arguments = [event_type, run_id]
        operation = ""
        if operation_id is not None:
            arguments.append(require_non_empty("operation_id", operation_id))
            operation = (
                " AND jsonb_typeof(payload_json::jsonb->'operation_id') = 'string'"
                " AND (payload_json::jsonb->>'operation_id') COLLATE \"C\" = %s"
            )
        arguments.append(limit)
        rows = self._connection.execute(
            "SELECT * FROM events WHERE event_type = %s"
            " AND jsonb_typeof(payload_json::jsonb->'run_id') = 'string'"
            " AND (payload_json::jsonb->>'run_id') COLLATE \"C\" = %s"
            + operation
            + " ORDER BY sequence LIMIT %s",
            arguments,
        ).fetchall()
        return tuple(_event(row) for row in rows)


def _event(row) -> Event:
    return read_stored_event(row)


def _event_read_result(row) -> EventReadResult:
    error = None
    event = None
    try:
        event = _event(row)
    except EventValidationError as exc:
        # Domain diagnostics name invalid fields; they never include payload values.
        error = str(exc).strip() or "event row could not be materialized."
        if len(error) > 200:
            error = error[:197].rstrip() + "..."
    return EventReadResult(
        sequence=row["sequence"],
        event_id=row["id"],
        event_type=row["event_type"],
        created_at=row["created_at"],
        event=event,
        error=error,
    )


_EVENT_COMMAND_IMPLEMENTATIONS = capture_event_implementations(globals(), dialect="postgresql")


_SCALAR_EVENT_READ = PostgreSQLEventStore.get_event


_MODEL_EVENT_STORE = PostgreSQLEventStore
_MODEL_EVENT_READERS = tuple(
    (name, getattr(PostgreSQLEventStore, name))
    for name in (
        "read_event_windows",
        "list_events_by_type",
        "get_event",
        "read_agent_relation_events",
        "read_model_run_candidates",
    )
)
