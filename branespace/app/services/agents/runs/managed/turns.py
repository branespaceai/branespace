"""Canonical acceptance for bounded managed text and contextual turns.

The caller owns namespace admission and the transaction. Registered bindings
must be derived independently by the service from its current plugin contracts;
this phase does not accept wire-supplied provider contracts or execute effects.
"""

from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from branespace.app.services.agents.conversations.messages.message_graph import (
    prepare_text_blocks_content,
    record_message_graph_in_current_transaction,
)
from branespace.app.services.agents.runs.core.lifecycle import (
    AgentRunLifecycle,
    initialize_agent_run_lifecycle_in_current_transaction,
)
from branespace.app.services.agents.sessions.context.preset_selection import _selection_from_record
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_TURN_SUBMIT_COMMAND,
    _duplicate_invocation_id,
    _idempotency_timestamps,
    _timestamp_milliseconds,
)
from branespace.app.services.agents.sessions.lifecycle.completion_graph import (
    _attachment_event_payload,
    _create_relation,
    _participant,
    _record_turn_execution_relation,
)
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    get_private_conversation_in_transaction,
)
from branespace.app.services.agents.sessions.lifecycle.submission import (
    claim_turn_in_current_transaction,
)
from branespace.app.services.agents.sessions.personal.artifacts import require_private_attachments
from branespace.app.services.governance.identity.enrolled_nodes import (
    registry_for_session as node_registry,
)
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetStatus,
    AgentRunCompositionPresetValidationError,
    require_current_preset,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_job_metadata_payload_for_initiator,
    agent_run_move_metadata_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EXECUTION_PROFILE,
    AGENT_RUN_INVOKE_COMMAND,
    AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.runs.binding_facts import AgentRunBindingFacts
from branespace.kernel.domain.agents.runs.managed_execution import ManagedAgentRunOrigin
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_BRANE_TYPE,
    CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
    CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
    AgentSessionTurnRecord,
    AgentSessionTurnState,
    turn_event_payload,
    validate_agent_session_turn_attachments,
    validate_uuid,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.domain.governance.managed_identity import NodeAuthorityScope
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrantStatus
from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.kernel.domain.substrate.message_content import (
    message_content_bytes_from_text_blocks,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageSession
from branespace.kernel.ports.agents.pending_inputs import PendingInputHead
from branespace.kernel.ports.substrate.namespace import ManagedRuntimeHandle
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.commands import CommandPolicy

from .contracts import managed_input_operation_id

_POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor(command, ("managed.http",))
        for command in (AGENT_SESSION_TURN_SUBMIT_COMMAND, AGENT_RUN_INVOKE_COMMAND)
    )
)


class ManagedTurnUnavailable(RuntimeError):
    """A closed managed turn cannot be admitted or reconciled."""


@dataclass(frozen=True, slots=True)
class AcceptedManagedTurn:
    turn: AgentSessionTurnRecord
    duplicate: bool
    facts: AgentRunBindingFacts | None = None
    lifecycle: AgentRunLifecycle | None = None
    retained_authority_id: str | None = None
    retained_authority_revision: int | None = None


def brane_registry(session):
    return session.brane_commands


def require_model_authority(session, facts, *, scope):
    history = session.history.current(scope=scope)
    record, revision = session.scoped_permissions.get_current_with_event_revision(
        caller_plugin_id=facts.agent_provider_plugin_id,
        capability_name="model.infer",
        risk_class=RiskClass.HIGH,
        authority_scope_schema_id=facts.model_authority_scope.schema_id,
        authority_scope_digest=facts.model_authority_scope.digest,
    )
    if (
        record is None
        or record.status is not ScopedPermissionGrantStatus.ACTIVE
        or record.authority_scope != facts.model_authority_scope.payload
        or history.transition_sequence is not None
        and (type(revision) is not int or revision <= history.transition_sequence)
    ):
        raise ManagedTurnUnavailable("Exact model authority is unavailable.")


