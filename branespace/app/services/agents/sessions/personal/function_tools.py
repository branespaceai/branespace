"""Personal function-tool Profile intake on its selected Core transaction.

The foreground owner claims the turn atomically with acceptance. This composes
existing graph, ownership, receipt and lifecycle contracts; it grants no Run or
worker custody. Routing uses the existing atomic target receipt. Attachments retain exact private
ownership and explicit model-disclosure consent.
"""

from contextlib import ExitStack

from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.runtime.storage.managed_history import has_native_phase_reader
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
    accepted_submission,
    link_accepted_turn,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_ACTOR_ID,
    AGENT_SESSION_TURN_PROFILE_NAMESPACE,
    AGENT_SESSION_TURN_SUBMIT_COMMAND,
    _duplicate_invocation_id,
    _idempotency_timestamps,
    _timestamp_milliseconds,
)
from branespace.app.services.agents.sessions.lifecycle.completion_graph import (
    _attachment_event_payload,
)
from branespace.app.services.agents.sessions.personal import (
    submission_command as _submission_command,
)
from branespace.app.services.agents.sessions.personal.acceptance import (
    TurnSubmissionReceipt,
    record_queued_turn,
)
from branespace.app.services.agents.sessions.personal.artifacts import require_attachments
from branespace.app.services.agents.sessions.personal.projections import (
    inspect_turn,
    require_session,
    turn_view,
)
from branespace.app.services.agents.sessions.personal.storage import (
    SELECTED_FUNCTION_TOOL_PROFILES,
    personal_operation,
    personal_turn_session,
)
from branespace.app.services.agents.sessions.personal.submission_owner import (
    prepare_submission_owner,
)
from branespace.app.services.agents.tools.preparation.storage import profile_read_session
from branespace.app.services.extensions.management.skills.invocation import (
    explicit_skill_references,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnState,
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
    MessageContentValidationError,
    message_content_bytes_from_text_blocks,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.tools.agent.authority.scopes import (
    function_tool_profile_accepts_artifacts,
)


def submit_turn(
    service,
    *,
    profile,
    session_id,
    text_blocks,
    generation_id,
    idempotency_key,
    web_roles=None,
    attachments=(),
    attachment_egress_confirmed=False,
    routing_attempt_id=None,
    routing_parent_key=None,
    remote_admission=None,
    pending_input_request=None,
):
    from branespace.app.services.agents.sessions.lifecycle.submission import (
        claim_turn_in_current_transaction,
        require_explicit_skills,
    )

    execution_profile = profile.record.document.execution_profile
    if profile.home != service.app_home or execution_profile not in SELECTED_FUNCTION_TOOL_PROFILES:
        raise AgentSessionConflict("function-tool turn selection is invalid.")
    try:
        attachments = validate_agent_session_turn_attachments(
            attachments, attachment_egress_confirmed=attachment_egress_confirmed
        )
    except AgentSessionTurnValidationError as exc:
        raise AgentSessionConflict("function-tool turn attachments are invalid.") from exc
    if not function_tool_profile_accepts_artifacts(execution_profile, bool(attachments)):
        raise AgentSessionConflict("function-tool profile does not admit these attachments.")
    session_id = validate_uuid("session_id", session_id)
    generation_id = validate_uuid("generation_id", generation_id)
    remote = remote_admission is not None
    if remote:
        from branespace.app.services.governance.remote_channels.control import _ChannelTurnAdmission

        if (
            type(remote_admission) is not _ChannelTurnAdmission
            or web_roles is not None
            or attachments
            or attachment_egress_confirmed
            or routing_attempt_id is not None
            or pending_input_request is not None
            or idempotency_key != remote_admission.idempotency_key
        ):
            raise AgentSessionConflict("remote turn selection is invalid.")
        remote_admission.require_selection(
            home=service.app_home,
            session_id=session_id,
            preset_id=profile.record.preset_id,
            preset_revision=profile.record.revision,
            text_blocks=text_blocks,
        )
    actor = AGENT_SESSION_ACTOR_ID if not remote else remote_admission.binding.actor_id
    origin = "remote.channel" if remote else "local.cli" if web_roles is None else "local.http"
    presenter = None if web_roles is None else web_roles._surface.presenter_session_id
    authority_scope = remote_admission.authority_scope if remote else f"app_home:{service.app_home}"
    if web_roles is not None and (
        web_roles.profile is not profile
        or web_roles._surface.command_origin != origin
        or web_roles._surface.authority_scope != authority_scope
        or presenter is None
    ):
        raise AgentSessionConflict("function-tool Web turn preparation is invalid.")
    if presenter is not None:
        presenter = validate_uuid("web_presenter_session_id", presenter)
    preparation = profile if web_roles is None else web_roles
    # Acceptance below opens personal_turn_session and proves selected storage
    # and local identity there. An earlier readiness-only visit proves no part
    # of the later claim and needlessly repeats its admission.
    service._require_source_contract()
    owner = prepare_submission_owner(
        execution=service._execution,
        profile=profile,
        preparation=preparation,
        remote=remote,
    )
    if owner is None and web_roles is None:
        preparation.require_current()
    text_blocks = tuple(text_blocks)
    try:
        raw_input = message_content_bytes_from_text_blocks(text_blocks)
        content_id = ObjectId.from_bytes(raw_input)
    except MessageContentValidationError as exc:
        raise AgentSessionConflict("message content is invalid.") from exc
    selection = _selection_from_record(profile.record, model_id=None)
    receipt_scope = CommandIdempotencyScope(
        command_name=AGENT_SESSION_TURN_SUBMIT_COMMAND,
        command_origin=origin,
        authority_scope=authority_scope,
        profile_namespace=AGENT_SESSION_TURN_PROFILE_NAMESPACE,
        requested_provider_id=selection.agent_provider_id,
    )
    digest = command_idempotency_request_digest(
        scope=receipt_scope,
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
            "web_presenter_session_id": presenter,
            "model_provider_id": selection.model_provider_id,
            "model_provider_plugin_id": selection.model_provider_plugin_id,
            "model_id": selection.model_id,
            "attachments": [_attachment_event_payload(item) for item in attachments],
            "attachment_egress_confirmed": attachment_egress_confirmed,
        },
    )
    now = service._clock()
    timestamp = _timestamp_milliseconds(now)
    receipt_now, expires = _idempotency_timestamps(now)
    skill_text = "\n".join(text_blocks)
    check_skills = not remote and bool(explicit_skill_references(skill_text))
    with personal_operation("function-tool turn could not be accepted."):
        # The fixed CLI command does not read the skill catalog.
        if not check_skills and _submission_command.eligible(
            owner,
            profile,
            caller=globals(),
            originals=_SUBMISSION_ORIGINALS,
            remote=remote,
            web_roles=web_roles,
            attachments=attachments,
            attachment_egress_confirmed=attachment_egress_confirmed,
            routing_attempt_id=routing_attempt_id,
            idempotency_key=idempotency_key,
        ):
            owned = _submission_command.try_submission(
                owner,
                profile,
                caller=globals(),
                originals=_SUBMISSION_ORIGINALS,
                session_id=session_id,
                selection=selection,
                execution_profile=execution_profile,
                actor=actor,
                timestamp=timestamp,
                generation_id=generation_id,
                receipt_scope=receipt_scope,
                idempotency_key=idempotency_key,
                digest=digest,
                receipt_now=receipt_now,
                expires=expires,
                text_blocks=text_blocks,
                content_id=content_id,
            )
            if owned is not None:
                return owned
            # The prospective owner proved zero writes and completed cleanup.
            # Reacquire ordinary inputs; no fact or scope crosses this fallback.
            owner = prepare_submission_owner(
                execution=service._execution,
                profile=profile,
                preparation=preparation,
                remote=remote,
            )
        if owner is None:
            publication = profile.agent.generation._publication_metadata
            if publication is None:
                with profile_read_session(profile.home, profile.agent.generation) as source:
                    expected_history = source.history.current()
            else:
                # The acceptance writer below proves the original publication's
                # history; a preliminary read must not silently adopt a new one.
                expected_history = publication.history
        else:
            expected_history = owner.history
        with (
            plugin_runtime_callback_gate(),
            # Remote route projection writes are outside the admitted personal
            # command program; they retain their original ordinary writer.
            (
                personal_turn_session(
                    service._execution,
                    profiles=(execution_profile,),
                    admitted_writer=not remote,
                    atomic=not remote,
                    reservation_time=receipt_now,
                    observations=None if web_roles is None else web_roles._observations,
                )
                if owner is None
                else owner.transaction(execution_profile=execution_profile)
            ) as context,
            ExitStack() as before_commit,
        ):
            session, scope = context.session, context.scope
            # Remote intake has its own route custody. It cannot grant the local
            # background worker permission to claim this origin.
            turns = session.turns if remote else context.turns
            session.require_participants(scope)
            session.history.require_current(expected_history, scope=scope)
            conversation = (
                require_session(context, session_id, queued_submission=True)
                if pending_input_request is not None
                else require_session(context, session_id)
            )
            if remote:
                from branespace.kernel.domain.agents.sessions.session_turns import (
                    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
                )

                authority = remote_admission.require_in_session(session, scope)
                admitted = authority.admission(
                    remote_admission.binding.route_id, remote_admission.message.external_id
                )
                if admitted is not None:
                    original = session.events.get_event(admitted["result_event_id"])
                    record = (
                        None
                        if original is None
                        else inspect_turn(service, context, original.payload.get("turn_id"))
                    )
                    if (
                        original is None
                        or original.event_type != AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE
                        or record is None
                        or record.accepted_event_id != original.id
                        or record.conversation_id != session_id
                        or record.command_origin != origin
                        or record.selection != selection
                        or record.submitted_content_object_id != content_id.value
                    ):
                        raise AgentSessionConflict("remote input identity is already in use.")
                    remote_admission.record_in_session(
                        session, scope, now=now, result_event_id=original.id
                    )
                    return AgentSessionTurnSubmissionResult(
                        turn=turn_view(service, context, record), duplicate=True
                    ), None
            route = selected_route(
                context,
                conversation=None if remote else conversation,
                attempt_id=routing_attempt_id,
                session_id=session_id,
                selection=selection,
                family="agent.run.composition_preset.sequential_function_tools_trusted_host.v1",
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
                family="function_tools",
            )
            queue_store = queue_record = None
            if pending_input_request is not None:
                from branespace.app.services.agents.sessions.inputs.admission import (
                    require_function_tool_input,
                )

                if route is not None or scheduled is not None:
                    raise AgentSessionConflict("Pending Agent input cannot borrow another intake.")
                queue_store, queue_record = require_function_tool_input(
                    context,
                    request=pending_input_request,
                    roles=web_roles,
                    session_id=session_id,
                    text_blocks=text_blocks,
                    attachments=attachments,
                    attachment_egress_confirmed=attachment_egress_confirmed,
                    idempotency_key=idempotency_key,
                )
            elif route is None and scheduled is None:
                session.intake.require_direct_submission_available(
                    session_id, idempotency_key, scope=scope
                )
            final_web_check = (
                owner is None
                and web_roles is not None
                and not remote
                and not attachments
                and web_roles._surface.remote is None
                and web_roles._observations is not None
                and has_native_phase_reader(service._execution.provider)
                and _submission_command.original_submission_program(
                    globals(), _SUBMISSION_ORIGINALS
                )
            )
            if final_web_check:
                # The reservation, graph and claim are private to this writer.
                # The same full live binding check governs every exit, including
                # replay and exceptions, before commit or exposure of any view.
                web_roles._observations.require_input_current(session)
                before_commit.callback(
                    preparation.require_current, _storage_session=session, _transaction_scope=scope
                )
                preparation._scope._run_while_active(
                    lambda: preparation._require_context_current(
                        storage_session=session, preliminary=True
                    )
                )
            elif owner is None:
                preparation.require_current(
                    **(
                        {}
                        if web_roles is None
                        else {
                            "_storage_session": session,
                            "_transaction_scope": scope,
                        }
                    )
                )
            if session.agent_profile_presets.get(selection.preset_id) != profile.record:
                raise AgentSessionConflict(
                    "function-tool run profile changed before turn acceptance."
                )
            reservation = session.idempotency.reserve(
                scope=receipt_scope,
                idempotency_key=idempotency_key,
                request_digest=digest,
                selected_provider_id=selection.agent_provider_id,
                invocation_id=None,
                now=receipt_now,
                expires_at=expires,
            )
            duplicate_id = _duplicate_invocation_id(reservation)
            if duplicate_id is not None:
                require_routing_replay(route, duplicate_id)
                require_scheduled_replay(scheduled, duplicate_id)
                record = inspect_turn(service, context, duplicate_id)
                receipt = reservation.record
                if (
                    record.conversation_id != session_id
                    or record.command_origin != origin
                    or record.execution_profile != execution_profile
                    or record.web_presenter_session_id != presenter
                    or record.attachments != attachments
                    or record.attachment_egress_confirmed != attachment_egress_confirmed
                    or record.selection != selection
                    or record.submitted_content_object_id != content_id.value
                    or receipt is None
                    or (receipt.trace_event_id, receipt.trace_event_sequence)
                    != (record.accepted_event_id, record.accepted_event_sequence)
                ):
                    raise AgentSessionUnavailable("Turn submission receipt is inconsistent.")
                if remote:
                    remote_admission.record_in_session(
                        session, scope, now=now, result_event_id=record.accepted_event_id
                    )
                return AgentSessionTurnSubmissionResult(
                    turn=turn_view(service, context, record), duplicate=True
                ), None
            if reservation.state is CommandIdempotencyReservationState.CONFLICT:
                raise AgentSessionConflict("idempotency key was already used for another turn.")
            if reservation.state is not CommandIdempotencyReservationState.RESERVED:
                raise AgentSessionUnavailable("turn submission idempotency is unavailable.")
            if conversation.archived:
                raise AgentSessionConflict("archived session cannot accept a new turn.")
            if scheduled is not None:
                session.intake.require_scheduled_submission_available(
                    scheduled, route=route, scope=scope
                )
            elif route is not None:
                queue_store, queue_record = require_routing_admission(
                    context, route, parent_key=routing_parent_key
                )
            if session.turns.active_for_conversation(session_id) is not None:
                raise AgentSessionBusy("this session already has a queued or running turn.")
            # Replays keep their accepted selection. Check new requests only,
            # under the same writer as the receipt, turn and any queue claim.
            if check_skills:
                require_explicit_skills(
                    skill_text, home=profile.home, roots=profile.source_roots, storage=session
                )
            require_attachments(service, context, attachments)
            stored = PreparedMessageContent(raw_input)
            claim = (queue_store, queue_record) if queue_store is not None and not remote else None
            receipt_command = TurnSubmissionReceipt(
                session.idempotency,
                reservation.record,
                receipt_scope,
                idempotency_key,
                selection.agent_provider_id,
                receipt_now,
            )
            accepted = record_queued_turn(
                content_store=session.structured_content,
                registry=context.registry,
                transaction_scope=scope,
                events=session.events,
                turns=turns,
                session_id=session_id,
                selection=selection,
                conversation_authority_selection=selection,
                stored_input=stored,
                execution_profile=execution_profile,
                origin=origin,
                actor_id=actor,
                timestamp=timestamp,
                normalized_attachments=attachments,
                attachment_egress_confirmed=attachment_egress_confirmed,
                web_presenter_session_id=presenter,
                queued_claim=claim,
                submission_receipt=receipt_command,
            )
            record, linked = (accepted, None) if claim is None else accepted
            if remote:
                remote_admission.record_in_session(
                    session, scope, now=now, result_event_id=record.accepted_event_id
                )
            if remote and queue_store is not None and route is None:
                linked = link_accepted_turn(queue_store, queue_record, record)
            receipt_command.complete(record)
            complete_scheduled_submission(context, scheduled, record.turn_id)
            if route is not None:
                route = session.routing_attempts.advance(
                    route, state="submitted", turn_id=record.turn_id, scope=scope
                )
                if remote and queue_store is not None:
                    linked = link_accepted_turn(queue_store, queue_record, record)
            record = claim_turn_in_current_transaction(
                transaction_scope=scope,
                turns=turns,
                events=session.events,
                record=record,
                generation_id=generation_id,
                timestamp=timestamp,
                actor_id=actor,
            )
            if owner is None and not final_web_check:
                preparation.require_current(
                    **(
                        {}
                        if web_roles is None
                        else {
                            "_storage_session": session,
                            "_transaction_scope": scope,
                        }
                    )
                )
            session.require_participants(scope)
            view = (
                _submission_command.new_text_turn_view(record, raw_input)
                if not remote
                and not record.attachments
                and (
                    owner is not None
                    or web_roles is not None
                    and getattr(context.registry, "supports_linked_content", lambda *_: False)(
                        scope, session.structured_content
                    )
                )
                and record.state is AgentSessionTurnState.RUNNING
                and record.output_message_id is None
                and record.submitted_content_object_id == content_id.value
                and _submission_command.original_submission_program(
                    globals(), _SUBMISSION_ORIGINALS
                )
                else turn_view(service, context, record)
            )
            result = AgentSessionTurnSubmissionResult(turn=view, duplicate=False)
    return accepted_submission(result, queue_record, linked, route=route), record


# Capture the standard program at module load, before any caller substitution.

_SUBMISSION_ORIGINALS = tuple(
    (name, globals()[name])
    for name in (
        "record_queued_turn",
        "PreparedMessageContent",
        "require_attachments",
        "require_session",
        "inspect_turn",
        "turn_view",
        "selected_route",
        "selected_schedule",
    )
)
