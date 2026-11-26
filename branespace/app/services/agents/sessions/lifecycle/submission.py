"""Shared application transaction for durable conversation-turn acceptance."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.services.agents.conversations.messages.message_graph import (
    MessageGraphWriteError,
    prepare_text_blocks_content,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.app.services.agents.sessions.context.preset_selection import (
    _conversation_authority_selection_for_sequential_turn,
    _selection_from_record,
)
from branespace.app.services.agents.sessions.contracts.dtos import AgentSessionTurnSubmissionResult
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionBusy,
    AgentSessionConflict,
    AgentSessionError,
    AgentSessionOutcomeUnknown,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle import commands
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _SESSION_OPERATION_ERRORS,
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
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.app.services.agents.sessions.personal.artifacts import require_attachments
from branespace.app.services.agents.sessions.personal.projections import require_session, turn_view
from branespace.app.services.agents.sessions.personal.storage import (
    SELECTED_FUNCTION_TOOL_PROFILES,
    PersonalTurnAccess,
    PersonalTurnSession,
)
from branespace.app.services.extensions.management.skills.catalog import installed_skills_in_session
from branespace.app.services.extensions.management.skills.invocation import (
    explicit_skill_references,
    resolve_explicit_skills,
)
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetStatus,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    sequential_preset_family,
)
from branespace.kernel.domain.agents.routing.attempts import RoutingAttemptConflict
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict
from branespace.kernel.domain.agents.sessions.session_run_limits import (
    SequentialConversationRunLimits,
    captured_run_limits,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnAttachment,
    AgentSessionTurnRecord,
    AgentSessionTurnValidationError,
    turn_event_payload,
    validate_agent_session_turn_attachments,
    validate_uuid,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.governance.computer_delegation_policy import (
    ComputerDelegationPolicyDenied,
)
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.substrate.message_content import (
    MessageContentValidationError,
    message_content_bytes_from_text_blocks,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.tools.agent.authority.scopes import (
    function_tool_profile_accepts_artifacts,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError


def submit_function_tool_cli_turn(
    *,
    service,
    profile,
    session_id,
    text_blocks,
    generation_id,
    idempotency_key,
    attachments=(),
    attachment_egress_confirmed=False,
) -> tuple[AgentSessionTurnSubmissionResult, AgentSessionTurnRecord | None]:
    """Accept and claim one exact prepared Profile on its foreground owner.

    A duplicate returns inspection only, with no claim for another execution.
    Initial consent, grants and Run admission remain separate prerequisites.
    """
    return _submit_function_tool_turn(
        service=service,
        profile=profile,
        session_id=session_id,
        text_blocks=text_blocks,
        generation_id=generation_id,
        idempotency_key=idempotency_key,
        attachments=attachments,
        attachment_egress_confirmed=attachment_egress_confirmed,
    )


def submit_function_tool_web_turn(
    *,
    service,
    roles,
    session_id,
    text_blocks,
    generation_id,
    idempotency_key,
    attachments=(),
    attachment_egress_confirmed=False,
    _routing_attempt_id=None,
    _routing_parent_key=None,
    _pending_input_request=None,
) -> tuple[AgentSessionTurnSubmissionResult, AgentSessionTurnRecord | None]:
    """Accept and claim using the presenter's exact host-owned live preparation."""
    from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
        FunctionToolRunRolesUnavailable,
        PreparedFunctionToolRunRoles,
    )

    if (
        type(roles) is not PreparedFunctionToolRunRoles
        or roles._surface.command_origin != LOCAL_HTTP_COMMAND_ORIGIN
        or roles._surface.presenter_session_id is None
    ):
        raise AgentSessionConflict("function-tool Web turn preparation is invalid.")
    try:
        return _submit_function_tool_turn(
            service=service,
            profile=roles.profile,
            session_id=session_id,
            text_blocks=text_blocks,
            generation_id=generation_id,
            idempotency_key=idempotency_key,
            web_roles=roles,
            attachments=attachments,
            attachment_egress_confirmed=attachment_egress_confirmed,
            _routing_attempt_id=_routing_attempt_id,
            _routing_parent_key=_routing_parent_key,
            _pending_input_request=_pending_input_request,
        )
    except FunctionToolRunRolesUnavailable:
        raise AgentSessionConflict(
            "function-tool Web presenter or run profile changed before turn acceptance."
        ) from None


