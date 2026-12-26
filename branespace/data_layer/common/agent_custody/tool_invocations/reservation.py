"""Publish a tool reservation and consume its exact approval in the same writer."""

from __future__ import annotations

from uuid import uuid4

from branespace.data_layer.common.agent_custody.graph_sets import command
from branespace.data_layer.common.agent_custody.graph_sets.write import RelationProjectionWriter
from branespace.data_layer.common.authorization_journal.resource.current_projection import (
    project_event,
)
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
    command_implementations_current,
)
from branespace.data_layer.common.transactions.phase import _ClosedCommandPhase
from branespace.kernel.domain.substrate.branes import (
    RelationDraft,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_APPROVAL_EVENT_SOURCE,
    TOOL_APPROVAL_EVENT_TYPE,
    tool_approval_transition_fact,
)
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_EVENT_SOURCE,
    TOOL_INVOCATION_RELATION_TYPE,
    TOOL_INVOCATION_RESERVATION_SCHEMA_ID,
    TOOL_INVOCATION_RESERVED_EVENT,
    ToolInvocationReservation,
)


def invocation_participants(
    reservation: ToolInvocationReservation, event_id: str
) -> tuple[RelationParticipant, ...]:
    approval = reservation.approval.payload
    return tuple(
        RelationParticipant(role=role, target_type=kind, target_id=identity, position=index)
        for index, (role, kind, identity) in enumerate(
            (
                ("invocation", RelationTargetType.BRANE, reservation.payload["invocation_id"]),
                ("tool_move", RelationTargetType.MOVE, reservation.payload["move_id"]),
                ("source_model_move", RelationTargetType.MOVE, approval["source_model_move_id"]),
                ("run", RelationTargetType.RUN, approval["run_id"]),
                ("operation_approval", RelationTargetType.BRANE, approval["approval_id"]),
                ("reservation_event", RelationTargetType.EVENT, event_id),
            ),
            1,
        )
    )


def original_reservation_command():
    return command.original_graph_command() and command_implementations_current(_IMPLEMENTATIONS)


def publish_consumed_reservation(store, scope, reservation, participants):
    """Decline before mutation. The caller verifies the complete current receipt."""
    phase = store._transactions._storage_phase
    if (
        type(phase) is not _ClosedCommandPhase
        or phase.scope is not scope
        or getattr(phase, "_invocation_store", None) is not store
        or not phase._native_invocation_command
        or not original_reservation_command()
    ):
        return False
    phase.require_scope(scope)
    value, approved = reservation.payload, reservation.approval
    consumed = approved.transition("consumed", expected_revision=2, now=value["issued_at"])
    approved.require_successor(consumed, now=value["issued_at"])
    fields = (
        dict(
            event_type=TOOL_INVOCATION_RESERVED_EVENT,
            source=TOOL_INVOCATION_EVENT_SOURCE,
            actor_id=approved.actor_id,
            payload=reservation.reserved_fact(),
        ),
        dict(
            event_type=TOOL_APPROVAL_EVENT_TYPE,
            source=TOOL_APPROVAL_EVENT_SOURCE,
            actor_id=consumed.actor_id,
            payload=tool_approval_transition_fact(
                approved, consumed, transitioned_at=value["issued_at"]
            ),
        ),
    )
    identity, event_id = value["invocation_id"], str(uuid4())
    draft = RelationDraft(TOOL_INVOCATION_RELATION_TYPE, participants(reservation, event_id))
    writer = RelationProjectionWriter(store._connection, store._transactions, phase._dialect)
    with phase._invocation_observations.owned_fragment():
        receipt = command.write_graph(
            writer,
            store._events,
            fields,
            allowed={(item["event_type"], item["source"]) for item in fields},
            nodes=((identity, TOOL_INVOCATION_RESERVATION_SCHEMA_ID, 0),),
            links=((identity, draft, 0),),
            event_id_prefix=(event_id,),
        )
        if receipt is NotImplemented:
            return False
        (reserved, decision), _, _ = receipt
        project_event(store._connection, reserved, dialect=phase._dialect)
        # The graph writer validated the exact events and causal participants.
        # Still check the reservation's live parents and perform the original
        # revision/digest CAS. Its resulting approval is part of the caller's
        # complete invocation receipt, validated before this writer can commit.
        store._approvals._require_reserved_invocation(approved, reservation)
        store._approvals._update_projection(approved, consumed, decision.id)
    return True


_IMPLEMENTATIONS = capture_command_implementations(globals())
