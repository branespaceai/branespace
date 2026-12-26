"""Direct and managed queue admission for server stores.

Native guards acquire the facts and handle their own schedule history.
"""

from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    PendingInputConflict,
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