def submit_function_tool_remote_turn(*, service, profile, admission, generation_id):
    """One exact paired intake, atomically joined to its original canonical turn."""
    from branespace.app.services.agents.tools.preparation.profile import PreparedFunctionToolProfile
    from branespace.app.services.governance.remote_channels.control import _ChannelTurnAdmission

    if (
        type(service) is not commands.AgentSessionService
        or type(profile) is not PreparedFunctionToolProfile
        or type(admission) is not _ChannelTurnAdmission
    ):
        raise AgentSessionConflict("remote turn preparation is invalid.")
    from branespace.app.services.agents.sessions.personal.function_tools import submit_turn

    with profile.mounted_runtime.open_operation_scope() as operation:
        return operation._run_while_active(
            lambda: submit_turn(
                service,
                profile=profile,
                session_id=admission.binding.session_id,
                text_blocks=(admission.message.text,),
                generation_id=generation_id,
                idempotency_key=admission.idempotency_key,
                remote_admission=admission,
            )
        )


def _submit_function_tool_turn(
    *,
    service,
    profile,
    session_id,
    text_blocks,
    generation_id,
    idempotency_key,
    web_roles=None,
    attachments=(),
    attachment_egress_confirmed=False,
    _routing_attempt_id=None,
    _routing_parent_key=None,
    _pending_input_request=None,
):
    from branespace.app.services.agents.tools.preparation.profile import (
        FunctionToolProfileUnavailable,
        PreparedFunctionToolProfile,
    )

    if (
        type(service) is not commands.AgentSessionService
        or type(profile) is not PreparedFunctionToolProfile
    ):
        raise AgentSessionConflict("function-tool turn preparation is invalid.")
    try:
        attachments = validate_agent_session_turn_attachments(
            attachments, attachment_egress_confirmed=attachment_egress_confirmed
        )
    except AgentSessionTurnValidationError as exc:
        raise AgentSessionConflict("function-tool turn attachments are invalid.") from exc
    text_blocks = tuple(text_blocks)
    try:
        with profile.mounted_runtime.open_operation_scope() as operation:
            if (
                profile.record.document.execution_profile in SELECTED_FUNCTION_TOOL_PROFILES
                and isinstance(idempotency_key, str)
                and (
                    _pending_input_request is not None
                    or _routing_attempt_id is not None
                    or (
                        _routing_attempt_id is None
                        and not idempotency_key.startswith(("pending-input-", "routed-turn-"))
                    )
                )
                and all(type(block) is str for block in text_blocks)
                and not explicit_skill_references("\n".join(text_blocks))
            ):
                from branespace.app.services.agents.sessions.personal.function_tools import (
                    submit_turn as selected_submit,
                )

                return operation._run_while_active(
                    lambda: selected_submit(
                        service,
                        profile=profile,
                        session_id=session_id,
                        text_blocks=text_blocks,
                        generation_id=generation_id,
                        idempotency_key=idempotency_key,
                        web_roles=web_roles,
                        attachments=attachments,
                        attachment_egress_confirmed=attachment_egress_confirmed,
                        routing_attempt_id=_routing_attempt_id,
                        routing_parent_key=_routing_parent_key,
                        pending_input_request=_pending_input_request,
                    )
                )
            if _pending_input_request is not None:
                raise AgentSessionConflict("Pending Agent profile is not supported by this owner.")
            return operation._run_while_active(
                lambda: _submit_turn(
                    service,
                    session_id=session_id,
                    preset_id=profile.record.preset_id,
                    preset_revision=profile.record.revision,
                    model_id=None,
                    text_blocks=text_blocks,
                    attachments=attachments,
                    attachment_egress_confirmed=attachment_egress_confirmed,
                    command_origin=(
                        LOCAL_CLI_COMMAND_ORIGIN if web_roles is None else LOCAL_HTTP_COMMAND_ORIGIN
                    ),
                    authority_scope=f"app_home:{service.app_home}",
                    idempotency_key=idempotency_key,
                    web_presenter_session_id=(
                        None if web_roles is None else web_roles._surface.presenter_session_id
                    ),
                    _function_tool_profile=profile,
                    _function_tool_web_roles=web_roles,
                    _function_tool_generation_id=generation_id,
                    _routing_attempt_id=_routing_attempt_id,
                    _routing_parent_key=_routing_parent_key,
                )
            )
    except FunctionToolProfileUnavailable:
        raise AgentSessionConflict(
            "function-tool run profile changed before turn acceptance."
        ) from None


