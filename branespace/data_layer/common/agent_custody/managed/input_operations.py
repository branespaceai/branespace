"""Managed queue readers and history-aware input operations for native stores."""

from dataclasses import replace

from branespace.data_layer.common.agent_custody.managed.input_facts import (
    control_matches,
    head_matches,
    input_link_matches,
    input_matches,
    review_required,
)
from branespace.kernel.domain.agents.sessions.managed_input_content import (
    require_managed_input_content,
)
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import (
    CAPTURE_EVENT,
    CAPTURE_RELATION,
    ManagedPendingInputCapture,
    PendingInputFact,
    input_relation_id,
    require_initial_input,
    require_input_change,
    require_managed_input_record,
    require_uuid,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    ACTIVE_INPUT_STATES,
    INPUT_BRANE,
    INPUT_EVENT,
    INPUT_SOURCE,
    MAX_PENDING_INPUTS,
    PendingInput,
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


def read_input_fact(store, session_id, input_id, row, *, scope, capture, fields):
    first, latest = store._input_history(input_id)
    if row is None and first is None and latest is None:
        if store.get_capture(session_id, input_id, scope=scope) is not None:
            raise PendingInputConflict("Managed queue input projection needs repair.")
        return None, None
    if row is None or first is None or latest is None:
        raise PendingInputConflict("Managed queue input projection needs repair.")
    capture = store.get_capture(session_id, input_id, scope=scope) if capture is None else capture
    if capture is None:
        raise PendingInputConflict("Managed queue input origin is unavailable.")
    record = PendingInput(**{field: row[field] for field in fields})
    require_managed_input_record(record)
    store._input_fact(first, capture)
    store._input_fact(latest, capture)
    store._history.require_fact_history(
        capture.authority_scope.history_id,
        first.sequence,
        scope=scope,
        last_sequence=max(latest.sequence, capture.source_event_sequence),
    )
    initial = PendingInput(**dict(first.payload))
    canonical = PendingInput(**dict(latest.payload))
    require_managed_input_record(canonical)
    require_initial_input(
        initial, replace(capture, source_event_id=None, source_event_sequence=None)
    )
    if (
        record.session_id != session_id
        or row["latest_event_id"] != latest.id
        or not input_matches(record, initial, canonical, first, latest, capture)
    ):
        raise PendingInputConflict("Managed queue input contradicts canonical history.")
    store._input_graph(record, first, latest)
    return PendingInputFact(record, latest.id, latest.sequence), capture


def active_inspections(store, session_id, current, rows, *, scope):
    facts = tuple(store._read_input(session_id, row["input_id"], scope=scope) for row in rows)
    if any(item is None or item.record.state not in ACTIVE_INPUT_STATES for item, _ in facts):
        raise PendingInputConflict("Managed queue active projections need repair.")
    # Validate every retained active fact before separating histories. A
    # missing or repointed capture must not disappear behind a history filter.
    records = tuple(
        PendingInputInspection(item, capture)
        for item, capture in facts
        if capture.authority_scope.history_id == current.history_id
    )
    if len(records) > MAX_PENDING_INPUTS:
        raise PendingInputConflict("Managed queue exceeds its active input bound.")
    return tuple(
        sorted(records, key=lambda item: (item.input.record.position, item.input.record.input_id))
    )


def check_capture(store, session_id, input_id, row, event, *, scope):
    capture = ManagedPendingInputCapture.from_payload(
        event.payload, event_id=event.id, event_sequence=event.sequence
    )
    history = store._history.current(scope=scope)
    store._history.require_fact_history(
        capture.authority_scope.history_id, event.sequence, scope=scope
    )
    if (
        capture.session_id != session_id
        or capture.authority_scope.store_id != history.identity.store_id
        or dict(row) != {**capture.payload(), "source_event_id": event.id}
        or event.source != INPUT_SOURCE
        or event.actor_id != capture.authority_scope.principal_scope.principal_id
        or store._owner(session_id) != capture.authority_scope.principal_scope
    ):
        raise PendingInputConflict("Managed queue origin contradicts canonical authority.")
    node = store._nodes.get_node(capture.node_id, scope=scope)
    if node is None or (
        node.authority_scope != capture.authority_scope
        or node.enrollment_event_id != capture.enrollment_event_id
    ):
        raise PendingInputConflict("Managed queue origin enrollment differs.")
    enrollment = store._events.get_event(capture.enrollment_event_id)
    initial, _latest = store._input_history(input_id)
    if (
        enrollment is None
        or initial is None
        or not enrollment.sequence < initial.sequence < event.sequence
    ):
        raise PendingInputConflict("Managed queue origin precedes its enrollment.")
    store._require_relation(
        input_id,
        "origin",
        "node",
        capture.node_id,
        RelationTargetType.BRANE,
        event.id,
        relation_type=CAPTURE_RELATION,
    )
    return capture


def check_control(store, session_id, control, event, owner, history, *, scope):
    store._history.require_fact_history(history.history_id, event.sequence, scope=scope)
    if not control_matches(control, event, owner, history, INPUT_SOURCE):
        raise PendingInputConflict("Managed queue controls contradict canonical authority.")
    if control.reviewed_turn_id is not None:
        store._reviewed_turn(
            session_id,
            control.reviewed_turn_id,
            owner,
            history_id=history.history_id,
            before_sequence=event.sequence,
        )
    return replace(control, history_id=history.history_id)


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


def _input_fact(self, event, capture):
    if (
        event.source != INPUT_SOURCE
        or event.actor_id != capture.authority_scope.principal_scope.principal_id
        or event.payload.get("input_id") != capture.input_id
        or event.payload.get("session_id") != capture.session_id
    ):
        raise PendingInputConflict("Managed queue input authority is invalid.")


def require_input_brane(store, record, first):
    brane = store._branes.get_brane(record.input_id)
    if brane is None or brane.brane_type != INPUT_BRANE or brane.source_event_id != first.id:
        raise PendingInputConflict("Managed queue brane provenance is invalid.")
    store._require_relation(
        record.input_id,
        "conversation",
        "conversation",
        record.session_id,
        RelationTargetType.BRANE,
        first.id,
    )


def require_input_links(store, record, first, latest, content):
    if (
        content.event_type != INPUT_EVENT
        or content.source != INPUT_SOURCE
        or not input_link_matches(content, record, first, latest)
        or content.payload.get("command_object_id") != record.command_object_id
    ):
        raise PendingInputConflict("Managed queue content provenance is invalid.")
    content_record = PendingInput(**dict(content.payload))
    store._require_relation(
        record.input_id,
        "content:" + str(content_record.revision),
        "content",
        record.command_object_id,
        RelationTargetType.OBJECT,
        content.id,
        relation_type="core.conversation.pending_input.content",
    )
    if record.turn_id is not None:
        relation = store._relations.get_relation(input_relation_id(record.input_id, "turn"))
        event = None if relation is None else store._events.get_event(relation.source_event_id)
        if (
            event is None
            or event.event_type != INPUT_EVENT
            or event.source != INPUT_SOURCE
            or not input_link_matches(event, record, first, latest)
            or event.payload.get("turn_id") != record.turn_id
            or event.payload.get("state") != "running"
        ):
            raise PendingInputConflict("Managed queue turn provenance is invalid.")
        store._require_relation(
            record.input_id, "turn", "turn", record.turn_id, RelationTargetType.BRANE, event.id
        )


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


def publish_input(store, record, capture, *, command, scope):
    event = store._append(record, capture)
    store._branes.create_brane(
        brane_id=record.input_id, brane_type=INPUT_BRANE, source_event_id=event.id
    )
    store._content.publish(brane_id=record.input_id, command=command, scope=scope)
    store._create_relation(record, "conversation", "conversation", record.session_id, event.id)
    store._content_relation(record, event.id)
    store._project(record, event.id)
    origin = store._events.append(
        event_type=CAPTURE_EVENT,
        source=INPUT_SOURCE,
        actor_id=capture.authority_scope.principal_scope.principal_id,
        payload=capture.payload(),
    )
    return origin


def control_change(
    store, session_id, *, expected_revision, paused, reviewed_turn_id, principal_scope, scope
):
    if store._owner(session_id) != principal_scope:
        raise PendingInputConflict("Managed queue private ownership differs.")
    current = store.control(session_id, scope=scope)
    if type(expected_revision) is not int or current.revision != expected_revision:
        raise PendingInputConflict("Managed queue controls changed. Refresh before editing.")
    if type(paused) is not bool:
        raise PendingInputConflict("Managed queue pause state is invalid.")
    if reviewed_turn_id is not None:
        require_uuid(reviewed_turn_id)
        store._reviewed_turn(
            session_id, reviewed_turn_id, principal_scope, history_id=current.history_id
        )
    payload = dict(
        session_id=session_id,
        revision=current.revision + 1,
        paused=paused,
        reviewed_turn_id=reviewed_turn_id,
        history_id=current.history_id,
    )
    return current, payload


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
