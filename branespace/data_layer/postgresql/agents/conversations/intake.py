"""Native bounded reads of incompatible intake owners, without their mutators."""

import json

from branespace.data_layer.common.agent_custody.inputs import intake_operations
from branespace.data_layer.common.agent_custody.inputs.intake_candidates import read_current_intake
from branespace.data_layer.common.agent_custody.inputs.intake_operations import current_pending
from branespace.data_layer.postgresql.agents.inputs.managed import PostgreSQLPendingInputStore
from branespace.data_layer.postgresql.agents.routing.attempts import PostgreSQLRoutingAttemptStore
from branespace.data_layer.postgresql.agents.scheduling.store import PostgreSQLScheduleStore
from branespace.data_layer.postgresql.substrate.events import _event
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    PendingInputConflict,
)
from branespace.kernel.services.runtime.direct_intake import (
    require_routed_intake_available,
    require_scheduled_intake_available,
)


class PostgreSQLDirectIntakeGuard:
    def __init__(self, connection, transactions, pending_inputs=None):
        self._connection, self._transactions = connection, transactions
        self._pending_inputs = (
            PostgreSQLPendingInputStore(connection, transactions)
            if pending_inputs is None
            else pending_inputs
        )

    def _current_pending(self, conversation_id, events, rows, scope):
        events, rows, actors = current_pending(self, conversation_id, events, rows, scope)
        events, rows[2] = PostgreSQLScheduleStore(
            self._connection, self._transactions
        )._current_intake(events, rows[2])
        return events, rows, actors

    require_direct_submission_available = intake_operations.require_direct_submission_available

    def require_scheduled_submission_available(self, occurrence, *, route=None, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        schedules = PostgreSQLScheduleStore(self._connection, self._transactions)
        current = schedules.occurrence(occurrence.occurrence_id)
        if current != occurrence or not schedules.definition_is_current(current.definition_id):
            raise PendingInputConflict("Scheduled intake claim changed.")
        if (
            route is not None
            and PostgreSQLRoutingAttemptStore(self._connection, self._transactions).get(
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

    def require_routed_submission_available(self, route, *, parent_input=None, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        current = PostgreSQLRoutingAttemptStore(self._connection, self._transactions).get(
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
        events, rows, actors = self._current_pending(route.session_id, events, rows, scope)
        require_routed_intake_available(
            route=route,
            parent_input=parent_input,
            events=events,
            routing_rows=rows[0],
            pending_rows=rows[1],
            occurrence_rows=rows[2],
            pending_actor_ids=actors,
        )

    require_pending_submission_available = intake_operations.require_pending_submission_available

    def _facts(self, conversation_id, *, claims=None, command=None):
        raw_events, rows, _ = read_current_intake(
            lambda sql, params: self._connection.execute(sql, params).fetchall(),
            conversation_id,
            dialect="postgresql",
            claims=claims,
            command=command,
        )
        events = [_event(row) for row in raw_events]
        for row in rows[0]:
            row["payload_json"] = json.loads(row["payload_json"])
        return events, rows


_CLAIM_INTAKE = (PostgreSQLDirectIntakeGuard, PostgreSQLDirectIntakeGuard._facts)
