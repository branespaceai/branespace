"""Direct and managed queue admission for server stores.

Native guards acquire the facts and handle their own schedule history.
"""

from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    PendingInputConflict,
)
from branespace.kernel.domain.agents.sessions.session_turns import validate_uuid
from branespace.kernel.ports.agents.pending_inputs import PendingInputHead
from branespace.kernel.services.runtime.direct_intake import (
    require_direct_intake_available,
    require_pending_intake_available,
)


def current_pending(self, conversation_id, events, rows, scope):
    current = self._pending_inputs._current(scope)
    actors, historical = {}, set()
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
    # Exclude only validated historical captures. Leave orphan rows for
    # the canonical intake check to reject.
    events = [
        event
        for event in events
        if not (event.event_type == INPUT_EVENT and event.payload.get("input_id") in historical)
    ]
    rows[1] = [row for row in rows[1] if row["input_id"] not in historical]
    return events, rows, actors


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
    events, rows, actors = self._current_pending(head.input.record.session_id, events, rows, scope)
    require_pending_intake_available(
        head=head,
        events=events,
        routing_rows=rows[0],
        pending_rows=rows[1],
        occurrence_rows=rows[2],
        pending_actor_ids=actors,
    )