def _submit_turn(
    service,
    *,
    session_id: str,
    preset_id: str,
    preset_revision: str,
    sequential_preset_id: str | None = None,
    sequential_preset_revision: str | None = None,
    run_defaults=None,
    web_presenter_session_id: str | None = None,
    web_presenter_preacceptance: Callable[[SequentialConversationRunLimits], None] | None = None,
    model_id: str | None,
    text_blocks: Sequence[str],
    attachments: Sequence[AgentSessionTurnAttachment] = (),
    attachment_egress_confirmed: bool = False,
    command_origin: str,
    authority_scope: str,
    idempotency_key: str,
    actor_id: str | None = AGENT_SESSION_ACTOR_ID,
    _function_tool_profile=None,
    _function_tool_web_roles=None,
    _function_tool_generation_id=None,
    _routing_attempt_id=None,
    _routing_parent_key=None,
    _pending_input_admission=None,
) -> tuple[AgentSessionTurnSubmissionResult, AgentSessionTurnRecord | None]:
    from branespace.app.services.agents.sessions.personal.storage import personal_operation
    from branespace.app.services.agents.sessions.personal.submission import (
        submit_turn as selected_submit,
    )

    linked_key = isinstance(idempotency_key, str) and idempotency_key.startswith(
        ("pending-input-", "routed-turn-", "scheduled-")
    )
    plain = (
        sequential_preset_id is None
        and sequential_preset_revision is None
        and run_defaults is None
        and web_presenter_session_id is None
        and web_presenter_preacceptance is None
        and _function_tool_profile is None
        and _function_tool_web_roles is None
        and _function_tool_generation_id is None
        and (
            _routing_attempt_id is None
            or actor_id == AGENT_SESSION_ACTOR_ID
            or not service._execution._legacy_allowed
        )
    )
    if plain and (
        not linked_key
        or _pending_input_admission is not None
        or _routing_attempt_id is not None
        or (isinstance(idempotency_key, str) and idempotency_key.startswith("scheduled-"))
    ):
        service._require_ready()
        service._require_source_contract()
        with personal_operation("durable turn could not be accepted."):
            return selected_submit(
                service,
                session_id=session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=model_id,
                text_blocks=text_blocks,
                command_origin=command_origin,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                actor_id=actor_id,
                attachments=attachments,
                attachment_egress_confirmed=attachment_egress_confirmed,
                pending_input_admission=_pending_input_admission,
                routing_attempt_id=_routing_attempt_id,
                routing_parent_key=_routing_parent_key,
            )
    if _pending_input_admission is not None:
        raise AgentSessionConflict("Pending input profile is not supported by this owner.")
    # Linked intake keeps its existing atomic routing/pending/schedule owner.
    # Only the host-admitted complete legacy composition can enter this path.
    service._execution.require_legacy()

    origin = _command_origin(command_origin)
    session_id = validate_uuid("session_id", session_id)
    try:
        run_limits = None if run_defaults is None else captured_run_limits(run_defaults)
        if run_limits is not None and (
            sequential_preset_id is None or _function_tool_profile is not None
        ):
            raise AgentSessionTurnValidationError("Captured Run limits require an Agent turn.")
        if (
            run_limits is not None
            and run_limits.response_operators is not None
            and origin != LOCAL_HTTP_COMMAND_ORIGIN
        ):
            raise AgentSessionTurnValidationError(
                "Conversation response filters require a trusted Web presenter."
            )
    except AgentSessionTurnValidationError as exc:
        raise AgentSessionConflict(str(exc)) from None
    service._require_ready()
    service._require_source_contract()
    function_tools = _function_tool_profile is not None
    function_tool_preparation = _function_tool_profile
    if _function_tool_web_roles is not None:
        from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
            PreparedFunctionToolRunRoles,
        )

        if (
            type(_function_tool_web_roles) is not PreparedFunctionToolRunRoles
            or not function_tools
            or _function_tool_web_roles.profile is not _function_tool_profile
            or origin != LOCAL_HTTP_COMMAND_ORIGIN
            or _function_tool_web_roles._surface.command_origin != origin
            or web_presenter_session_id is None
            or _function_tool_web_roles._surface.presenter_session_id != web_presenter_session_id
            or _function_tool_web_roles._surface.authority_scope != authority_scope
            or web_presenter_preacceptance is not None
        ):
            raise AgentSessionConflict("function-tool Web turn preparation is invalid.")
        function_tool_preparation = _function_tool_web_roles
    elif function_tools and origin == LOCAL_HTTP_COMMAND_ORIGIN:
        raise AgentSessionConflict("function-tool Web turn preparation is required.")
    if function_tools:
        if (
            origin not in (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN)
            or _function_tool_profile.home != service.app_home
            or model_id is not None
            or sequential_preset_id is not None
            or sequential_preset_revision is not None
            or (
                origin == LOCAL_CLI_COMMAND_ORIGIN
                and (
                    web_presenter_session_id is not None or web_presenter_preacceptance is not None
                )
            )
            or actor_id != AGENT_SESSION_ACTOR_ID
        ):
            raise AgentSessionConflict("function-tool turn selection is invalid.")
        _function_tool_generation_id = validate_uuid("generation_id", _function_tool_generation_id)
        # Exact Web roles include the full Profile rebind and presenter checks.
        # Reuse that one check at each acceptance fence, never a caller callback.
        function_tool_preparation.require_current()
        model_only_selection = _selection_from_record(_function_tool_profile.record, model_id=None)
    else:
        if _function_tool_generation_id is not None:
            raise AgentSessionConflict("function-tool turn selection is incomplete.")
        model_only_selection = service._selection_from_current_preset(
            preset_id=preset_id,
            preset_revision=preset_revision,
            model_id=model_id,
        )
    selection = model_only_selection
    conversation_authority_selection = model_only_selection
    sequential_selected = sequential_preset_id is not None
    if sequential_selected != (sequential_preset_revision is not None):
        raise AgentSessionConflict("sequential run profile selection is incomplete.")
    presenter_binding_allowed = (
        sequential_selected or function_tools
    ) and origin == LOCAL_HTTP_COMMAND_ORIGIN
    if web_presenter_session_id is None:
        if presenter_binding_allowed:
            raise AgentSessionConflict("trusted Web Shell presenter session selection is required.")
    elif not presenter_binding_allowed:
        raise AgentSessionConflict(
            "Web presenter session selection is valid only for local HTTP sequential turns."
        )
    else:
        try:
            web_presenter_session_id = validate_uuid(
                "web_presenter_session_id",
                web_presenter_session_id,
            )
        except AgentSessionTurnValidationError as exc:
            raise AgentSessionConflict(str(exc)) from None
    if web_presenter_preacceptance is not None and not presenter_binding_allowed:
        raise AgentSessionConflict(
            "Web presenter preacceptance is valid only for local HTTP sequential turns."
        )
    if sequential_selected:
        selection, _ = service._selection_from_current_sequential_preset(
            preset_id=sequential_preset_id,
            preset_revision=sequential_preset_revision,
            model_id=model_id,
        )
        conversation_authority_selection = _conversation_authority_selection_for_sequential_turn(
            model_only_selection=model_only_selection,
            sequential_selection=selection,
        )
    try:
        normalized_attachments = validate_agent_session_turn_attachments(
            attachments,
            attachment_egress_confirmed=attachment_egress_confirmed,
        )
    except AgentSessionTurnValidationError as exc:
        raise AgentSessionConflict(str(exc)) from None
    execution_profile = (
        (
            AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE
            if normalized_attachments
            else AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE
        )
        if sequential_selected
        else (
            AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE
            if normalized_attachments
            else AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE
        )
    )
    if function_tools:
        execution_profile = _function_tool_profile.record.document.execution_profile
        if not function_tool_profile_accepts_artifacts(
            execution_profile, bool(normalized_attachments)
        ):
            raise AgentSessionConflict("Attachments require the exact contextual tool Profile.")
    try:
        text_blocks = tuple(text_blocks)
        input_object_id = ObjectId.from_bytes(message_content_bytes_from_text_blocks(text_blocks))
    except MessageContentValidationError as exc:
        raise AgentSessionConflict("message content is invalid.") from exc

    now_value = service._clock()
    timestamp = _timestamp_milliseconds(now_value)
    idempotency_now, expires_at = _idempotency_timestamps(now_value)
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
            "submitted_content_object_id": input_object_id.value,
            "execution_profile": execution_profile,
            "preset_id": selection.preset_id,
            "preset_revision": selection.preset_revision,
            "agent_provider_id": selection.agent_provider_id,
            "agent_provider_plugin_id": selection.agent_provider_plugin_id,
            "conversation_authority_agent_provider_id": (
                conversation_authority_selection.agent_provider_id
            ),
            "conversation_authority_agent_provider_plugin_id": (
                conversation_authority_selection.agent_provider_plugin_id
            ),
            "web_presenter_session_id": web_presenter_session_id,
            "model_provider_id": selection.model_provider_id,
            "model_provider_plugin_id": selection.model_provider_plugin_id,
            "model_id": selection.model_id,
            "attachments": [_attachment_event_payload(item) for item in normalized_attachments],
            "attachment_egress_confirmed": attachment_egress_confirmed,
            **({"run_defaults": run_limits.request_defaults()} if run_limits is not None else {}),
        },
    )

    try:
        with plugin_runtime_callback_gate(), service._execution.provider.session() as storage:
            events = storage.events
            registry = storage.brane_commands
            idempotency = storage.idempotency
            with runtime_currentness_transaction(storage) as transaction_scope:
                storage.require_participants(transaction_scope)
                principal_scope = require_personal_scope(storage)
                turns = PersonalTurnAccess(
                    storage.personal_turns, principal_scope, (execution_profile,), transaction_scope
                )
                context = PersonalTurnSession(
                    storage, transaction_scope, principal_scope, turns, registry
                )
                conversation = require_session(context, session_id)
                reservation = idempotency.reserve(
                    scope=scope,
                    idempotency_key=idempotency_key,
                    request_digest=digest,
                    selected_provider_id=selection.agent_provider_id,
                    invocation_id=None,
                    now=idempotency_now,
                    expires_at=expires_at,
                )
                duplicate_id = _duplicate_invocation_id(reservation)
                if duplicate_id is not None:
                    duplicate = turns.get(duplicate_id)
                    receipt = reservation.record
                    if (
                        duplicate is None
                        or duplicate.conversation_id != session_id
                        or duplicate.command_origin != origin
                        or duplicate.execution_profile != execution_profile
                        or duplicate.selection != selection
                        or duplicate.submitted_content_object_id != input_object_id.value
                        or duplicate.attachments != normalized_attachments
                        or duplicate.attachment_egress_confirmed != attachment_egress_confirmed
                        or duplicate.web_presenter_session_id != web_presenter_session_id
                        or duplicate.conversation_authority_agent_provider_id
                        != conversation_authority_selection.agent_provider_id
                        or duplicate.conversation_authority_agent_provider_plugin_id
                        != conversation_authority_selection.agent_provider_plugin_id
                        or receipt is None
                        or (receipt.trace_event_id, receipt.trace_event_sequence)
                        != (duplicate.accepted_event_id, duplicate.accepted_event_sequence)
                    ):
                        raise AgentSessionUnavailable("Turn submission receipt is inconsistent.")
                    return AgentSessionTurnSubmissionResult(
                        turn=turn_view(service, context, duplicate),
                        duplicate=True,
                    ), None
                if reservation.state is CommandIdempotencyReservationState.CONFLICT:
                    raise AgentSessionConflict(
                        "idempotency key was already used for another turn submission."
                    )
                if reservation.state is not CommandIdempotencyReservationState.RESERVED:
                    raise AgentSessionUnavailable("durable turn idempotency is unavailable.")
                if conversation.archived:
                    raise AgentSessionConflict("archived sessions cannot accept new turns.")
                if sequential_selected and not function_tools:
                    # Resolve only after duplicate lookup: an exact retry retains
                    # its accepted envelope even if current policy has changed.
                    # The raw request digest above intentionally preserves omission.
                    try:
                        policy = storage.computer_delegation_policy.inspect().policy
                        if run_limits is None:
                            run_limits = SequentialConversationRunLimits(
                                policy.maximum_computer_allowance,
                                policy.maximum_delegation_lifetime_seconds,
                            )
                        policy.require_permits(**run_limits.payload())
                    except ComputerDelegationPolicyDenied:
                        raise AgentSessionConflict(
                            "Requested computer authority exceeds the current delegation policy."
                        ) from None
                    except TypeError, ValueError:
                        raise AgentSessionUnavailable(
                            "Current computer-delegation policy is unavailable."
                        ) from None
                skill_text = "\n".join(text_blocks)
                if explicit_skill_references(skill_text):
                    if not (function_tools or sequential_selected):
                        raise AgentSessionConflict(
                            "Skills require an Agent Profile; the legacy single-move Profile cannot load them."
                        )
                    try:
                        resolve_explicit_skills(
                            skill_text,
                            installed_skills_in_session(
                                service._app_home,
                                service._plugin_source_roots,
                                storage=storage,
                            ),
                        )
                    except ValueError as exc:
                        raise AgentSessionConflict(str(exc)) from None
                if presenter_binding_allowed and not function_tools:
                    if web_presenter_preacceptance is None:
                        raise AgentSessionUnavailable(
                            "trusted Web Shell presenter preacceptance is unavailable."
                        )
                    try:
                        web_presenter_preacceptance(run_limits)
                    except AgentSessionError:
                        raise
                    except Exception:
                        raise AgentSessionUnavailable(
                            "trusted Web Shell presenter preacceptance is unavailable."
                        ) from None

                if function_tools:
                    function_tool_preparation.require_current()
                    current_preset = storage.agent_profile_presets.get(selection.preset_id)
                    if current_preset != _function_tool_profile.record:
                        raise AgentSessionConflict(
                            "function-tool run profile changed before turn acceptance."
                        )
                elif sequential_selected:
                    current_companion_preset = storage.presets.get(model_only_selection.preset_id)
                    if (
                        current_companion_preset is None
                        or current_companion_preset.status
                        is not AgentRunCompositionPresetStatus.ACTIVE
                        or current_companion_preset.revision != model_only_selection.preset_revision
                        or _selection_from_record(
                            current_companion_preset,
                            model_id=model_id,
                        )
                        != model_only_selection
                    ):
                        raise AgentSessionConflict(
                            "companion run profile changed before turn acceptance."
                        )
                    current_preset = storage.agent_profile_presets.get(selection.preset_id)
                else:
                    current_preset = storage.presets.get(selection.preset_id)
                if (
                    current_preset is None
                    or current_preset.status is not AgentRunCompositionPresetStatus.ACTIVE
                    or current_preset.revision != selection.preset_revision
                    or _selection_from_record(current_preset, model_id=selection.model_id)
                    != selection
                ):
                    raise AgentSessionConflict(
                        "selected run profile changed before turn acceptance."
                    )
                if storage.turns.active_for_conversation(session_id) is not None:
                    raise AgentSessionBusy("this session already has a queued or running turn.")
                routing = storage.routing_attempts
                if _routing_attempt_id is not None:
                    routing_session = conversation
                    if routing_session is None or routing_session.archived:
                        raise AgentSessionConflict("routing conversation is no longer active.")
                try:
                    routing_attempt = routing.require_target(
                        attempt_id=_routing_attempt_id,
                        session_id=session_id,
                        family=(
                            "agent.run.composition_preset.sequential_function_tools_trusted_host.v1"
                            if function_tools
                            else sequential_preset_family(current_preset.document)
                            if sequential_selected
                            else "agent.run.composition_preset.model_only.v1"
                        ),
                        preset_id=selection.preset_id,
                        preset_revision=selection.preset_revision,
                        submitted_content_object_id=input_object_id.value,
                        idempotency_key=idempotency_key,
                        scope=transaction_scope,
                    )
                except RoutingAttemptConflict as error:
                    raise AgentSessionBusy(
                        "this session has an active routing submission."
                    ) from error

                queue_store = queue_record = linked = scheduled = None
                if routing_attempt is not None:
                    from branespace.app.services.agents.routing.storage import (
                        bind_routing_queue_input,
                    )
                    from branespace.app.services.agents.scheduling.admission import (
                        complete_scheduled_submission,
                        selected_schedule,
                    )

                    scheduled = selected_schedule(
                        context,
                        home=service.app_home,
                        session_id=session_id,
                        key=idempotency_key,
                        route=routing_attempt,
                        selection=selection,
                        content_id=input_object_id.value,
                        family="routing",
                        parent_key=_routing_parent_key,
                    )
                    if scheduled is None:
                        queue_store, queue_record = bind_routing_queue_input(
                            context, routing_attempt, parent_key=_routing_parent_key
                        )
                    else:
                        storage.intake.require_scheduled_submission_available(
                            scheduled, route=routing_attempt, scope=transaction_scope
                        )

                require_attachments(service, context, normalized_attachments)

                # Publish under the same writer fence as content deletion.
                try:
                    stored_input = prepare_text_blocks_content(text_blocks)
                except MessageGraphWriteError as exc:
                    raise AgentSessionConflict(str(exc)) from exc
                from branespace.app.services.agents.sessions.personal.acceptance import (
                    record_queued_turn,
                )

                joined_claim = (
                    (queue_store, queue_record)
                    if queue_store is not None and origin == "local.http"
                    else None
                )
                accepted = record_queued_turn(
                    content_store=storage.structured_content,
                    registry=registry,
                    transaction_scope=transaction_scope,
                    events=events,
                    turns=turns,
                    session_id=session_id,
                    selection=selection,
                    conversation_authority_selection=conversation_authority_selection,
                    stored_input=stored_input,
                    execution_profile=execution_profile,
                    origin=origin,
                    actor_id=actor_id,
                    timestamp=timestamp,
                    normalized_attachments=normalized_attachments,
                    attachment_egress_confirmed=attachment_egress_confirmed,
                    web_presenter_session_id=web_presenter_session_id,
                    run_limits=run_limits,
                    **({"queued_claim": joined_claim} if joined_claim is not None else {}),
                )
                record, linked = (accepted, None) if joined_claim is None else accepted
                idempotency.complete(
                    expected_reservation=reservation.record,
                    scope=scope,
                    idempotency_key=idempotency_key,
                    selected_provider_id=selection.agent_provider_id,
                    invocation_id=record.turn_id,
                    trace_event_id=record.accepted_event_id,
                    trace_event_sequence=record.accepted_event_sequence,
                    now=idempotency_now,
                )
                if idempotency_key.startswith("pending-input-"):
                    pending = storage.personal_inputs.bound(principal_scope, transaction_scope)
                    head = pending.get(idempotency_key.removeprefix("pending-input-"))
                    if head is not None:
                        if head.session_id != session_id or head.state != "dispatching":
                            raise PendingInputConflict(
                                "Pending-input handoff is no longer current."
                            )
                        linked = pending.advance(head, state="running", turn_id=record.turn_id)
                        queue_record = head
                if routing_attempt is None:
                    storage.schedules.link_submission(
                        session_id, idempotency_key, record.turn_id, scope=transaction_scope
                    )
                else:
                    complete_scheduled_submission(context, scheduled, record.turn_id)
                    routing_attempt = routing.advance(
                        routing_attempt,
                        state="submitted",
                        turn_id=record.turn_id,
                        scope=transaction_scope,
                    )
                if queue_store is not None and joined_claim is None:
                    linked = queue_store.advance(
                        queue_record, state="running", turn_id=record.turn_id
                    )
                if function_tools:
                    record = claim_turn_in_current_transaction(
                        transaction_scope=transaction_scope,
                        turns=turns,
                        events=events,
                        record=record,
                        generation_id=_function_tool_generation_id,
                        timestamp=timestamp,
                        actor_id=actor_id,
                    )
                    function_tool_preparation.require_current()
                storage.require_participants(transaction_scope)
    except AgentSessionError:
        raise
    except TransactionOutcomeUnknownError as exc:
        raise AgentSessionOutcomeUnknown(
            "turn submission outcome is unknown; inspect the session before retrying."
        ) from exc
    except (ConversationStorageError, ResourceAuthorityError, *_SESSION_OPERATION_ERRORS) as exc:
        raise AgentSessionUnavailable("durable turn could not be accepted.") from exc
    from branespace.app.services.agents.sessions.inputs.admission import accepted_submission

    result = AgentSessionTurnSubmissionResult(turn=service._turn_view(record), duplicate=False)
    return accepted_submission(
        result, queue_record, linked, route=routing_attempt
    ), record if function_tools else None


def claim_turn_in_current_transaction(
    *,
    turns,
    events,
    record,
    generation_id,
    timestamp,
    actor_id=AGENT_SESSION_ACTOR_ID,
    transaction_scope=None,
):
    fields = dict(
        event_type=AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
        actor_id=actor_id,
        source=AGENT_SESSION_TURN_EVENT_SOURCE,
        payload=turn_event_payload(
            {
                "turn_id": record.turn_id,
                "conversation_id": record.conversation_id,
                "generation_id": generation_id,
                "previous_revision": record.revision,
            }
        ),
    )
    write = getattr(type(turns), "append_transition", None)
    if write is not None and transaction_scope is not None:
        selected = write(
            turns,
            scope=transaction_scope,
            events=events,
            previous=record,
            fields=fields,
            timestamp=timestamp,
        )
        if selected is not NotImplemented:
            return selected
    event = (
        events.append(**fields)
        if transaction_scope is None
        else events.append_in_current_transaction(scope=transaction_scope, **fields)
    )
    return turns.mark_running(
        turn_id=record.turn_id,
        expected_revision=record.revision,
        generation_id=generation_id,
        event_id=event.id,
        event_sequence=event.sequence,
        timestamp=timestamp,
    )