def accept_managed_turn_in_transaction(
    *,
    session: ConversationStorageSession,
    scope: TransactionScope,
    runtime: ManagedRuntimeHandle,
    app_home: Path,
    registered: AgentRunBindingFacts,
    authority: NodeAuthorityScope,
    node_id: str,
    node_revision: int,
    credential_id: str,
    credential_digest: str,
    origin_generation_id: str,
    operation_id: str,
    attempt_id: str,
    evidence_registration,
    service_origin: str,
    conversation_id: str,
    preset_id: str,
    preset_revision: str,
    text_blocks: tuple[str, ...],
    idempotency_key: str,
    now: datetime,
    pending_input: PendingInputHead | None = None,
    attachments=(),
    attachment_egress_confirmed=False,
    attachment_recipient_digest=None,
) -> AcceptedManagedTurn:
    """Atomically accept and assign; a duplicate is inspection only, never a retry."""
    session.require_participants(scope)
    runtime.validate_transaction(session, scope)
    stamp = runtime.stamp
    if (authority.store_id, authority.history_id) != (stamp.store_id, stamp.history_id):
        raise ManagedTurnUnavailable("Managed target history differs.")
    for value in (origin_generation_id, operation_id, attempt_id, conversation_id):
        validate_uuid("managed execution identity", value)
    attachments = validate_agent_session_turn_attachments(
        attachments, attachment_egress_confirmed=attachment_egress_confirmed
    )
    if len({item.artifact_version_id for item in attachments}) != len(attachments):
        raise ManagedTurnUnavailable("Duplicate attachment versions are unavailable.")
    profile = (
        AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE
        if attachments
        else AGENT_RUN_EXECUTION_PROFILE
    )
    if type(registered) is not AgentRunBindingFacts or registered.execution_profile != profile:
        raise ManagedTurnUnavailable("Managed execution profile is unsupported.")
    if (attachments and attachment_recipient_digest != registered.model_authority_scope.digest) or (
        not attachments and attachment_recipient_digest is not None
    ):
        raise ManagedTurnUnavailable("Confirmed attachment recipient is unavailable.")
    message_content_bytes_from_text_blocks(text_blocks)
    node = node_registry(session).authenticate_new_work(
        node_id,
        authority_scope=authority,
        credential_id=credential_id,
        presented_digest=credential_digest,
        expected_revision=node_revision,
        scope=scope,
    )
    pending_facts = None
    if pending_input is not None:
        if (
            type(pending_input) is not PendingInputHead
            or pending_input.scope is not scope
            or pending_input.input.record.session_id != conversation_id
            or pending_input.capture.authority_scope != authority
            or pending_input.capture.node_id != node.node_id
            or pending_input.capture.enrollment_event_id != node.enrollment_event_id
            or operation_id != managed_input_operation_id(pending_input.input.record.input_id)
            or idempotency_key != operation_id
        ):
            raise ManagedTurnUnavailable("Managed pending input differs from this admission.")
        pending_facts = {
            "input_id": pending_input.input.record.input_id,
            "revision": pending_input.input.record.revision,
            "event_id": pending_input.input.event_id,
            "event_sequence": pending_input.input.event_sequence,
            "command_object_id": pending_input.input.record.command_object_id,
            "control_revision": pending_input.control.revision,
            "control_event_id": pending_input.control.source_event_id,
            "capture_event_id": pending_input.capture.source_event_id,
        }
    from branespace.kernel.domain.governance.managed_identity import PriorAttemptBinding

    from .operation import MANAGED_MODEL_EVIDENCE_CONTRACT, ManagedAgentAttemptOwner

    attempt_binding = PriorAttemptBinding(
        authority,
        node.node_id,
        operation_id,
        attempt_id,
        origin_generation_id,
        MANAGED_MODEL_EVIDENCE_CONTRACT,
    )
    target = evidence_registration.target
    if (
        target.service_origin != service_origin
        or target.purpose != "prior_attempt_evidence"
        or target.authority_scope != authority
        or target.attempt != attempt_binding
    ):
        raise ManagedTurnUnavailable("Managed evidence credential targets another attempt.")
    for command in (AGENT_SESSION_TURN_SUBMIT_COMMAND, AGENT_RUN_INVOKE_COMMAND):
        _POLICY.require_allowed(
            CommandRequest(
                command,
                "managed.http",
                actor_id=node.authority_scope.principal_scope.principal_id,
            )
        )
    conversation = get_private_conversation_in_transaction(
        session=session,
        transaction_scope=scope,
        principal_scope=authority.principal_scope,
        conversation_id=conversation_id,
    )
    if conversation is None or conversation.archived:
        raise ManagedTurnUnavailable("Private conversation is unavailable.")
    preset = session.presets.get(preset_id)
    try:
        require_current_preset(preset, session.presets.latest_event(preset_id))
    except AgentRunCompositionPresetValidationError:
        raise ManagedTurnUnavailable("Selected preset canonical evidence is unavailable.") from None
    if (
        preset is None
        or preset.status is not AgentRunCompositionPresetStatus.ACTIVE
        or preset.revision != preset_revision
    ):
        raise ManagedTurnUnavailable("Selected preset is unavailable.")
    selection = _selection_from_record(preset, model_id=None)
    for field in (
        "agent_provider_id",
        "agent_provider_plugin_id",
        "model_provider_id",
        "model_provider_plugin_id",
    ):
        if getattr(selection, field) != getattr(registered, field):
            raise ManagedTurnUnavailable("Registered selection differs from the preset.")
    if selection.model_id != registered.selected_model_id:
        raise ManagedTurnUnavailable("Registered model differs from the preset.")
    require_model_authority(session, registered, scope=scope)
    require_private_attachments(app_home, session, authority.principal_scope, attachments)
    receipt_scope = CommandIdempotencyScope(
        command_name=AGENT_SESSION_TURN_SUBMIT_COMMAND,
        command_origin="managed.http",
        authority_scope=(
            f"store={authority.store_id}|history={authority.history_id}|"
            f"context={authority.context_id}|principal={authority.principal_scope.principal_id}|"
            f"node={node.node_id}"
        ),
        profile_namespace="conversation.managed_model_only.v1",
    )
    timestamp = _timestamp_milliseconds(now)
    receipt_now, expires_at = _idempotency_timestamps(now)
    digest = command_idempotency_request_digest(
        scope=receipt_scope,
        payload={
            "conversation_id": conversation_id,
            "preset_id": preset_id,
            "preset_revision": preset_revision,
            "text_blocks": list(text_blocks),
            "binding_digest": registered.binding.digest,
            **(
                {
                    "attachments": [_attachment_event_payload(item) for item in attachments],
                    "attachment_egress_confirmed": True,
                    "attachment_recipient_digest": attachment_recipient_digest,
                }
                if attachments
                else {}
            ),
            **({"pending_input": pending_facts} if pending_facts is not None else {}),
        },
    )
    reservation = session.idempotency.reserve(
        scope=receipt_scope,
        idempotency_key=idempotency_key,
        request_digest=digest,
        selected_provider_id=selection.agent_provider_id,
        invocation_id=None,
        now=receipt_now,
        expires_at=expires_at,
    )
    duplicate_id = _duplicate_invocation_id(reservation)
    if duplicate_id is not None:
        turn = session.turns.get(duplicate_id)
        if (
            turn is None
            or turn.conversation_id != conversation_id
            or turn.accepted_event_id != reservation.record.trace_event_id
            or turn.accepted_event_sequence != reservation.record.trace_event_sequence
        ):
            raise ManagedTurnUnavailable("Managed turn receipt is inconsistent.")
        origin = require_managed_turn_facts(
            session, turn, authority=authority, node_id=node.node_id
        )
        if pending_input is not None and origin.operation_id != operation_id:
            raise ManagedTurnUnavailable("Managed pending input operation differs.")
        return AcceptedManagedTurn(turn, True)
    if reservation.state is not CommandIdempotencyReservationState.RESERVED:
        raise ManagedTurnUnavailable("Managed turn receipt conflicts or is unresolved.")
    if pending_input is None:
        session.intake.require_direct_submission_available(
            conversation_id, idempotency_key, scope=scope
        )
    else:
        session.intake.require_pending_submission_available(pending_input, scope=scope)
    if session.turns.active_for_conversation(conversation_id) is not None:
        raise ManagedTurnUnavailable("Conversation already has active execution.")
    registry = brane_registry(session)
    actor = authority.principal_scope.principal_id
    stored = prepare_text_blocks_content(text_blocks)
    turn_brane = registry.create_brane_in_current_transaction(
        scope=scope,
        brane_type=CORE_CONVERSATION_TURN_BRANE_TYPE,
        actor_id=actor,
    )
    message = record_message_graph_in_current_transaction(
        registry=registry,
        scope=scope,
        conversation_id=conversation_id,
        content=stored,
        content_store=session.structured_content,
        actor_id=actor,
    )
    for relation_type, participants in (
        (
            CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
            (
                _participant("conversation", RelationTargetType.BRANE, conversation_id, 1),
                _participant("turn", RelationTargetType.BRANE, turn_brane.id, 2),
            ),
        ),
        (
            CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
            (
                _participant("turn", RelationTargetType.BRANE, turn_brane.id, 1),
                _participant("message", RelationTargetType.BRANE, message.message_id, 2),
            ),
        ),
    ):
        _create_relation(
            registry, scope, relation_type=relation_type, participants=participants, actor_id=actor
        )
    origin = ManagedAgentRunOrigin(
        store_id=stamp.store_id,
        history_id=stamp.history_id,
        service_generation=stamp.generation,
        context_id=authority.context_id,
        principal_id=actor,
        private_space_id=authority.principal_scope.private_space_id,
        node_id=node.node_id,
        origin_generation_id=origin_generation_id,
        operation_id=operation_id,
        attempt_id=attempt_id,
        turn_id=turn_brane.id,
    )
    facts = replace(registered, initiator=AgentRunInitiator.for_managed_origin(origin))
    attachment_relation_ids = []
    for item in attachments:
        relation = _create_relation(
            registry,
            scope,
            relation_type=CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
            participants=(
                _participant("turn", RelationTargetType.BRANE, turn_brane.id, 1),
                _participant(
                    "artifact_version", RelationTargetType.BRANE, item.artifact_version_id, 2
                ),
            ),
            actor_id=actor,
        )
        attachment_relation_ids.append(relation.id)
    accepted = session.events.append_in_current_transaction(
        scope=scope,
        event_type=AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
        actor_id=actor,
        source=AGENT_SESSION_TURN_EVENT_SOURCE,
        payload=turn_event_payload(
            {
                "turn_id": turn_brane.id,
                "conversation_id": conversation_id,
                "submitted_message_id": message.message_id,
                "submitted_content_object_id": message.content_object_id,
                "execution_profile": profile,
                "preset_id": preset_id,
                "preset_revision": preset_revision,
                "agent_provider_id": selection.agent_provider_id,
                "agent_provider_plugin_id": selection.agent_provider_plugin_id,
                "model_provider_id": selection.model_provider_id,
                "model_provider_plugin_id": selection.model_provider_plugin_id,
                "model_id": selection.model_id,
                "command_origin": "managed.http",
                "managed": origin.payload(),
                "binding_digest": facts.binding.digest,
                "binding": facts.binding.payload,
                "agent_authority_scope": facts.authority_scope.payload,
                "model_authority_scope": facts.model_authority_scope.payload,
                "preset_display_name": selection.preset_display_name,
                **(
                    {
                        "attachments": [_attachment_event_payload(item) for item in attachments],
                        "attachment_egress_confirmed": True,
                    }
                    if attachments
                    else {}
                ),
                **({"pending_input": pending_facts} if pending_facts is not None else {}),
            }
        ),
    )
    turn = session.turns.insert_queued(
        AgentSessionTurnRecord(
            turn_id=turn_brane.id,
            conversation_id=conversation_id,
            submitted_message_id=message.message_id,
            submitted_content_object_id=message.content_object_id,
            selection=selection,
            execution_profile=profile,
            attachments=attachments,
            attachment_egress_confirmed=attachment_egress_confirmed,
            state=AgentSessionTurnState.QUEUED,
            revision=1,
            command_origin="managed.http",
            accepted_event_id=accepted.id,
            accepted_event_sequence=accepted.sequence,
            latest_event_id=accepted.id,
            latest_event_sequence=accepted.sequence,
            reason_code="accepted",
            reason="Core durably accepted the managed turn.",
            created_at=timestamp,
            updated_at=timestamp,
        ),
        attachment_relation_ids=tuple(attachment_relation_ids),
    )
    lifecycle = initialize_agent_run_lifecycle_in_current_transaction(
        session=session,
        scope=scope,
        job_payload=agent_run_job_metadata_payload_for_initiator(
            agent_run_invocation_id=operation_id,
            initiator=facts.initiator,
            agent_provider_id=facts.agent_provider_id,
            agent_provider_plugin_id=facts.agent_provider_plugin_id,
            binding_digest=facts.binding.digest,
            agent_authority_scope_digest=facts.authority_scope.digest,
            execution_profile=profile,
        ),
        move_payload=agent_run_move_metadata_payload(
            agent_run_invocation_id=operation_id,
            agent_provider_id=facts.agent_provider_id,
            agent_provider_plugin_id=facts.agent_provider_plugin_id,
            model_provider_id=facts.model_provider_id,
            model_provider_plugin_id=facts.model_provider_plugin_id,
            selected_model_id=facts.selected_model_id,
            binding_digest=facts.binding.digest,
            model_authority_scope_digest=facts.model_authority_scope.digest,
            execution_profile=profile,
        ),
    )
    _record_turn_execution_relation(
        registry=registry,
        scope=scope,
        turn_id=turn.turn_id,
        job_id=lifecycle.job_id,
        run_id=lifecycle.run_id,
        move_id=lifecycle.move_id,
        actor_id=actor,
    )
    turn = claim_turn_in_current_transaction(
        transaction_scope=scope,
        turns=session.turns,
        events=session.events,
        record=turn,
        generation_id=origin_generation_id,
        timestamp=timestamp,
        actor_id=actor,
    )
    retained = node_registry(session).retain_attempt_authority(
        attempt_binding,
        owner=ManagedAgentAttemptOwner(session, job_id=lifecycle.job_id),
        credential_id=evidence_registration.credential_id,
        verifier_digest=evidence_registration.verifier_digest,
        actor_id=actor,
        scope=scope,
    )
    session.idempotency.complete(
        expected_reservation=reservation.record,
        scope=receipt_scope,
        idempotency_key=idempotency_key,
        selected_provider_id=selection.agent_provider_id,
        invocation_id=turn.turn_id,
        trace_event_id=accepted.id,
        trace_event_sequence=accepted.sequence,
        now=receipt_now,
    )
    session.require_participants(scope)
    return AcceptedManagedTurn(
        turn,
        False,
        facts,
        lifecycle,
        retained.authority_id,
        retained.revision,
    )


