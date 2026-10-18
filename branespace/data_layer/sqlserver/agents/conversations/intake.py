"""Native bounded reads of incompatible intake owners, without their mutators."""

import json

from branespace.data_layer.sqlserver.agents.inputs.managed import SQLServerPendingInputStore
from branespace.data_layer.sqlserver.agents.routing.attempts import SQLServerRoutingAttemptStore
from branespace.data_layer.sqlserver.agents.scheduling.store import SQLServerScheduleStore
from branespace.data_layer.sqlserver.database.event_queries import identity_key, identity_match
from branespace.data_layer.sqlserver.database.statements import rows as native_rows
from branespace.data_layer.sqlserver.substrate.events import _event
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


class SQLServerDirectIntakeGuard:
    def __init__(self, connection, transactions, pending_inputs=None):
        self._connection, self._transactions = (connection, transactions)
        self._pending_inputs = (
            SQLServerPendingInputStore(connection, transactions)
            if pending_inputs is None
            else pending_inputs
        )

    def _current_pending(self, conversation_id, events, rows, scope):
        current = self._pending_inputs._current(scope)
        actors, historical = ({}, set())
        for event in events:
            if event.event_type != INPUT_EVENT:
                continue
            input_id = event.payload.get("input_id")
            capture = self._pending_inputs.get_capture(conversation_id, input_id, scope=scope)
            if capture is not None:
                fact, _ = self._pending_inputs._read_input(
                    conversation_id, input_id, scope=scope, capture=capture
                )
                if fact is None or fact.event_id != event.id:
                    raise PendingInputConflict("Managed queue intake projection differs.")
                if capture.authority_scope.history_id != current.history_id:
                    historical.add(input_id)
                else:
                    actors[input_id] = capture.authority_scope.principal_scope.principal_id
        events = [
            event
            for event in events
            if not (event.event_type == INPUT_EVENT and event.payload.get("input_id") in historical)
        ]
        rows[1] = [row for row in rows[1] if row["input_id"] not in historical]
        return (events, rows, actors)

    def require_direct_submission_available(self, conversation_id, idempotency_key, *, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        conversation_id = validate_uuid("conversation_id", conversation_id)
        events, rows = self._facts(conversation_id)
        events, rows, actors = self._current_pending(conversation_id, events, rows, scope)
        require_direct_intake_available(
            conversation_id=conversation_id,
            idempotency_key=idempotency_key,
            events=events,
            routing_rows=rows[0],
            pending_rows=rows[1],
            occurrence_rows=rows[2],
            pending_actor_ids=actors,
        )

    def require_scheduled_submission_available(self, occurrence, *, route=None, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        schedules = SQLServerScheduleStore(self._connection, self._transactions)
        current = schedules.occurrence(occurrence.occurrence_id)
        if current != occurrence or not schedules.definition_is_current(current.definition_id):
            raise PendingInputConflict("Scheduled intake claim changed.")
        if (
            route is not None
            and SQLServerRoutingAttemptStore(self._connection, self._transactions).get(
                route.attempt_id
            )
            != route
        ):
            raise PendingInputConflict("Scheduled routing claim changed.")
        events, rows = self._facts(occurrence.session_id)
        events, rows, actors = self._current_pending(occurrence.session_id, events, rows, scope)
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
        current = SQLServerRoutingAttemptStore(self._connection, self._transactions).get(
            route.attempt_id
        )
        if current != route:
            raise PendingInputConflict("Routing intake claim changed.")
        events, rows = self._facts(route.session_id)
        events, rows, actors = self._current_pending(route.session_id, events, rows, scope)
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
        events, rows, actors = self._current_pending(
            head.input.record.session_id, events, rows, scope
        )
        require_pending_intake_available(
            head=head,
            events=events,
            routing_rows=rows[0],
            pending_rows=rows[1],
            occurrence_rows=rows[2],
            pending_actor_ids=actors,
        )

    def _facts(self, conversation_id):
        events, projections = ([], [])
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
            latest = "WITH ranked AS (SELECT events.*, " + identity_key(key) + " AS owner_key, "
            latest += (
                "ROW_NUMBER() OVER (PARTITION BY "
                + identity_key(key)
                + " ORDER BY sequence DESC) AS current_rank "
            )
            latest += (
                f"FROM events WHERE event_type=%(kind)s AND "
                f"{identity_match('session_id')}"
                f"), latest AS (SELECT * FROM ranked WHERE current_rank=1) "
            )
            parameters = {"kind": event_type, "session_id": conversation_id}
            events.extend(
                _event(record)
                for record in native_rows(
                    self._connection,
                    latest + "SELECT * FROM latest ORDER BY sequence",
                    parameters,
                )
            )
            records = native_rows(
                self._connection,
                (
                    f"{latest}"
                    f"SELECT projection.* FROM "
                    f"{table}"
                    f" projection WHERE projection."
                    f"{session_key}"
                    f"=%(session_id)s OR EXISTS (SELECT 1 FROM latest WHERE "
                    f"latest.owner_key=projection."
                    f"{key}"
                    f")"
                ),
                parameters,
            )
            if key == "attempt_id":
                for record in records:
                    record["payload_json"] = json.loads(record["payload_json"])
            projections.append(records)
        events, projections[2] = SQLServerScheduleStore(
            self._connection, self._transactions
        )._current_intake(events, projections[2])
        return (events, projections)
