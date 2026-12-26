"""Managed queue readers and history-aware input operations for native stores."""

from branespace.data_layer.common.agent_custody.managed.input_facts import (
    head_matches,
    review_required,
)
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import require_uuid
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict
from branespace.kernel.ports.agents.pending_inputs import PendingInputHead, PendingInputInspection


def get(self, session_id, input_id, *, scope):
    return self._read_input(session_id, input_id, scope=scope)[0]


def inspect(self, session_id, input_id, *, scope):
    fact, capture = self._read_input(session_id, input_id, scope=scope)
    return None if fact is None else PendingInputInspection(fact, capture)


def list_active(self, session_id, *, scope):
    return tuple(item.input for item in self.list_active_inspections(session_id, scope=scope))


def require_head(
    self,
    session_id,
    input_id,
    *,
    expected_revision,
    expected_control_revision,
    node_id,
    enrollment_event_id,
    scope,
):
    self._active(scope)
    require_uuid(input_id)
    require_uuid(node_id)
    require_uuid(enrollment_event_id)
    control = self.control(session_id, scope=scope)
    if self._turns is None:
        raise PendingInputConflict("Managed queue current-turn reader is unavailable.")
    latest_turn = self._turns.latest_for_conversation(session_id)
    if review_required(latest_turn, control):
        raise PendingInputConflict("Managed queue requires review of the latest failed turn.")
    items = self.list_active(session_id, scope=scope)
    if not head_matches(items, control, input_id, expected_revision, expected_control_revision):
        raise PendingInputConflict("Managed queue head is unavailable or changed.")
    capture = self.get_capture(session_id, input_id, scope=scope)
    if capture is None or (
        capture.node_id != node_id or capture.enrollment_event_id != enrollment_event_id
    ):
        raise PendingInputConflict("Managed queue head belongs to another enrolled node.")
    return PendingInputHead(items[0], control, capture, scope)