def require_managed_turn_facts(session, turn, *, authority, node_id):
    """Reject a mutable turn/receipt that no longer describes canonical admission."""
    origin, _ = read_managed_turn_receipt(session, turn, authority=authority, node_id=node_id)
    return origin


def read_managed_turn_receipt(session, turn, *, authority, node_id):
    ids = (turn.accepted_event_id, turn.latest_event_id)
    read = getattr(session.events, "get_events", None)
    event, latest = read(ids) if callable(read) else tuple(session.events.get_event(key) for key in ids)
    if (
        event is None
        or event.id != turn.accepted_event_id
        or event.event_type != AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE
        or event.source != AGENT_SESSION_TURN_EVENT_SOURCE
        or event.sequence != turn.accepted_event_sequence
        or event.actor_id != authority.principal_scope.principal_id
    ):
        raise ManagedTurnUnavailable("Managed acceptance provenance is unavailable.")
    try:
        origin = ManagedAgentRunOrigin.from_payload(event.payload["managed"])
        expected = {
            **authority.payload(),
            "node_id": node_id,
            "turn_id": turn.turn_id,
        }
        if any(origin.payload()[key] != value for key, value in expected.items()):
            raise ValueError
        for key in (
            "turn_id",
            "conversation_id",
            "submitted_message_id",
            "submitted_content_object_id",
            "execution_profile",
            "command_origin",
        ):
            if event.payload[key] != getattr(turn, key):
                raise ValueError
        for key in (
            "preset_id",
            "preset_revision",
            "preset_display_name",
            "agent_provider_id",
            "agent_provider_plugin_id",
            "model_provider_id",
            "model_provider_plugin_id",
            "model_id",
        ):
            if event.payload[key] != getattr(turn.selection, key):
                raise ValueError
        if (
            tuple(event.payload.get("attachments", ()))
            != tuple(_attachment_event_payload(item) for item in turn.attachments)
            or event.payload.get("attachment_egress_confirmed", False)
            != turn.attachment_egress_confirmed
            or turn.web_presenter_session_id is not None
            or turn.conversation_authority_agent_provider_id != turn.selection.agent_provider_id
            or turn.conversation_authority_agent_provider_plugin_id
            != turn.selection.agent_provider_plugin_id
            or turn.claimed_generation_id != origin.origin_generation_id
        ):
            raise ValueError
        expected_type = {
            "running": "kernel.conversation.turn.dispatch_started",
            "completed": "kernel.conversation.turn.completed",
            "failed": "kernel.conversation.turn.failed",
            "outcome_unknown": "kernel.conversation.turn.outcome_unknown",
            "cancelled": "kernel.conversation.turn.cancelled",
            "cancellation_requested": "kernel.conversation.turn.cancellation_requested",
        }.get(turn.state)
        if (
            latest is None
            or latest.id != turn.latest_event_id
            or latest.event_type != expected_type
            or latest.source != AGENT_SESSION_TURN_EVENT_SOURCE
            or latest.sequence != turn.latest_event_sequence
            or latest.sequence <= event.sequence
            or latest.payload["turn_id"] != turn.turn_id
            or latest.payload["conversation_id"] != turn.conversation_id
            or latest.payload["previous_revision"] != turn.revision - 1
        ):
            raise ValueError
        if (
            turn.state == "running"
            and latest.payload["generation_id"] != origin.origin_generation_id
        ):
            raise ValueError
        for key in (
            "agent_run_invocation_id",
            "job_id",
            "run_id",
            "move_id",
            "output_message_id",
            "output_content_object_id",
        ):
            if latest.payload.get(key) != getattr(turn, key):
                raise ValueError
    except KeyError, TypeError, ValueError:
        raise ManagedTurnUnavailable(
            "Managed turn projection differs from canonical facts."
        ) from None
    return origin, event
