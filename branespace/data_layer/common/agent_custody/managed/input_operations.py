"""Managed queue readers and history-aware input operations for native stores."""

from branespace.data_layer.common.agent_custody.managed.input_facts import (
    head_matches,
    review_required,
)
from branespace.kernel.domain.agents.sessions.managed_input_content import (
    require_managed_input_content,
)
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import (
    PendingInputFact,
    input_relation_id,
    require_initial_input,
    require_input_change,
    require_uuid,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    INPUT_SOURCE,
    MAX_PENDING_INPUTS,
    PendingInputConflict,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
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


def _require_relation(
    self,
    input_id,
    identity_role,
    target_role,
    target_id,
    target_type,
    event_id,
    *,
    relation_type=None,
):
    relation = self._relations.get_relation(input_relation_id(input_id, identity_role))
    if (
        relation is None
        or relation.source_event_id != event_id
        or relation.relation_type
        != (relation_type or "core.conversation.pending_input." + identity_role)
        or (relation.schema_version != 1)
        or (relation.weight != 1.0)
        or (
            relation.participants
            != (
                RelationParticipant("input", RelationTargetType.BRANE, input_id, 1),
                RelationParticipant(target_role, target_type, target_id, 2),
            )
        )
    ):
        raise PendingInputConflict("Managed queue relation provenance is invalid.")


def _create_relation(
    self,
    record,
    identity_role,
    target_role,
    target_id,
    event_id,
    *,
    relation_type=None,
    target_type=RelationTargetType.BRANE,
):
    self._relations.create_relation(
        relation_id=input_relation_id(record.input_id, identity_role),
        relation_type=relation_type or "core.conversation.pending_input." + identity_role,
        source_event_id=event_id,
        participants=(
            RelationParticipant("input", RelationTargetType.BRANE, record.input_id, 1),
            RelationParticipant(target_role, target_type, target_id, 2),
        ),
    )


def _content_relation(self, record, event_id):
    self._create_relation(
        record,
        "content:" + str(record.revision),
        "content",
        record.command_object_id,
        event_id,
        relation_type="core.conversation.pending_input.content",
        target_type=RelationTargetType.OBJECT,
    )


def _append(self, record, capture):
    return self._events.append(
        event_type=INPUT_EVENT,
        source=INPUT_SOURCE,
        actor_id=capture.authority_scope.principal_scope.principal_id,
        payload=record.payload(),
    )


def check_create(store, record, capture, *, command, scope):
    """Return the matching receipt or validate a new input before its savepoint."""
    require_initial_input(record, capture)
    require_managed_input_content(record, command)
    if store._content is None:
        raise PendingInputConflict("Managed input content custody is unavailable.")
    store._require_current_capture(capture, scope)
    current = store.get(record.session_id, record.input_id, scope=scope)
    if current is not None:
        previous_capture = store.get_capture(record.session_id, record.input_id, scope=scope)
        if (
            current.record.request_digest != record.request_digest
            or previous_capture.payload() != capture.payload()
        ):
            raise PendingInputConflict("Managed queue request identity was already used.")
        return current
    if len(store.list_active(record.session_id, scope=scope)) >= MAX_PENDING_INPUTS:
        raise PendingInputConflict("The queue is full (16 inputs).")
    if store._owner(record.session_id) != capture.authority_scope.principal_scope:
        raise PendingInputConflict("Managed queue private ownership differs.")
    node = store._nodes.get_node(capture.node_id, scope=scope)
    if node is None or (
        node.state != "active"
        or node.authority_scope != capture.authority_scope
        or node.enrollment_event_id != capture.enrollment_event_id
    ):
        raise PendingInputConflict("Managed queue origin enrollment differs.")
    return None


def update(self, record, *, previous, scope):
    self._active(scope)
    if type(previous) is not PendingInputFact:
        raise PendingInputConflict("Managed queue prior fact is invalid.")
    require_input_change(record, previous.record)
    current = self.get(record.session_id, record.input_id, scope=scope)
    if current != previous:
        raise PendingInputConflict("Managed queue input changed. Refresh before editing.")
    capture = self.get_capture(record.session_id, record.input_id, scope=scope)
    self._require_current_capture(capture, scope)
    with self._transactions.savepoint():
        event = self._append(record, capture)
        if record.command_object_id != previous.record.command_object_id:
            self._content_relation(record, event.id)
        if record.turn_id != previous.record.turn_id:
            self._create_relation(record, "turn", "turn", record.turn_id, event.id)
        self._project(record, event.id)
        result = self.get(record.session_id, record.input_id, scope=scope)
    return result
