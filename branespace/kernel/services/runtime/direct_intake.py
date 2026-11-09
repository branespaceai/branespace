"""Fail-closed admission beside existing canonical routing/input/schedule owners."""

from branespace.kernel.domain.agents.routing.attempts import (
    ROUTING_ATTEMPT_EVENT,
    ROUTING_ATTEMPT_SOURCE,
    RoutingAttempt,
    routing_attempt_from_payload,
)
from branespace.kernel.domain.agents.scheduling.records import (
    ACTIVE_OCCURRENCES,
    SOURCE,
    Occurrence,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    ACTIVE_INPUT_STATES,
    INPUT_EVENT,
    INPUT_SOURCE,
    PendingInput,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnValidationError
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.objects import ObjectId

INTAKE_EVENT_TYPES = (ROUTING_ATTEMPT_EVENT, INPUT_EVENT, SOURCE + ".occurrence")


def require_direct_intake_available(
    *,
    conversation_id,
    idempotency_key,
    events,
    routing_rows,
    pending_rows,
    occurrence_rows,
    pending_actor_ids=None,
):
    if not isinstance(idempotency_key, str) or idempotency_key.startswith(
        ("pending-input-", "routed-turn-", "scheduled-")
    ):
        raise AgentSessionTurnValidationError(
            "Direct submission cannot claim another intake owner."
        )
    _require_intake(
        conversation_id=conversation_id,
        events=events,
        routing_rows=routing_rows,
        pending_rows=pending_rows,
        occurrence_rows=occurrence_rows,
        pending_actor_ids=pending_actor_ids or {},
        pending_head=None,
    )


def require_routed_intake_available(
    *,
    route,
    events,
    routing_rows,
    pending_rows,
    occurrence_rows,
    pending_actor_ids,
    parent_input=None,
):
    if (
        type(route) is not RoutingAttempt
        or route.state != "dispatching"
        or route.cancellation_requested
    ):
        raise AgentSessionTurnValidationError("Routing intake claim is invalid.")
    if parent_input is not None and (
        type(parent_input) is not PendingInput
        or parent_input.session_id != route.session_id
        or parent_input.mode != "queue"
        or parent_input.state != "dispatching"
        or "sha256:"
        + ObjectId.from_bytes(canonical_json_bytes("pending-input-" + parent_input.input_id)).value
        != route.request_key_digest
    ):
        raise AgentSessionTurnValidationError("Routing queue parent is invalid.")
    _require_intake(
        conversation_id=route.session_id,
        events=events,
        routing_rows=routing_rows,
        pending_rows=pending_rows,
        occurrence_rows=occurrence_rows,
        pending_actor_ids=pending_actor_ids,
        pending_head=None,
        routing_claim=route,
        personal_claim=parent_input,
    )


def require_scheduled_intake_available(
    *, occurrence, route, events, routing_rows, pending_rows, occurrence_rows, pending_actor_ids
):
    if (
        type(occurrence) is not Occurrence
        or occurrence.state != "claimed"
        or occurrence.session_id is None
    ):
        raise AgentSessionTurnValidationError("Scheduled intake claim is invalid.")
    if route is not None and (
        type(route) is not RoutingAttempt
        or route.session_id != occurrence.session_id
        or route.state != "dispatching"
        or route.cancellation_requested
    ):
        raise AgentSessionTurnValidationError("Scheduled routing claim is invalid.")
    _require_intake(
        conversation_id=occurrence.session_id,
        events=events,
        routing_rows=routing_rows,
        pending_rows=pending_rows,
        occurrence_rows=occurrence_rows,
        pending_actor_ids=pending_actor_ids,
        pending_head=None,
        routing_claim=route,
        scheduled_claim=occurrence,
    )


def require_pending_intake_available(
    *,
    head,
    events,
    routing_rows,
    pending_rows,
    occurrence_rows,
    pending_actor_ids,
):
    _require_intake(
        conversation_id=head.input.record.session_id,
        events=events,
        routing_rows=routing_rows,
        pending_rows=pending_rows,
        occurrence_rows=occurrence_rows,
        pending_actor_ids=pending_actor_ids,
        pending_head=head,
    )


def require_personal_pending_intake_available(
    *, record, events, routing_rows, pending_rows, occurrence_rows
):
    """An already claimed local input may link once; Pause does not recall it."""
    _require_intake(
        conversation_id=record.session_id,
        events=events,
        routing_rows=routing_rows,
        pending_rows=pending_rows,
        occurrence_rows=occurrence_rows,
        pending_actor_ids={},
        pending_head=None,
        personal_claim=record,
    )


def _require_intake(
    *,
    conversation_id,
    events,
    routing_rows,
    pending_rows,
    occurrence_rows,
    pending_actor_ids,
    pending_head,
    personal_claim=None,
    routing_claim=None,
    scheduled_claim=None,
):
    configurations = (
        (
            ROUTING_ATTEMPT_SOURCE,
            ROUTING_ATTEMPT_EVENT,
            "attempt_id",
            routing_attempt_from_payload,
            routing_rows,
            {"reserved", "classifying", "selected", "dispatching"},
        ),
        (
            INPUT_SOURCE,
            INPUT_EVENT,
            "input_id",
            lambda payload: PendingInput(**payload),
            pending_rows,
            ACTIVE_INPUT_STATES,
        ),
        (
            SOURCE,
            SOURCE + ".occurrence",
            "occurrence_id",
            lambda payload: Occurrence(**payload),
            occurrence_rows,
            ACTIVE_OCCURRENCES,
        ),
    )
    for source, event_type, key, parse, rows, active in configurations:
        current = {}
        for event in events:
            if event.event_type != event_type:
                continue
            expected_actor = (
                pending_actor_ids.get(event.payload.get("input_id"), "local.node.operator")
                if key == "input_id"
                else "local.node.operator"
            )
            if event.source != source or event.actor_id != expected_actor:
                raise AgentSessionTurnValidationError("Intake canonical authority is invalid.")
            try:
                record = parse(to_json_compatible(event.payload))
            except TypeError, ValueError:
                raise AgentSessionTurnValidationError(
                    "Intake canonical state is invalid."
                ) from None
            if record.session_id != conversation_id:
                raise AgentSessionTurnValidationError("Intake canonical scope is invalid.")
            current[getattr(record, key)] = (record, event.id)
        projected = {row[key]: row for row in rows}
        if current.keys() != projected.keys():
            raise AgentSessionTurnValidationError("Intake projection is incomplete.")
        for identity, (record, event_id) in current.items():
            row = projected[identity]
            payload = record.payload()
            expected = (
                dict(
                    attempt_id=record.attempt_id,
                    conversation_id=record.session_id,
                    request_key_digest=record.request_key_digest,
                    state=record.state,
                    revision=record.revision,
                    turn_id=record.turn_id,
                    payload_json=payload,
                )
                if key == "attempt_id"
                else payload
            )
            if dict(row) != {**expected, "latest_event_id": event_id}:
                raise AgentSessionTurnValidationError(
                    "Intake projection differs from canonical state."
                )
            if (
                record.state in active
                and not (
                    key == "occurrence_id"
                    and scheduled_claim is not None
                    and record == scheduled_claim
                )
                and not (
                    key == "attempt_id" and routing_claim is not None and record == routing_claim
                )
                and not (
                    key == "input_id" and pending_head is not None and record.state == "pending"
                )
                and not (
                    key == "input_id"
                    and personal_claim is not None
                    and (record == personal_claim or record.state not in {"dispatching", "running"})
                )
            ):
                raise AgentSessionTurnValidationError("Conversation has an active intake owner.")
        if key == "occurrence_id" and scheduled_claim is not None:
            fact = current.get(scheduled_claim.occurrence_id)
            if fact is None or fact[0] != scheduled_claim:
                raise AgentSessionTurnValidationError("Scheduled intake claim changed.")
        if key == "attempt_id" and routing_claim is not None:
            fact = current.get(routing_claim.attempt_id)
            if fact is None or fact[0] != routing_claim:
                raise AgentSessionTurnValidationError("Routing intake claim changed.")
        if key == "input_id" and personal_claim is not None:
            fact = current.get(personal_claim.input_id)
            if fact is None or fact[0] != personal_claim or personal_claim.state != "dispatching":
                raise AgentSessionTurnValidationError("Personal queue claim changed.")
        if key == "input_id" and pending_head is not None:
            candidates = sorted(
                (record for record, _event in current.values() if record.state == "pending"),
                key=lambda record: (record.position, record.input_id),
            )
            if (
                not candidates
                or candidates[0] != pending_head.input.record
                or (current[candidates[0].input_id][1] != pending_head.input.event_id)
            ):
                raise AgentSessionTurnValidationError("Managed queue head changed.")
