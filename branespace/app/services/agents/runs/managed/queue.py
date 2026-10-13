"""One writer-owned queue head entering the existing managed turn owner."""

from branespace.app.services.agents.sessions.personal.artifacts import (
    read_private_attachment_blocks,
)
from branespace.app.services.governance.managed_access.node_credentials import (
    NodeCredentialRegistration,
    NodeCredentialTarget,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunContextualRequest,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import (
    CONTROL_EVENT,
    PendingInputControl,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    INPUT_SOURCE,
    PendingInput,
    PendingInputConflict,
)
from branespace.kernel.domain.agents.sessions.session_turns import validate_uuid
from branespace.kernel.domain.governance.managed_identity import PriorAttemptBinding
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.governance.managed_access import ManagedEndpointError

from .contracts import managed_input_operation_id
from .operation import MANAGED_MODEL_EVIDENCE_CONTRACT
from .runtime_contracts import require_managed_runtime_contracts_current
from .turns import (
    ManagedTurnUnavailable,
    accept_managed_turn_in_transaction,
    node_registry,
    require_managed_turn_facts,
)
from .wire import encode_facts


def require_managed_input_turn(session, fact, capture):
    """Prove the input's exact accepted link before reconciliation or inspection."""
    record = fact.record
    if record.turn_id is None:
        raise PendingInputConflict("Managed input has no accepted turn.")
    turn = session.turns.get(record.turn_id)
    if turn is None or turn.conversation_id != record.session_id:
        raise PendingInputConflict("Managed input accepted turn is unavailable.")
    origin = require_managed_turn_facts(
        session, turn, authority=capture.authority_scope, node_id=capture.node_id
    )
    event = session.events.get_event(turn.accepted_event_id)
    try:
        pending = to_json_compatible(event.payload["pending_input"])
        if set(pending) != {
            "input_id",
            "revision",
            "event_id",
            "event_sequence",
            "command_object_id",
            "control_revision",
            "control_event_id",
            "capture_event_id",
        }:
            raise ValueError
        previous_event = session.events.get_event(pending["event_id"])
        control_event = session.events.get_event(pending["control_event_id"])
        if (
            origin.operation_id != managed_input_operation_id(record.input_id)
            or pending["input_id"] != record.input_id
            or pending["capture_event_id"] != capture.source_event_id
            or pending["command_object_id"] != record.command_object_id
            or type(pending["revision"]) is not int
            or not 1 <= pending["revision"] <= record.revision - 2
            or previous_event is None
            or previous_event.event_type != INPUT_EVENT
            or previous_event.source != INPUT_SOURCE
            or previous_event.actor_id != capture.authority_scope.principal_scope.principal_id
            or previous_event.sequence != pending["event_sequence"]
            or previous_event.sequence >= event.sequence
            or capture.source_event_sequence >= event.sequence
            or control_event is None
            or control_event.event_type != CONTROL_EVENT
            or control_event.source != INPUT_SOURCE
            or control_event.actor_id != capture.authority_scope.principal_scope.principal_id
            or control_event.sequence >= event.sequence
        ):
            raise ValueError
        control = PendingInputControl(
            **to_json_compatible(control_event.payload),
            source_event_id=control_event.id,
            source_event_sequence=control_event.sequence,
        )
        if (
            control.session_id != record.session_id
            or control.revision != pending["control_revision"]
            or control.paused
        ):
            raise ValueError
        previous = PendingInput(**to_json_compatible(previous_event.payload))
        if (
            previous.input_id != record.input_id
            or previous.session_id != record.session_id
            or previous.revision != pending["revision"]
            or previous.state != "pending"
            or previous.command_object_id != record.command_object_id
            or previous.request_digest != record.request_digest
            or previous.position != record.position
        ):
            raise ValueError
    except ValueError, TypeError, KeyError:
        raise PendingInputConflict("Managed input acceptance provenance differs.") from None
    return turn


def promote_managed_input_in_transaction(
    *,
    session,
    scope,
    runtime,
    app_home,
    contracts,
    contextual,
    service_origin,
    principal_scope,
    node_proof,
    conversation_id,
    input_id,
    payload,
    now,
):
    """Accept one exact head; duplicate receipts never return execution authority.

    The caller verifies fresh human proof and current private ownership under this
    same writer. The head, node, selection, competing intake, receipt and lifecycle
    are independently validated here and by their existing owners.
    """
    session.require_participants(scope)
    runtime.validate_transaction(session, scope)
    names = {
        "expected_revision",
        "expected_control_revision",
        "node_id",
        "node_revision",
        "origin_generation_id",
        "operation_id",
        "attempt_id",
        "evidence_credential_id",
        "evidence_verifier_digest",
    }
    if type(payload) is not dict or set(payload) != names:
        raise ManagedEndpointError("invalid_request")
    for name in ("expected_revision", "expected_control_revision", "node_revision"):
        if type(payload[name]) is not int or payload[name] < 1:
            raise ManagedEndpointError("invalid_request")
    for name in (
        "node_id",
        "origin_generation_id",
        "operation_id",
        "attempt_id",
        "evidence_credential_id",
    ):
        validate_uuid(name, payload[name])
    validate_uuid("conversation_id", conversation_id)
    validate_uuid("input_id", input_id)
    if payload["operation_id"] != managed_input_operation_id(input_id):
        raise PendingInputConflict("Managed input operation differs.")
    fact = session.pending_inputs.get(conversation_id, input_id, scope=scope)
    capture = session.pending_inputs.get_capture(conversation_id, input_id, scope=scope)
    if (
        fact is None
        or capture is None
        or capture.authority_scope.principal_scope != principal_scope
    ):
        raise PendingInputConflict("Managed input is unavailable.")
    node = node_registry(session).authenticate_new_work(
        payload["node_id"],
        authority_scope=capture.authority_scope,
        credential_id=node_proof.credential_id,
        presented_digest=node_proof.presented_digest,
        expected_revision=payload["node_revision"],
        scope=scope,
    )
    if (node.node_id, node.enrollment_event_id) != (capture.node_id, capture.enrollment_event_id):
        raise PendingInputConflict("Managed input belongs to another enrolled origin.")
    if fact.record.turn_id is not None:
        turn = require_managed_input_turn(session, fact, capture)
        accepted = session.events.get_event(turn.accepted_event_id).payload["pending_input"]
        if (
            accepted["revision"] != payload["expected_revision"]
            or accepted["control_revision"] != payload["expected_control_revision"]
        ):
            raise PendingInputConflict("Managed input receipt belongs to another revision.")
        return {
            "input": fact,
            "accepted": {
                "turn_id": turn.turn_id,
                "state": turn.state,
                "revision": turn.revision,
                "duplicate": True,
                "assignment": None,
            },
        }
    head = session.pending_inputs.require_head(
        conversation_id,
        input_id,
        expected_revision=payload["expected_revision"],
        expected_control_revision=payload["expected_control_revision"],
        node_id=node.node_id,
        enrollment_event_id=node.enrollment_event_id,
        scope=scope,
    )
    # The object remains service-owned; no origin-supplied text can replace it.
    from branespace.app.services.agents.sessions.inputs.managed import (
        managed_input_attachments,
        read_managed_input_command,
    )

    command = read_managed_input_command(LocalObjectStore(root=app_home / "objects"), head.input)
    attachments = managed_input_attachments(command)
    if attachments and not contextual:
        raise ManagedEndpointError("upgrade_required")
    registered = require_managed_runtime_contracts_current(
        session, scope, contracts, contextual=bool(attachments)
    )
    binding = PriorAttemptBinding(
        capture.authority_scope,
        node.node_id,
        payload["operation_id"],
        payload["attempt_id"],
        payload["origin_generation_id"],
        MANAGED_MODEL_EVIDENCE_CONTRACT,
    )
    evidence = NodeCredentialRegistration(
        payload["evidence_credential_id"],
        payload["evidence_verifier_digest"],
        NodeCredentialTarget(
            service_origin, capture.authority_scope, "prior_attempt_evidence", binding
        ),
    )
    accepted = accept_managed_turn_in_transaction(
        session=session,
        scope=scope,
        runtime=runtime,
        app_home=app_home,
        registered=registered,
        authority=capture.authority_scope,
        node_id=node.node_id,
        node_revision=node.revision,
        credential_id=node_proof.credential_id,
        credential_digest=node_proof.presented_digest,
        origin_generation_id=binding.origin_generation,
        operation_id=binding.operation_id,
        attempt_id=binding.attempt_id,
        evidence_registration=evidence,
        service_origin=service_origin,
        conversation_id=conversation_id,
        preset_id=command["preset_id"],
        preset_revision=command["preset_revision"],
        text_blocks=tuple(command["text_blocks"]),
        idempotency_key=binding.operation_id,
        now=now,
        pending_input=head,
        attachments=attachments,
        attachment_egress_confirmed=command.get("attachment_egress_confirmed", False),
        attachment_recipient_digest=command.get("attachment_recipient_digest"),
    )
    if accepted.duplicate:
        # A receipt without the atomic input link is corruption, not recovery.
        raise ManagedTurnUnavailable("Managed queue receipt lacks its accepted input link.")
    dispatching = session.pending_inputs.update(
        head.input.record.advance(state="dispatching"), previous=head.input, scope=scope
    )
    running = session.pending_inputs.update(
        dispatching.record.advance(state="running", turn_id=accepted.turn.turn_id),
        previous=dispatching,
        scope=scope,
    )
    request = AgentRunRequest.from_payload(
        {
            "schema_version": 1,
            "metadata": {},
            "goal": [{"type": "text", "text": text} for text in command["text_blocks"]],
        }
    )
    if attachments:
        request = AgentRunContextualRequest.from_payload(
            {
                **to_json_compatible(request.payload),
                "attachments": list(
                    read_private_attachment_blocks(
                        home=app_home,
                        storage=session,
                        principal_scope=principal_scope,
                        record=accepted.turn,
                    )
                ),
            }
        )
    return {
        "input": running,
        "accepted": {
            "turn_id": accepted.turn.turn_id,
            "state": accepted.turn.state,
            "revision": accepted.turn.revision,
            "duplicate": False,
            "assignment": {
                "facts": encode_facts(accepted.facts),
                "job_id": accepted.lifecycle.job_id,
                "run_id": accepted.lifecycle.run_id,
                "move_id": accepted.lifecycle.move_id,
                "accepted_event_id": accepted.turn.accepted_event_id,
                "accepted_event_sequence": accepted.turn.accepted_event_sequence,
                "request": to_json_compatible(request.payload),
                "retained_authority_id": accepted.retained_authority_id,
                "retained_authority_revision": accepted.retained_authority_revision,
            },
        },
    }
