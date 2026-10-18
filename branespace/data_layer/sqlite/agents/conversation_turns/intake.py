"""SQLite reads for the bounded direct managed turn intake fence."""

import json

from branespace.data_layer.sqlite.agents.pending_inputs.history import current_personal_inputs
from branespace.data_layer.sqlite.agents.pending_inputs.managed import (
    SQLiteManagedPendingInputStore,
)
from branespace.data_layer.sqlite.agents.routing.attempts import SQLiteRoutingAttemptStore
from branespace.data_layer.sqlite.agents.scheduling.store import SQLiteScheduleStore
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    PendingInputConflict,
)
from branespace.kernel.domain.agents.sessions.session_turns import validate_uuid
from branespace.kernel.ports.agents.pending_inputs import PendingInputHead
from branespace.kernel.services.runtime.direct_intake import (
    INTAKE_EVENT_TYPES,
    require_direct_intake_available,
    require_pending_intake_available,
    require_routed_intake_available,
    require_scheduled_intake_available,
)


class SQLiteDirectIntakeGuard:
    def __init__(self, connection, transactions, pending_inputs=None):
        self._connection, self._transactions = connection, transactions
        self._pending_inputs = (
            SQLiteManagedPendingInputStore(connection, transactions)
            if pending_inputs is None
            else pending_inputs
        )

    def _actors(self, conversation_id, events, scope):
        actors = {}
        for event in events:
            if event.event_type != INPUT_EVENT:
                continue
            input_id = event.payload.get("input_id")
            capture = self._pending_inputs.get_capture(conversation_id, input_id, scope=scope)
            if capture is not None:
                fact = self._pending_inputs.get(conversation_id, input_id, scope=scope)
                if fact is None or fact.event_id != event.id:
                    raise PendingInputConflict("Managed queue intake projection differs.")
                actors[input_id] = capture.authority_scope.principal_scope.principal_id
        return actors

    def require_direct_submission_available(self, conversation_id, idempotency_key, *, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        conversation_id = validate_uuid("conversation_id", conversation_id)
        events, rows = self._facts(conversation_id)
        require_direct_intake_available(
            conversation_id=conversation_id,
            idempotency_key=idempotency_key,
            events=events,
            routing_rows=rows[0],
            pending_rows=rows[1],
            occurrence_rows=rows[2],
            pending_actor_ids=self._actors(conversation_id, events, scope),
        )

    def require_scheduled_submission_available(self, occurrence, *, route=None, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        schedules = SQLiteScheduleStore(self._connection, self._transactions)
        current = schedules.occurrence(occurrence.occurrence_id)
        if current != occurrence or not schedules.definition_is_current(current.definition_id):
            raise PendingInputConflict("Scheduled intake claim changed.")
        if (
            route is not None
            and SQLiteRoutingAttemptStore(self._connection, self._transactions).get(
                route.attempt_id
            )
            != route
        ):
            raise PendingInputConflict("Scheduled routing claim changed.")
        events, rows = self._facts(occurrence.session_id)
        actors = self._actors(occurrence.session_id, events, scope)
        require_scheduled_intake_available(
            occurrence=occurrence,
            route=route,
            events=events,
            routing_rows=rows[0],
            pending_rows=rows[1],
            occurrence_rows=rows[2],
            pending_actor_ids=actors,
        )

    def require_routed_submission_available(self, route, *, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        current = SQLiteRoutingAttemptStore(self._connection, self._transactions).get(
            route.attempt_id
        )
        if current != route:
            raise PendingInputConflict("Routing intake claim changed.")
        events, rows = self._facts(route.session_id)
        actors = self._actors(route.session_id, events, scope)
        require_routed_intake_available(
            route=route,
            events=events,
            routing_rows=rows[0],
            pending_rows=rows[1],
            occurrence_rows=rows[2],
            pending_actor_ids=actors,
        )

    def require_pending_submission_available(self, head, *, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        if type(head) is not PendingInputHead or head.scope is not scope:
            raise PendingInputConflict("Managed queue head belongs to another transaction.")
        current = self._pending_inputs.require_head(
            head.input.record.session_id,
            head.input.record.input_id,
            expected_revision=head.input.record.revision,
            expected_control_revision=head.control.revision,
            node_id=head.capture.node_id,
            enrollment_event_id=head.capture.enrollment_event_id,
            scope=scope,
        )
        if current != head:
            raise PendingInputConflict("Managed queue promotion facts changed.")
        events, rows = self._facts(head.input.record.session_id)
        require_pending_intake_available(
            head=head,
            events=events,
            routing_rows=rows[0],
            pending_rows=rows[1],
            occurrence_rows=rows[2],
            pending_actor_ids=self._actors(head.input.record.session_id, events, scope),
        )

    def _facts(self, conversation_id):
        events, rows = [], []
        for table, key, session_key, event_type in (
            (
                "conversation_routing_attempts",
                "attempt_id",
                "conversation_id",
                INTAKE_EVENT_TYPES[0],
            ),
            ("conversation_pending_inputs", "input_id", "session_id", INTAKE_EVENT_TYPES[1]),
            ("scheduled_occurrences", "occurrence_id", "session_id", INTAKE_EVENT_TYPES[2]),
        ):
            # Only adapter-owned identifiers are interpolated; bind count does
            # not grow with history or the number of distinct intake owners.
            latest = f"""WITH ranked AS (
                SELECT *, ROW_NUMBER() OVER (
                    PARTITION BY json_extract(payload_json, '$.{key}')
                    ORDER BY sequence DESC) AS current_rank
                FROM events WHERE event_type = ?
                    AND json_extract(payload_json, '$.session_id') = ?
            ), latest AS (SELECT * FROM ranked WHERE current_rank = 1) """
            events.extend(
                event_from_row(row)
                for row in self._connection.execute(
                    latest + "SELECT * FROM latest ORDER BY sequence",
                    (event_type, conversation_id),
                ).fetchall()
            )
            records = [
                dict(row)
                for row in self._connection.execute(
                    latest
                    + f"""SELECT projection.* FROM {table} projection
                    WHERE projection.{session_key} = ? OR EXISTS (
                        SELECT 1 FROM latest WHERE json_extract(latest.payload_json, '$.{key}')
                            = projection.{key})""",
                    (event_type, conversation_id, conversation_id),
                ).fetchall()
            ]
            if key == "attempt_id":
                for record in records:
                    record["payload_json"] = json.loads(record["payload_json"])
            rows.append(records)
        events, rows[0] = SQLiteRoutingAttemptStore(
            self._connection, self._transactions
        )._current_intake(events, rows[0])
        events, rows[2] = SQLiteScheduleStore(self._connection, self._transactions)._current_intake(
            events, rows[2]
        )
        return current_personal_inputs(self._connection, self._transactions, events, rows)
