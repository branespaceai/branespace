"""SQLite reads for the bounded direct managed turn intake fence."""

import json

from branespace.data_layer.common.agent_custody.inputs.intake_candidates import read_current_intake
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
        events, rows = self._facts(
            occurrence.session_id,
            claims={
                "occurrence": occurrence.occurrence_id,
                **({} if route is None else {"routing": route.attempt_id}),
            },
        )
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

    def require_routed_submission_available(self, route, *, parent_input=None, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        current = SQLiteRoutingAttemptStore(self._connection, self._transactions).get(
            route.attempt_id
        )
        if current != route:
            raise PendingInputConflict("Routing intake claim changed.")
        events, rows = self._facts(
            route.session_id,
            claims={
                "routing": route.attempt_id,
                **({} if parent_input is None else {"pending": parent_input.input_id}),
            },
        )
        actors = self._actors(route.session_id, events, scope)
        require_routed_intake_available(
            route=route,
            parent_input=parent_input,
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
        events, rows = self._facts(
            head.input.record.session_id, claims={"pending": head.input.record.input_id}
        )
        require_pending_intake_available(
            head=head,
            events=events,
            routing_rows=rows[0],
            pending_rows=rows[1],
            occurrence_rows=rows[2],
            pending_actor_ids=self._actors(head.input.record.session_id, events, scope),
        )

    def _facts(self, conversation_id, *, claims=None, command=None):
        raw_events, rows, boundary = read_current_intake(
            lambda sql, params: self._connection.execute(sql, params).fetchall(),
            conversation_id,
            dialect="sqlite",
            claims=claims,
            command=command,
        )
        events = [event_from_row(row) for row in raw_events]
        for row in rows[0]:
            row["payload_json"] = json.loads(row["payload_json"])
        events, rows[0] = SQLiteRoutingAttemptStore(
            self._connection, self._transactions
        )._current_intake(events, rows[0])
        events, rows[2] = SQLiteScheduleStore(self._connection, self._transactions)._current_intake(
            events, rows[2]
        )
        return current_personal_inputs(
            self._connection, self._transactions, events, rows, boundary=boundary
        )


_CLAIM_INTAKE = (SQLiteDirectIntakeGuard, SQLiteDirectIntakeGuard._facts)
