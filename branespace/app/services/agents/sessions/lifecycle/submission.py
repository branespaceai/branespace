"""Shared application transaction for durable conversation-turn acceptance."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import closing

from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_CONVERSATION_BRANE_TYPE,
)
from branespace.app.services.agents.conversations.messages.message_graph import (
    MessageGraphWriteError,
    record_message_graph_in_current_transaction,
    store_text_blocks_content,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.app.services.agents.sessions.context.artifact_graph import (
    _require_current_attachment_graph,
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
    AgentSessionNotFound,
    AgentSessionOutcomeUnknown,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle import commands
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _SESSION_OPERATION_ERRORS,
    AGENT_SESSION_ACTOR_ID,
    AGENT_SESSION_TURN_PROFILE_NAMESPACE,
    AGENT_SESSION_TURN_SUBMIT_COMMAND,
    _brane_registry,
    _command_origin,
    _duplicate_invocation_id,
    _idempotency_timestamps,
    _timestamp_milliseconds,
)
from branespace.app.services.agents.sessions.lifecycle.completion_graph import (
    _attachment_event_payload,
    _create_relation,
    _participant,
)
from branespace.app.services.extensions.management.skills.catalog import installed_skills
from branespace.app.services.extensions.management.skills.invocation import (
    explicit_skill_references,
    resolve_explicit_skills,
)
from branespace.data_layer.sqlite.agents.composition_presets.store import (
    SQLiteAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.agents.pending_inputs.store import SQLitePendingInputStore
from branespace.data_layer.sqlite.agents.routing.attempts import SQLiteRoutingAttemptStore
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.governance.command_idempotency.store import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.governance.computer_delegation_policy import (
    read_computer_delegation_policy,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetStatus,
)
from branespace.kernel.domain.agents.routing.attempts import RoutingAttemptConflict
from branespace.kernel.domain.agents.sessions.session_run_limits import (
    SequentialConversationRunLimits,
    accepted_turn_event_payload,
    captured_run_limits,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_BRANE_TYPE,
    CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
    CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
    AgentSessionTurnAttachment,
    AgentSessionTurnRecord,
    AgentSessionTurnState,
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
from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.kernel.domain.substrate.message_content import (
    MessageContentValidationError,
    message_content_bytes_from_text_blocks,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.tools.agent.authority.scopes import (
    function_tool_profile_accepts_artifacts,
)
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
        )
    except FunctionToolRunRolesUnavailable:
        raise AgentSessionConflict(
            "function-tool Web presenter or run profile changed before turn acceptance."
        ) from None


def submit_function_tool_remote_turn(*, service, profile, admission, generation_id):
    """One exact paired intake, atomically joined to its original canonical turn."""
    from branespace.app.services.agents.tools.preparation.profile import PreparedFunctionToolProfile
    from branespace.app.services.governance.remote_channels.dtos import _ChannelTurnAdmission

    if (
        type(service) is not commands.AgentSessionService
        or type(profile) is not PreparedFunctionToolProfile
        or type(admission) is not _ChannelTurnAdmission
    ):
        raise AgentSessionConflict("remote turn preparation is invalid.")
    with profile.mounted_runtime.open_operation_scope() as operation:
        return operation._run_while_active(
            lambda: _submit_turn(
                service,
                session_id=admission.binding.session_id,
                preset_id=admission.binding.profile_id,
                preset_revision=admission.binding.profile_revision,
                model_id=None,
                text_blocks=(admission.message.text,),
                command_origin="remote.channel",
                actor_id=admission.binding.actor_id,
                authority_scope=admission.authority_scope,
                idempotency_key=admission.idempotency_key,
                _function_tool_profile=profile,
                _function_tool_generation_id=generation_id,
                _remote_admission=admission,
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
        with profile.mounted_runtime.open_operation_scope() as operation:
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
    _remote_admission=None,
    _routing_attempt_id=None,
) -> tuple[AgentSessionTurnSubmissionResult, AgentSessionTurnRecord | None]:
    from branespace.app.services.governance.remote_channels.dtos import _ChannelTurnAdmission

    remote = type(_remote_admission) is _ChannelTurnAdmission
    if _remote_admission is not None and not remote:
        raise AgentSessionConflict("remote turn intake is invalid.")
    origin = "remote.channel" if remote else _command_origin(command_origin)
    if remote:
        _remote_admission.require_selection(
            home=service.app_home,
            session_id=session_id,
            preset_id=preset_id,
            preset_revision=preset_revision,
            text_blocks=text_blocks,
        )
        if (
            command_origin != origin
            or actor_id != _remote_admission.binding.actor_id
            or _function_tool_profile is None
            or _function_tool_web_roles is not None
            or attachments
            or attachment_egress_confirmed
            or run_defaults is not None
            or authority_scope != _remote_admission.authority_scope
            or idempotency_key != _remote_admission.idempotency_key
        ):
            raise AgentSessionConflict("remote turn selection is invalid.")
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
            origin not in (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN, "remote.channel")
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
            or actor_id
            != (_remote_admission.binding.actor_id if remote else AGENT_SESSION_ACTOR_ID)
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
        with closing(connect_database(database_path(service._app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            events = SQLiteEventStore(connection)
            registry = _brane_registry(connection, transactions=transactions, events=events)
            idempotency = SQLiteCommandIdempotencyRegistry(connection)
            turns = SQLiteAgentSessionTurnStore(connection)
            with runtime_currentness_transaction(transactions) as transaction_scope:
                remote_authority = None
                if remote:
                    remote_authority = _remote_admission.require_in_transaction(
                        connection,
                        transactions,
                        transaction_scope,
                    )
                    admitted = remote_authority.admission(
                        _remote_admission.binding.route_id,
                        _remote_admission.message.external_id,
                    )
                    if admitted is not None:
                        original = events.get_event(admitted["result_event_id"])
                        duplicate = turns.get(original.payload.get("turn_id"))
                        if (
                            original.event_type != AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE
                            or duplicate is None
                            or duplicate.accepted_event_id != original.id
                            or duplicate.conversation_id != session_id
                        ):
                            raise AgentSessionConflict("remote input identity is already in use.")
                        _remote_admission.record(
                            connection,
                            transactions,
                            transaction_scope,
                            now=now_value,
                            result_event_id=original.id,
                        )
                        return AgentSessionTurnSubmissionResult(
                            turn=service._turn_view(duplicate),
                            duplicate=True,
                        ), None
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
                    if remote:
                        raise AgentSessionUnavailable("remote admission receipt is missing.")
                    duplicate = turns.get(duplicate_id)
                    if duplicate is None:
                        raise AgentSessionUnavailable(
                            "durable turn idempotency record is inconsistent."
                        )
                    return AgentSessionTurnSubmissionResult(
                        turn=service._turn_view(duplicate),
                        duplicate=True,
                    ), None
                if reservation.state is CommandIdempotencyReservationState.CONFLICT:
                    raise AgentSessionConflict(
                        "idempotency key was already used for another turn submission."
                    )
                if reservation.state is not CommandIdempotencyReservationState.RESERVED:
                    raise AgentSessionUnavailable("durable turn idempotency is unavailable.")
                if sequential_selected and not function_tools:
                    # Resolve only after duplicate lookup: an exact retry retains
                    # its accepted envelope even if current policy has changed.
                    # The raw request digest above intentionally preserves omission.
                    try:
                        policy = read_computer_delegation_policy(connection).policy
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
                            installed_skills(
                                service._app_home,
                                service._plugin_source_roots,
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
                    current_preset = SQLiteSequentialAgentRunCompositionPresetStore(connection).get(
                        selection.preset_id
                    )
                    if current_preset != _function_tool_profile.record:
                        raise AgentSessionConflict(
                            "function-tool run profile changed before turn acceptance."
                        )
                elif sequential_selected:
                    current_companion_preset = SQLiteAgentRunCompositionPresetStore(connection).get(
                        model_only_selection.preset_id
                    )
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
                    current_preset = SQLiteSequentialAgentRunCompositionPresetStore(connection).get(
                        selection.preset_id
                    )
                else:
                    current_preset = SQLiteAgentRunCompositionPresetStore(connection).get(
                        selection.preset_id
                    )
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
                conversation = registry.get_brane(session_id)
                if conversation is None:
                    raise AgentSessionNotFound("agent session was not found.")
                if conversation.brane_type != CORE_CONVERSATION_BRANE_TYPE:
                    raise AgentSessionNotFound("agent session was not found.")
                if turns.active_for_conversation(session_id) is not None:
                    raise AgentSessionBusy("this session already has a queued or running turn.")
                routing = SQLiteRoutingAttemptStore(connection)
                if _routing_attempt_id is not None:
                    routing_session = turns.get_session(session_id)
                    if routing_session is None or routing_session.archived:
                        raise AgentSessionConflict("routing conversation is no longer active.")
                try:
                    routing_attempt = routing.require_target(
                        attempt_id=_routing_attempt_id,
                        session_id=session_id,
                        family=(
                            "agent.run.composition_preset.sequential_function_tools_trusted_host.v1"
                            if function_tools
                            else "agent.run.composition_preset.model_only.v1"
                        ),
                        preset_id=selection.preset_id,
                        preset_revision=selection.preset_revision,
                        submitted_content_object_id=input_object_id.value,
                        idempotency_key=idempotency_key,
                    )
                except RoutingAttemptConflict as error:
                    raise AgentSessionBusy(
                        "this session has an active routing submission."
                    ) from error

                _require_current_attachment_graph(
                    connection,
                    app_home=service._app_home,
                    attachments=normalized_attachments,
                )

                # Publish under the same writer fence as content deletion.
                try:
                    stored_input = store_text_blocks_content(service._app_home, text_blocks)
                except MessageGraphWriteError as exc:
                    raise AgentSessionConflict(str(exc)) from exc
                turn_brane = registry.create_brane_in_current_transaction(
                    scope=transaction_scope,
                    brane_type=CORE_CONVERSATION_TURN_BRANE_TYPE,
                    actor_id=actor_id,
                )
                message = record_message_graph_in_current_transaction(
                    registry=registry,
                    scope=transaction_scope,
                    conversation_id=session_id,
                    content_object_id=stored_input.object_id.value,
                    content_size_bytes=stored_input.size_bytes,
                    actor_id=actor_id,
                )
                _create_relation(
                    registry,
                    transaction_scope,
                    relation_type=CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
                    actor_id=actor_id,
                    participants=(
                        _participant("conversation", RelationTargetType.BRANE, session_id, 1),
                        _participant("turn", RelationTargetType.BRANE, turn_brane.id, 2),
                    ),
                )
                _create_relation(
                    registry,
                    transaction_scope,
                    relation_type=(CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE),
                    actor_id=actor_id,
                    participants=(
                        _participant("turn", RelationTargetType.BRANE, turn_brane.id, 1),
                        _participant("message", RelationTargetType.BRANE, message.message_id, 2),
                    ),
                )
                attachment_relation_ids = tuple(
                    _create_relation(
                        registry,
                        transaction_scope,
                        relation_type=(CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE),
                        actor_id=actor_id,
                        participants=(
                            _participant(
                                "turn",
                                RelationTargetType.BRANE,
                                turn_brane.id,
                                1,
                            ),
                            _participant(
                                "artifact_version",
                                RelationTargetType.BRANE,
                                attachment.artifact_version_id,
                                2,
                            ),
                        ),
                    ).id
                    for attachment in normalized_attachments
                )
                accepted_event = events.append(
                    event_type=AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
                    actor_id=actor_id,
                    source=AGENT_SESSION_TURN_EVENT_SOURCE,
                    payload=accepted_turn_event_payload(
                        {
                            "turn_id": turn_brane.id,
                            "conversation_id": session_id,
                            "submitted_message_id": message.message_id,
                            "submitted_content_object_id": message.content_object_id,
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
                            "attachments": [
                                _attachment_event_payload(item) for item in normalized_attachments
                            ],
                            "attachment_egress_confirmed": attachment_egress_confirmed,
                            "command_origin": origin,
                        },
                        run_limits=run_limits,
                    ),
                )
                record = turns.insert_queued(
                    AgentSessionTurnRecord(
                        turn_id=turn_brane.id,
                        conversation_id=session_id,
                        submitted_message_id=message.message_id,
                        submitted_content_object_id=message.content_object_id,
                        selection=selection,
                        execution_profile=execution_profile,
                        state=AgentSessionTurnState.QUEUED,
                        revision=1,
                        command_origin=origin,
                        accepted_event_id=accepted_event.id,
                        accepted_event_sequence=accepted_event.sequence,
                        latest_event_id=accepted_event.id,
                        latest_event_sequence=accepted_event.sequence,
                        reason_code="accepted",
                        reason="Core durably accepted the turn for execution.",
                        created_at=timestamp,
                        updated_at=timestamp,
                        attachments=normalized_attachments,
                        attachment_egress_confirmed=attachment_egress_confirmed,
                        conversation_authority_agent_provider_id=(
                            conversation_authority_selection.agent_provider_id
                        ),
                        conversation_authority_agent_provider_plugin_id=(
                            conversation_authority_selection.agent_provider_plugin_id
                        ),
                        web_presenter_session_id=web_presenter_session_id,
                    ),
                    attachment_relation_ids=attachment_relation_ids,
                )
                if remote:
                    _remote_admission.record(
                        connection,
                        transactions,
                        transaction_scope,
                        now=now_value,
                        result_event_id=accepted_event.id,
                    )
                idempotency.complete(
                    expected_reservation=reservation.record,
                    scope=scope,
                    idempotency_key=idempotency_key,
                    selected_provider_id=selection.agent_provider_id,
                    invocation_id=record.turn_id,
                    trace_event_id=accepted_event.id,
                    trace_event_sequence=accepted_event.sequence,
                    now=idempotency_now,
                )
                SQLitePendingInputStore(connection).link_submission(
                    session_id, idempotency_key, record.turn_id
                )
                from branespace.data_layer.sqlite.agents.scheduling.store import SQLiteScheduleStore

                SQLiteScheduleStore(connection).link_submission(
                    session_id, idempotency_key, record.turn_id
                )
                if routing_attempt is not None:
                    routing.advance(routing_attempt, state="submitted", turn_id=record.turn_id)
                if function_tools:
                    record = claim_turn_in_current_transaction(
                        turns=turns,
                        events=events,
                        record=record,
                        generation_id=_function_tool_generation_id,
                        timestamp=timestamp,
                        actor_id=actor_id,
                    )
                    function_tool_preparation.require_current()
    except AgentSessionError:
        raise
    except TransactionOutcomeUnknownError as exc:
        raise AgentSessionOutcomeUnknown(
            "turn submission outcome is unknown; inspect the session before retrying."
        ) from exc
    except _SESSION_OPERATION_ERRORS as exc:
        raise AgentSessionUnavailable("durable turn could not be accepted.") from exc
    return (
        AgentSessionTurnSubmissionResult(turn=service._turn_view(record), duplicate=False),
        record if function_tools else None,
    )


def claim_turn_in_current_transaction(
    *,
    turns,
    events,
    record,
    generation_id,
    timestamp,
    actor_id=AGENT_SESSION_ACTOR_ID,
):
    event = events.append(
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
    return turns.mark_running(
        turn_id=record.turn_id,
        expected_revision=record.revision,
        generation_id=generation_id,
        event_id=event.id,
        event_sequence=event.sequence,
        timestamp=timestamp,
    )
