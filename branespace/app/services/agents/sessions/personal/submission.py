"""Selected direct personal admission with the existing canonical turn contract."""

from contextlib import nullcontext

from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.services.agents.conversations.messages.content import PreparedMessageContent
from branespace.app.services.agents.routing.storage import (
    require_routing_admission,
    require_routing_replay,
    selected_route,
)
from branespace.app.services.agents.scheduling.admission import (
    complete_scheduled_submission,
    require_scheduled_replay,
    selected_schedule,
)
from branespace.app.services.agents.sessions.context.preset_selection import _selection_from_record
from branespace.app.services.agents.sessions.contracts.dtos import AgentSessionTurnSubmissionResult
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionBusy,
    AgentSessionConflict,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.inputs.admission import (
    PersonalPendingInputAdmission,
    accepted_submission,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_ACTOR_ID,
    AGENT_SESSION_TURN_PROFILE_NAMESPACE,
    AGENT_SESSION_TURN_SUBMIT_COMMAND,
    _command_origin,
    _duplicate_invocation_id,
    _idempotency_timestamps,
    _timestamp_milliseconds,
)
from branespace.app.services.agents.sessions.lifecycle.completion_graph import (
    _attachment_event_payload,
)
from branespace.app.services.agents.sessions.personal.acceptance import (
    TurnSubmissionReceipt,
    record_queued_turn,
)
from branespace.app.services.agents.sessions.personal.artifacts import require_attachments
from branespace.app.services.agents.sessions.personal.projections import require_session, turn_view
from branespace.app.services.agents.sessions.personal.storage import (
    SELECTED_SINGLE_MOVE_PROFILES,
    personal_turn_session,
)
from branespace.app.services.agents.sessions.personal.submission_command import new_text_turn_view
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetStatus,
    require_current_preset,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
    AgentSessionTurnValidationError,
    validate_agent_session_turn_attachments,
    validate_uuid,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.substrate.message_content import (
    message_content_bytes_from_text_blocks,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.agents.agent_run_composition_presets import read_preset_with_event
from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead


def current_selection(session, *, preset_id, preset_revision, model_id):
    record, latest = read_preset_with_event(session.presets, preset_id)
    if record is None:
        raise AgentSessionConflict("selected run profile is not current and active.")
    record = require_current_preset(record, latest)
    if (
        record.status is not AgentRunCompositionPresetStatus.ACTIVE
        or record.revision != preset_revision
    ):
        raise AgentSessionConflict("selected run profile is not current and active.")
    return _selection_from_record(record, model_id=model_id)


def submit_turn(
    service,
    *,
    session_id,
    preset_id,
    preset_revision,
    model_id,
    text_blocks,
    command_origin,
    authority_scope,
    idempotency_key,
    actor_id,
    attachments=(),
    attachment_egress_confirmed=False,
    pending_input_admission=None,
    routing_attempt_id=None,
    routing_parent_key=None,
):
    origin = _command_origin(command_origin)
    if actor_id != AGENT_SESSION_ACTOR_ID:
        raise AgentSessionConflict("Personal turn attribution is invalid.")
    session_id = validate_uuid("session_id", session_id)
    text_blocks = tuple(text_blocks)
    try:
        attachments = validate_agent_session_turn_attachments(
            attachments, attachment_egress_confirmed=attachment_egress_confirmed
        )
    except AgentSessionTurnValidationError as exc:
        raise AgentSessionConflict(str(exc)) from None
    execution_profile = (
        AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE
        if attachments
        else AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE
    )
    raw_input = message_content_bytes_from_text_blocks(text_blocks)
    content_id = ObjectId.from_bytes(raw_input)
    now = service._clock()
    timestamp = _timestamp_milliseconds(now)
    receipt_now, expires = _idempotency_timestamps(now)
    presenter_gate = (
        plugin_runtime_callback_gate() if pending_input_admission is not None else nullcontext()
    )
    with (
        presenter_gate,
        personal_turn_session(
            service._execution,
            profiles=SELECTED_SINGLE_MOVE_PROFILES,
            atomic=True,
            reservation_time=receipt_now,
            private_read=PersonalConversationRead(
                session_id,
                queue="submission" if pending_input_admission else None,
                model_preset_id=preset_id,
                input_id=(
                    pending_input_admission.record.input_id
                    if type(pending_input_admission) is PersonalPendingInputAdmission
                    and pending_input_admission.record.session_id == session_id
                    else None
                ),
            ),
        ) as context,
    ):
        session, transaction_scope = context.session, context.scope
        conversation = require_session(
            context, session_id, queued_submission=pending_input_admission is not None
        )
        selection = current_selection(
            session, preset_id=preset_id, preset_revision=preset_revision, model_id=model_id
        )
        route = selected_route(
            context,
            conversation=conversation,
            attempt_id=routing_attempt_id,
            session_id=session_id,
            selection=selection,
            family="agent.run.composition_preset.model_only.v1",
            content_id=content_id.value,
            key=idempotency_key,
        )
        scheduled = selected_schedule(
            context,
            home=service.app_home,
            session_id=session_id,
            key=idempotency_key,
            route=route,
            parent_key=routing_parent_key,
            selection=selection,
            content_id=content_id.value,
            family="ordinary",
            model_id=model_id,
        )
        if (route is not None or scheduled is not None) and pending_input_admission is not None:
            raise AgentSessionConflict("Routing and pending input admission cannot be combined.")
        queue_store = queue_record = None
        # A completed routing receipt replays before new target admission.
        if route is None and scheduled is None and pending_input_admission is None:
            session.intake.require_direct_submission_available(
                session_id, idempotency_key, scope=transaction_scope
            )
        elif pending_input_admission is not None:
            if type(pending_input_admission) is not PersonalPendingInputAdmission:
                raise AgentSessionConflict("Pending input admission is invalid.")
            presenter = pending_input_admission.require_submission_presenter(
                service,
                context,
                session_id=session_id,
                idempotency_key=idempotency_key,
                origin=origin,
                attachments=attachments,
                attachment_egress_confirmed=attachment_egress_confirmed,
            )
        scope = CommandIdempotencyScope(
            command_name=AGENT_SESSION_TURN_SUBMIT_COMMAND,
            command_origin=origin,
            authority_scope=authority_scope,
            profile_namespace=AGENT_SESSION_TURN_PROFILE_NAMESPACE,
            requested_provider_id=selection.agent_provider_id,
        )
        digest = command_idempotency_request_digest(
            scope=scope,
            payload={
                "session_id": session_id,
                "submitted_content_object_id": content_id.value,
                "execution_profile": execution_profile,
                "preset_id": selection.preset_id,
                "preset_revision": selection.preset_revision,
                "agent_provider_id": selection.agent_provider_id,
                "agent_provider_plugin_id": selection.agent_provider_plugin_id,
                "conversation_authority_agent_provider_id": selection.agent_provider_id,
                "conversation_authority_agent_provider_plugin_id": selection.agent_provider_plugin_id,
                "web_presenter_session_id": None,
                "model_provider_id": selection.model_provider_id,
                "model_provider_plugin_id": selection.model_provider_plugin_id,
                "model_id": selection.model_id,
                "attachments": [_attachment_event_payload(item) for item in attachments],
                "attachment_egress_confirmed": attachment_egress_confirmed,
            },
        )
        reservation = session.idempotency.reserve(
            scope=scope,
            idempotency_key=idempotency_key,
            request_digest=digest,
            selected_provider_id=selection.agent_provider_id,
            invocation_id=None,
            now=receipt_now,
            expires_at=expires,
        )
        if pending_input_admission is not None:
            # Reserve and accept share this transaction. Validate the current claim
            # after the reservation write, before interpreting even a duplicate.
            # A rejected handoff rolls the reservation back with the whole command.
            queue_store, queue_record = pending_input_admission.require_submission_claim(
                context,
                presenter,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=model_id,
                text_blocks=text_blocks,
                authority_scope=authority_scope,
            )
        duplicate_id = _duplicate_invocation_id(reservation)
        if duplicate_id is not None:
            require_routing_replay(route, duplicate_id)
            require_scheduled_replay(scheduled, duplicate_id)
            record = context.turns.require(duplicate_id)
            receipt = reservation.record
            if (
                record.conversation_id != session_id
                or record.command_origin != origin
                or record.execution_profile != execution_profile
                or record.attachments != attachments
                or record.attachment_egress_confirmed != attachment_egress_confirmed
                or record.selection != selection
                or record.submitted_content_object_id != content_id.value
                or receipt is None
                or (receipt.trace_event_id, receipt.trace_event_sequence)
                != (record.accepted_event_id, record.accepted_event_sequence)
            ):
                raise AgentSessionUnavailable("Turn submission receipt is inconsistent.")
            return AgentSessionTurnSubmissionResult(
                turn=turn_view(service, context, record), duplicate=True
            ), None
        if reservation.state is CommandIdempotencyReservationState.CONFLICT:
            raise AgentSessionConflict("idempotency key was already used for another turn.")
        if reservation.state is not CommandIdempotencyReservationState.RESERVED:
            raise AgentSessionUnavailable("turn submission idempotency is unavailable.")
        if conversation.archived:
            raise AgentSessionConflict("archived sessions cannot accept new turns.")
        if routing_attempt_id is not None:
            from branespace.app.services.extensions.management.skills.invocation import (
                explicit_skill_references,
            )

            if explicit_skill_references("\n".join(text_blocks)):
                raise AgentSessionConflict(
                    "Skills require an Agent Profile; the legacy single-move Profile cannot load them."
                )
        if scheduled is not None:
            session.intake.require_scheduled_submission_available(
                scheduled, route=route, scope=transaction_scope
            )
        elif route is not None:
            queue_store, queue_record = require_routing_admission(
                context, route, parent_key=routing_parent_key
            )
        # All profiles participate in the busy fence, independently of whether
        # this personal composition could ever execute the conflicting profile.
        if session.turns.active_for_conversation(session_id) is not None:
            raise AgentSessionBusy("this session already has a queued or running turn.")
        require_attachments(service, context, attachments)
        stored_input = PreparedMessageContent(raw_input)
        claim = (queue_store, queue_record) if queue_store is not None else None
        receipt_command = TurnSubmissionReceipt(
            session.idempotency,
            reservation.record,
            scope,
            idempotency_key,
            selection.agent_provider_id,
            receipt_now,
        )
        accepted = record_queued_turn(
            content_store=session.structured_content,
            registry=context.registry,
            transaction_scope=transaction_scope,
            events=session.events,
            turns=context.turns,
            session_id=session_id,
            selection=selection,
            conversation_authority_selection=selection,
            stored_input=stored_input,
            execution_profile=execution_profile,
            origin=origin,
            actor_id=actor_id,
            timestamp=timestamp,
            normalized_attachments=attachments,
            attachment_egress_confirmed=attachment_egress_confirmed,
            queued_claim=claim,
            submission_receipt=receipt_command,
        )
        record, linked = (accepted, None) if claim is None else accepted
        receipt_command.complete(record)
        complete_scheduled_submission(context, scheduled, record.turn_id)
        if route is not None:
            route = session.routing_attempts.advance(
                route, state="submitted", turn_id=record.turn_id, scope=transaction_scope
            )
        view = (
            new_text_turn_view(record, raw_input)
            if not record.attachments and record.submitted_content_object_id == content_id.value
            else turn_view(service, context, record)
        )
        result = AgentSessionTurnSubmissionResult(turn=view, duplicate=False)
    return accepted_submission(result, queue_record, linked, route=route), None
