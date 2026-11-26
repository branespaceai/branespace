from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Mapping
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from typing import Any

from branespace.app.runtime.storage.managed_history import has_native_scoped_reader
from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_scope
from branespace.app.services.governance.permissions.storage import permission_read_session
from branespace.app.services.models.inference import prepare_model_inference_provider_invocation
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AgentRunArtifactProviderResult,
    AgentRunArtifactResponse,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunProviderResult,
    AgentRunResponse,
)
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_model_inference_intent_payload_for_initiator,
    build_agent_run_bound_contextual_model_inference_request,
    build_agent_run_bound_model_inference_request,
)
from branespace.kernel.domain.agents.runs.agent_run_outcomes import (
    classify_agent_run_handler_outcome,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EXECUTION_PROFILE,
    AGENT_RUN_HANDLER_OUTCOME_INVALID_REASON,
    AgentRunContractValidationError,
    agent_run_execution_profile_authors_artifacts,
    agent_run_execution_profile_is_contextual,
    agent_run_execution_profile_uses_conversation_history,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import MODEL_INFER_REQUEST_SCHEMA_ID
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageSession
from branespace.kernel.ports.governance.permissions import PermissionGrantReadError
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.agent_runs import (
    agent_run_initialized_prefix_matches,
    validate_agent_run_facts,
)

from .bindings import PreparedAgentRunBinding
from .context import (
    AgentRunBoundModelAttemptResult,
    AgentRunConversationHistoryAuthorityDenied,
    AgentRunConversationHistoryAuthorityRevalidator,
    AgentRunConversationHistorySourceReader,
    AgentRunOperationBindingContext,
    AgentRunProviderInvocationContext,
    BoundModelAttemptController,
)
from .dtos import AgentRunInvocationResult
from .invocation import (
    INITIALIZATION_UNAVAILABLE_REASON,
    PAYLOAD_INVALID_REASON,
    _prepare_agent_run_invocation,
    _PreparedAgentRunInvocation,
    current_http_preparation,
    current_model_disclosure,
    invocation_result,
    read_initialized_run,
    revalidate_agent_run_child_authority,
    revalidate_agent_run_operation,
)
from .lifecycle import AgentRunLifecycle, initialize_agent_run_lifecycle
from .model_authority import (
    AgentRunModelAuthorityRejected,
    AgentRunModelAuthorityUnavailable,
    require_prepared_agent_run_conversation_history_authority,
    require_prepared_agent_run_conversation_history_authority_in_transaction,
)
from .model_child import execute_strict_model_child, incomplete_attempt
from .terminal_values import (
    LIFECYCLE_INVALID_REASON,
    OUTCOME_UNKNOWN_REASON,
    TERMINALIZATION_UNAVAILABLE_REASON,
    lifecycle_identity,
)
from .terminalization import write_failure_terminal, write_success_terminal

_RUN_ADMISSION_READERS = (
    permission_read_session,
    validate_agent_run_facts,
    revalidate_agent_run_operation,
)


def invoke_agent_run(
    *,
    home: Path | None,
    caller_plugin_id: str,
    request_payload: Any,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
    activity_sink: Callable[[str, Mapping[str, Any]], None] | None = None,
    conversation_history_source: AgentRunConversationHistorySourceReader | None = None,
    storage_provider=None,
    native_stats_repository=None,
) -> AgentRunInvocationResult:
    return _invoke_agent_run(
        home=home,
        caller_plugin_id=caller_plugin_id,
        direct_operator=False,
        direct_http_authorized=False,
        request_payload=request_payload,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        command_origin=command_origin,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
        runtime_loading_result=runtime_loading_result,
        activity_sink=activity_sink,
        conversation_history_source=conversation_history_source,
        storage_provider=storage_provider,
        native_stats_repository=native_stats_repository,
    )


def invoke_agent_run_from_local_operator(
    *,
    home: Path | None,
    request_payload: Any,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
    activity_sink: Callable[[str, Mapping[str, Any]], None] | None = None,
    conversation_history_source: AgentRunConversationHistorySourceReader | None = None,
    storage_provider=None,
    native_stats_repository=None,
) -> AgentRunInvocationResult:
    return _invoke_agent_run(
        home=home,
        caller_plugin_id=None,
        direct_operator=True,
        direct_http_authorized=False,
        request_payload=request_payload,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        command_origin=command_origin,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
        runtime_loading_result=runtime_loading_result,
        activity_sink=activity_sink,
        conversation_history_source=conversation_history_source,
        storage_provider=storage_provider,
        native_stats_repository=native_stats_repository,
    )


def _invoke_agent_run_from_local_http_with_id(
    *,
    home: Path | None,
    request_payload: Any,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    agent_run_invocation_id: str,
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
    activity_sink: Callable[[str, Mapping[str, Any]], None] | None = None,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
    conversation_history_source: AgentRunConversationHistorySourceReader | None = None,
    storage_provider=None,
    _preparation=None,
) -> AgentRunInvocationResult:
    if _preparation is not None and current_http_preparation(_preparation):
        if (
            _preparation.runtime_loading_result is not runtime_loading_result
            or _preparation._storage_provider is not storage_provider
            or _preparation.decision.origin != LOCAL_HTTP_COMMAND_ORIGIN
            or _preparation.app_home != home
            or _preparation.request.payload != request_payload
            or _preparation.requested_agent_provider_id != agent_provider_id
            or _preparation.requested_model_provider_id != model_provider_id
            or _preparation.selected_model_id != model_id
            or _preparation.execution_profile != execution_profile
            or _preparation.vault is not vault
            or _preparation.source_roots != tuple(plugin_source_roots)
        ):
            raise ValueError("Reserved Agent Run differs from its prepared request.")
        return _invoke_prepared_agent_run(
            _preparation,
            agent_run_invocation_id=agent_run_invocation_id,
            activity_sink=activity_sink,
            conversation_history_source=conversation_history_source,
            reserved=True,
        )
    return _invoke_agent_run(
        home=home,
        caller_plugin_id=None,
        direct_operator=True,
        direct_http_authorized=True,
        request_payload=request_payload,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
        agent_run_invocation_id=agent_run_invocation_id,
        runtime_loading_result=runtime_loading_result,
        activity_sink=activity_sink,
        execution_profile=execution_profile,
        conversation_history_source=conversation_history_source,
        storage_provider=storage_provider,
    )


def _prepare_agent_run_from_local_http(
    *,
    home: Path | None,
    request_payload: Any,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
    storage_provider=None,
) -> tuple[_PreparedAgentRunInvocation, PluginRuntimeLoadingResult] | AgentRunInvocationResult:
    prepared = _prepare_agent_run_invocation(
        home=home,
        caller_plugin_id=None,
        direct_operator=True,
        direct_http_authorized=True,
        request_payload=request_payload,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
        runtime_loading_result=runtime_loading_result,
        execution_profile=execution_profile,
        storage_provider=storage_provider,
    )
    if isinstance(prepared, AgentRunInvocationResult):
        return prepared
    return prepared, prepared.runtime_loading_result


def _invoke_agent_run(
    *,
    home: Path | None,
    caller_plugin_id: str | None,
    direct_operator: bool,
    direct_http_authorized: bool,
    request_payload: Any,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path],
    vault: SecretVault | None,
    agent_run_invocation_id: str | None = None,
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
    activity_sink: Callable[[str, Mapping[str, Any]], None] | None = None,
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
    conversation_history_source: AgentRunConversationHistorySourceReader | None = None,
    storage_provider=None,
    native_stats_repository=None,
) -> AgentRunInvocationResult:
    preparation = _prepare_agent_run_invocation(
        home=home,
        caller_plugin_id=caller_plugin_id,
        direct_operator=direct_operator,
        direct_http_authorized=direct_http_authorized,
        request_payload=request_payload,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        command_origin=command_origin,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
        runtime_loading_result=runtime_loading_result,
        execution_profile=execution_profile,
        storage_provider=storage_provider,
        native_stats_repository=native_stats_repository,
    )
    if isinstance(preparation, AgentRunInvocationResult):
        return preparation
    result = None
    with runtime_result_scope(
        preparation.runtime_loading_result,
        owned=runtime_loading_result is None,
        preserve_result=lambda: isinstance(result, AgentRunInvocationResult),
    ):
        result = _invoke_prepared_agent_run(
            preparation,
            agent_run_invocation_id=agent_run_invocation_id,
            activity_sink=activity_sink,
            conversation_history_source=conversation_history_source,
        )
        return result


def _invoke_prepared_agent_run(
    preparation: _PreparedAgentRunInvocation,
    *,
    agent_run_invocation_id: str | None = None,
    activity_sink: Callable[[str, Mapping[str, Any]], None] | None = None,
    conversation_history_source: AgentRunConversationHistorySourceReader | None = None,
    reserved=False,
) -> AgentRunInvocationResult:
    app_home = preparation.app_home
    decision = preparation.decision
    request = preparation.request
    prepared = preparation.binding
    source_roots = preparation.source_roots
    vault = preparation.vault
    caller_plugin_id = prepared.caller_plugin_id
    agent_provider_id = preparation.requested_agent_provider_id
    model_provider_id = preparation.requested_model_provider_id
    model_id = preparation.selected_model_id
    storage_provider = preparation._storage_provider

    if agent_run_invocation_id is None:
        agent_run_invocation_id = str(uuid.uuid4())
    else:
        try:
            if str(uuid.UUID(agent_run_invocation_id)) != agent_run_invocation_id:
                raise ValueError
        except AttributeError, TypeError, ValueError:
            return invocation_result(
                app_home=app_home,
                decision=decision,
                caller_plugin_id=caller_plugin_id,
                agent_provider_id=agent_provider_id,
                model_provider_id=model_provider_id,
                model_id=model_id,
                state="payload_invalid",
                reason=PAYLOAD_INVALID_REASON,
            )
    initialized = initialize_agent_run_lifecycle(
        app_home=app_home,
        agent_run_invocation_id=agent_run_invocation_id,
        caller_plugin_id=prepared.caller_plugin_id,
        agent_provider_id=prepared.agent_provider_id,
        agent_provider_plugin_id=prepared.agent_provider_plugin_id,
        model_provider_id=prepared.model_provider_id,
        model_provider_plugin_id=prepared.model_provider_plugin_id,
        selected_model_id=prepared.selected_model_id,
        binding_digest=prepared.binding.digest,
        agent_authority_scope_digest=prepared.authority_scope.digest,
        model_authority_scope_digest=prepared.model_authority_scope.digest,
        initiator=prepared.initiator,
        execution_profile=preparation.execution_profile,
        storage_provider=storage_provider,
        **({"http_preparation": preparation} if reserved else {}),
    )
    if initialized.rejection is not None:
        state, reason = initialized.rejection
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state=state,
            reason=reason,
        )
    if initialized.state == "outcome_unknown":
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="outcome_unknown",
            reason=OUTCOME_UNKNOWN_REASON,
            agent_run_invocation_id=agent_run_invocation_id,
            lifecycle=initialized.lifecycle,
        )
    if initialized.state != "initialized" or initialized.lifecycle is None:
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="unavailable",
            reason=INITIALIZATION_UNAVAILABLE_REASON,
        )
    lifecycle = initialized.lifecycle

    current = None
    try:
        locator = lifecycle_identity(
            lifecycle=lifecycle, agent_run_invocation_id=agent_run_invocation_id
        )
        result = NotImplemented
        if (
            reserved
            and (permission_read_session, validate_agent_run_facts, revalidate_agent_run_operation)
            == _RUN_ADMISSION_READERS
        ):
            result = read_initialized_run(preparation, locator)
        if result is NotImplemented:
            with permission_read_session(
                app_home,
                storage_provider,
                runtime_loading_result=preparation.runtime_loading_result,
            ) as session:
                initialized_facts = validate_agent_run_facts(
                    runtime=session.runtime,
                    events=session.events,
                    relations=session.relations,
                    job_id=lifecycle.job_id,
                    locator=locator,
                )
                current = revalidate_agent_run_operation(
                    prepared=prepared,
                    runtime_loading_result=preparation.runtime_loading_result,
                    storage_session=session,
                )
        else:
            initialized_facts, current = result
    except PermissionGrantReadError:
        # Initialization committed, but no provider has been entered. The
        # closure writer must independently prove the exact running prefix;
        # unavailable authority is not evidence of a revoked grant or an effect.
        return close_failed_agent_run(
            app_home=app_home,
            decision=decision,
            prepared=prepared,
            lifecycle=lifecycle,
            agent_run_invocation_id=agent_run_invocation_id,
            failure_reason="bound_model_not_attempted",
            attempt=None,
            storage_provider=storage_provider,
        )
    except Exception:
        initialized_facts = None
    if initialized_facts is None or initialized_facts.validation_state == "unavailable":
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="unavailable",
            reason=INITIALIZATION_UNAVAILABLE_REASON,
            agent_run_invocation_id=agent_run_invocation_id,
            lifecycle=lifecycle,
        )
    if not agent_run_initialized_prefix_matches(
        initialized_facts,
        identity=lifecycle_identity(
            lifecycle=lifecycle,
            agent_run_invocation_id=agent_run_invocation_id,
        ),
    ):
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="unavailable",
            reason=LIFECYCLE_INVALID_REASON,
            agent_run_invocation_id=agent_run_invocation_id,
            lifecycle=lifecycle,
        )

    if current is None:
        return close_failed_agent_run(
            app_home=app_home,
            decision=decision,
            prepared=prepared,
            lifecycle=lifecycle,
            agent_run_invocation_id=agent_run_invocation_id,
            failure_reason="agent_authority_denied",
            attempt=None,
            storage_provider=storage_provider,
        )

    def host_attempt(
        payload: Any, *, context_layout=None, reasoning_effort=None
    ) -> AgentRunBoundModelAttemptResult:
        return invoke_bound_model_for_agent(
            app_home=app_home,
            source_roots=source_roots,
            vault=vault,
            prepared=prepared,
            runtime_loading_result=preparation.runtime_loading_result,
            lifecycle=lifecycle,
            agent_run_invocation_id=agent_run_invocation_id,
            payload=payload,
            activity_sink=activity_sink,
            storage_provider=storage_provider,
            context_layout=context_layout,
            reasoning_effort=reasoning_effort,
        )

    history_materialization_authority_revalidator: (
        AgentRunConversationHistoryAuthorityRevalidator | None
    ) = None
    history_authority_revalidator: Callable[[], None] | None = None
    if agent_run_execution_profile_uses_conversation_history(preparation.execution_profile):

        def revalidate_history_materialization(
            session: ConversationStorageSession,
            scope: TransactionScope,
        ) -> None:
            try:
                publication = preparation.runtime_loading_result._publication_metadata
                if publication is None or publication.home != app_home:
                    raise AgentRunModelAuthorityUnavailable(
                        "Exact authority runtime is unavailable."
                    )
                session.preparation_changes.require_runtime_current(publication.cursor, scope=scope)
                require_prepared_agent_run_conversation_history_authority_in_transaction(
                    grants=session.scoped_permissions,
                    runtime_snapshot=preparation.runtime_loading_result,
                    prepared=prepared,
                )
            except AgentRunModelAuthorityRejected:
                raise AgentRunConversationHistoryAuthorityDenied from None

        def revalidate_history_before_model_custody() -> None:
            try:
                require_prepared_agent_run_conversation_history_authority(
                    home=app_home,
                    runtime_snapshot=preparation.runtime_loading_result,
                    prepared=prepared,
                    storage_provider=storage_provider,
                )
            except AgentRunModelAuthorityRejected:
                raise AgentRunConversationHistoryAuthorityDenied from None

        revalidate_history_materialization.model_scope = prepared.model_authority_scope
        history_materialization_authority_revalidator = revalidate_history_materialization
        history_authority_revalidator = revalidate_history_before_model_custody

    context = AgentRunProviderInvocationContext(
        operation_binding_context=AgentRunOperationBindingContext(
            schema_version=1,
            execution_profile=preparation.execution_profile,
            binding_digest=prepared.binding.digest,
        ),
        controller=BoundModelAttemptController(
            host_attempt,
            execution_profile=preparation.execution_profile,
            conversation_history_source=conversation_history_source,
            conversation_history_materialization_authority_revalidator=(
                history_materialization_authority_revalidator
            ),
            conversation_history_authority_revalidator=history_authority_revalidator,
            conversation_history_current_request_blocks=(
                tuple(request.payload["goal"]) + tuple(request.payload.get("attachments", ()))
                if agent_run_execution_profile_uses_conversation_history(
                    preparation.execution_profile
                )
                else ()
            ),
        ),
        activity_sink=activity_sink,
    )
    provider_return: Any = None
    provider_failed = False
    try:
        provider_return = current.agent_handler.handler(request, context)
    except Exception:
        provider_failed = True
    finally:
        snapshot = context._freeze_and_revoke()
    model_terminal_event = (
        snapshot.attempt.terminal_event
        if snapshot.attempt is not None and isinstance(snapshot.attempt.terminal_event, Event)
        else None
    )
    model_input_message_ids = (
        snapshot.conversation_history_message_ids if model_terminal_event is not None else ()
    )

    provider_result: AgentRunProviderResult | AgentRunArtifactProviderResult | None = None
    if not provider_failed:
        try:
            provider_result = (
                AgentRunArtifactProviderResult.from_payload(provider_return)
                if agent_run_execution_profile_authors_artifacts(preparation.execution_profile)
                else AgentRunProviderResult.from_payload(provider_return)
            )
        except AgentRunContractValidationError:
            provider_result = None

    try:
        handler_outcome = classify_agent_run_handler_outcome(
            cardinality_violated=snapshot.cardinality_violated,
            attempt_state=(
                snapshot.attempt.attempt_state
                if snapshot.attempt is not None
                else snapshot.conversation_history_failure_state
            ),
            provider_failed=provider_failed,
            provider_result_valid=provider_result is not None,
        )
    except AgentRunContractValidationError:
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="unavailable",
            reason=AGENT_RUN_HANDLER_OUTCOME_INVALID_REASON,
            agent_run_invocation_id=agent_run_invocation_id,
            lifecycle=lifecycle,
            child_model_invocation_id=(
                snapshot.attempt.child_model_invocation_id if snapshot.attempt is not None else None
            ),
            model_invocation_terminal_event_id=(
                None if model_terminal_event is None else model_terminal_event.id
            ),
            model_input_message_ids=model_input_message_ids,
        )
    if handler_outcome.state == "outcome_unknown":
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="outcome_unknown",
            reason=OUTCOME_UNKNOWN_REASON,
            agent_run_invocation_id=agent_run_invocation_id,
            lifecycle=lifecycle,
            child_model_invocation_id=snapshot.attempt.child_model_invocation_id,
            model_invocation_terminal_event_id=(
                None if model_terminal_event is None else model_terminal_event.id
            ),
            model_input_message_ids=model_input_message_ids,
        )

    failure_reason = handler_outcome.failure_reason
    if failure_reason is not None:
        return close_failed_agent_run(
            app_home=app_home,
            decision=decision,
            prepared=prepared,
            lifecycle=lifecycle,
            agent_run_invocation_id=agent_run_invocation_id,
            failure_reason=failure_reason,
            attempt=snapshot.attempt,
            model_input_message_ids=model_input_message_ids,
            storage_provider=storage_provider,
        )

    assert provider_result is not None
    assert snapshot.attempt is not None
    terminal = write_success_terminal(
        app_home=app_home,
        prepared=prepared,
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
        attempt=snapshot.attempt,
        storage_provider=storage_provider,
    )
    if terminal.state == "outcome_unknown":
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="outcome_unknown",
            reason=OUTCOME_UNKNOWN_REASON,
            agent_run_invocation_id=agent_run_invocation_id,
            lifecycle=lifecycle,
            child_model_invocation_id=snapshot.attempt.child_model_invocation_id,
            model_invocation_terminal_event_id=(
                None if model_terminal_event is None else model_terminal_event.id
            ),
            model_input_message_ids=model_input_message_ids,
        )
    if terminal.state == "structural_invalid":
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="unavailable",
            reason=LIFECYCLE_INVALID_REASON,
            agent_run_invocation_id=agent_run_invocation_id,
            lifecycle=lifecycle,
            child_model_invocation_id=snapshot.attempt.child_model_invocation_id,
            model_invocation_terminal_event_id=(
                None if model_terminal_event is None else model_terminal_event.id
            ),
            model_input_message_ids=model_input_message_ids,
        )
    if terminal.state == "unavailable":
        return invocation_result(
            app_home=app_home,
            decision=decision,
            caller_plugin_id=caller_plugin_id,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            state="unavailable",
            reason=TERMINALIZATION_UNAVAILABLE_REASON,
            agent_run_invocation_id=agent_run_invocation_id,
            lifecycle=lifecycle,
            child_model_invocation_id=snapshot.attempt.child_model_invocation_id,
            model_invocation_terminal_event_id=(
                None if model_terminal_event is None else model_terminal_event.id
            ),
            model_input_message_ids=model_input_message_ids,
        )
    if terminal.state != "succeeded":
        return close_failed_agent_run(
            app_home=app_home,
            decision=decision,
            prepared=prepared,
            lifecycle=lifecycle,
            agent_run_invocation_id=agent_run_invocation_id,
            failure_reason=terminal.reason,
            attempt=snapshot.attempt,
            model_input_message_ids=model_input_message_ids,
            storage_provider=storage_provider,
        )

    if type(provider_result) is AgentRunArtifactProviderResult:
        response = AgentRunArtifactResponse.from_result(
            job_id=lifecycle.job_id,
            run_id=lifecycle.run_id,
            move_id=lifecycle.move_id,
            provider_result=provider_result,
        )
    else:
        assert type(provider_result) is AgentRunProviderResult
        response = AgentRunResponse.from_result(
            job_id=lifecycle.job_id,
            run_id=lifecycle.run_id,
            move_id=lifecycle.move_id,
            provider_result=provider_result,
        )
    return invocation_result(
        app_home=app_home,
        decision=decision,
        caller_plugin_id=caller_plugin_id,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        state="succeeded",
        reason="agent run completed.",
        agent_run_invocation_id=agent_run_invocation_id,
        lifecycle=lifecycle,
        child_model_invocation_id=snapshot.attempt.child_model_invocation_id,
        model_invocation_terminal_event_id=(
            None if model_terminal_event is None else model_terminal_event.id
        ),
        model_input_message_ids=model_input_message_ids,
        response_envelope=response,
        trace_event=terminal.trace_event,
    )


def invoke_bound_model_for_agent(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    vault: SecretVault | None,
    prepared: PreparedAgentRunBinding,
    runtime_loading_result: PluginRuntimeLoadingResult,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    payload: Any,
    activity_sink: Callable[[str, Mapping[str, Any]], None] | None = None,
    storage_provider=None,
    context_layout=None,
    reasoning_effort=None,
) -> AgentRunBoundModelAttemptResult:
    try:
        request = (
            build_agent_run_bound_contextual_model_inference_request(
                payload,
                selected_model_id=prepared.selected_model_id,
            )
            if agent_run_execution_profile_is_contextual(prepared.execution_profile)
            else build_agent_run_bound_model_inference_request(
                payload,
                selected_model_id=prepared.selected_model_id,
            )
        )
    except AgentRunContractValidationError:
        return incomplete_attempt("request_invalid")

    selected = has_native_scoped_reader(storage_provider)
    from branespace.app.services.models.inference.authority_queries import ModelAdmissionRead

    # Both steps prepare a detached request. The claim writer and the
    # actual provider dispatch each admit their own later authority.
    entered = prepared_child = False
    try:
        with (
            ModelAdmissionRead(provider_id=prepared.model_provider_id)
            if selected
            else nullcontext()
        ) as model_read:
            entered = True
            state, current = revalidate_agent_run_child_authority(
                app_home=app_home,
                prepared=prepared,
                runtime_loading_result=runtime_loading_result,
                storage_provider=storage_provider,
                preparation_read=model_read,
            )
            if current is None:
                return incomplete_attempt(state)
            prepared_child = True
            child = prepare_model_inference_provider_invocation(
                home=app_home,
                caller_plugin_id=current.agent_provider_plugin_id,
                command_origin=current.initiator.command_origin,
                payload=request.payload,
                provider_id=current.model_provider_id,
                plugin_source_roots=source_roots,
                vault=vault,
                runtime_loading_result=runtime_loading_result,
                storage_provider=storage_provider,
                **({"_admission_read": model_read} if model_read is not None else {}),
            )
    except PermissionGrantReadError:
        if not entered or not prepared_child:
            return incomplete_attempt("authority_denied")
        return incomplete_attempt("unavailable")
    child_state = child.preparation.preparation_state
    if child_state != "ready":
        if child_state == "payload_invalid":
            return incomplete_attempt("request_invalid")
        if child_state == "admission_denied":
            return incomplete_attempt("authority_denied")
        return incomplete_attempt("unavailable")

    def intent_payload(child_model_invocation_id: str) -> Mapping[str, Any]:
        return agent_run_model_inference_intent_payload_for_initiator(
            agent_run_invocation_id=agent_run_invocation_id,
            child_model_invocation_id=child_model_invocation_id,
            job_id=lifecycle.job_id,
            run_id=lifecycle.run_id,
            move_id=lifecycle.move_id,
            initiator=current.initiator,
            agent_provider_id=current.agent_provider_id,
            agent_provider_plugin_id=current.agent_provider_plugin_id,
            model_provider_id=current.model_provider_id,
            model_provider_plugin_id=current.model_provider_plugin_id,
            selected_model_id=current.selected_model_id,
            binding_digest=current.binding.digest,
            agent_authority_scope_digest=current.authority_scope.digest,
            model_authority_scope_digest=current.model_authority_scope.digest,
            execution_profile=current.execution_profile,
            request_schema_id=(
                MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID
                if agent_run_execution_profile_is_contextual(current.execution_profile)
                else MODEL_INFER_REQUEST_SCHEMA_ID
            ),
        )

    def revalidate_before_provider(context_request=None):
        # Model, history and Context authority belong to this one fresh
        # disclosure boundary. No reader or permission result survives it.
        try:
            if selected:
                result = current_model_disclosure(
                    None,
                    home=app_home,
                    runtime=runtime_loading_result,
                    prepared=prepared,
                    context_request=context_request,
                    storage_provider=storage_provider,
                )
                if result is not NotImplemented:
                    return result
            with permission_read_session(
                app_home,
                storage_provider,
                runtime_loading_result=runtime_loading_result,
            ) as session:
                if not selected:
                    state, revalidated = revalidate_agent_run_child_authority(
                        app_home=app_home,
                        prepared=prepared,
                        runtime_loading_result=runtime_loading_result,
                        storage_provider=storage_provider,
                        storage_session=session,
                    )
                    if revalidated is None:
                        return state
                    if agent_run_execution_profile_uses_conversation_history(
                        revalidated.execution_profile
                    ):
                        require_prepared_agent_run_conversation_history_authority_in_transaction(
                            grants=session.scoped_permissions,
                            runtime_snapshot=runtime_loading_result,
                            prepared=revalidated,
                        )
                    return (
                        None
                        if context_request is None
                        else session.context_currentness_facts(context_request, scope=None)
                    )
                return current_model_disclosure(
                    session,
                    home=app_home,
                    runtime=runtime_loading_result,
                    prepared=prepared,
                    context_request=context_request,
                )
        except AgentRunModelAuthorityRejected:
            return "authority_denied"
        except AgentRunModelAuthorityUnavailable, PermissionGrantReadError:
            return "unavailable"

    native, journal, validate_connection = None, None, None
    if context_layout is not None:
        from branespace.app.services.models.context.composition import prepare_conversation_request
        from branespace.kernel.domain.model_context.compaction import CompactionOutcomeUnknown
        from branespace.kernel.domain.substrate.native_stats import AgentRunStatsScope

        try:
            native, journal, validate_connection = prepare_conversation_request(
                layout=replace(context_layout, payload=request.payload),
                home=app_home,
                roots=source_roots,
                runtime=runtime_loading_result,
                request=child.request_envelope,
                model_scope=current.model_authority_scope,
                require_model_current=revalidate_before_provider,
                read_model_context_current=revalidate_before_provider,
                read_model_context_dispatch=revalidate_before_provider,
                activity_sink=activity_sink,
                usage_scope=AgentRunStatsScope(
                    agent_run_invocation_id, lifecycle.job_id, lifecycle.run_id
                ),
                vault=vault,
            )
            child = prepare_model_inference_provider_invocation(
                home=app_home,
                caller_plugin_id=current.agent_provider_plugin_id,
                command_origin=current.initiator.command_origin,
                payload=native.payload,
                provider_id=current.model_provider_id,
                plugin_source_roots=source_roots,
                vault=vault,
                runtime_loading_result=runtime_loading_result,
                storage_provider=storage_provider,
            )
            native.require_dispatch()
        except CompactionOutcomeUnknown:
            return incomplete_attempt("outcome_unknown")
        except Exception:
            return incomplete_attempt("unavailable")

    def native_guard():
        # Dispatch now checks model and Context facts together in its own read.
        native.require_dispatch()
        return True

    return execute_strict_model_child(
        prepared=child,
        intent_actor_id=current.agent_provider_plugin_id,
        intent_payload_factory=intent_payload,
        pre_provider_revalidation=revalidate_before_provider,
        activity_sink=activity_sink,
        reasoning_effort=reasoning_effort if native is None else native.reasoning_effort,
        native_model_request=None if native is None else native.native_request,
        native_authority_guard=None if native is None else native_guard,
        connection_record_validator=validate_connection,
        context_journal=journal,
        prepared_context=native,
    )


def close_failed_agent_run(
    *,
    app_home: Path,
    decision: Any,
    prepared: PreparedAgentRunBinding,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    failure_reason: str,
    attempt: AgentRunBoundModelAttemptResult | None,
    model_input_message_ids: tuple[str, ...] = (),
    storage_provider=None,
) -> AgentRunInvocationResult:
    result = write_failure_terminal(
        app_home=app_home,
        prepared=prepared,
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
        failure_reason=failure_reason,
        attempt=attempt,
        storage_provider=storage_provider,
    )
    child_id = None if attempt is None else attempt.child_model_invocation_id
    if result.state == "outcome_unknown":
        state = "outcome_unknown"
        reason = OUTCOME_UNKNOWN_REASON
    elif result.state == "structural_invalid":
        state = "unavailable"
        reason = LIFECYCLE_INVALID_REASON
    elif result.state == "failed":
        state = "failed"
        reason = result.reason
    else:
        state = "unavailable"
        reason = TERMINALIZATION_UNAVAILABLE_REASON
    return invocation_result(
        app_home=app_home,
        decision=decision,
        caller_plugin_id=prepared.caller_plugin_id,
        agent_provider_id=prepared.agent_provider_id,
        model_provider_id=prepared.model_provider_id,
        model_id=prepared.selected_model_id,
        state=state,
        reason=reason,
        agent_run_invocation_id=agent_run_invocation_id,
        lifecycle=lifecycle,
        child_model_invocation_id=child_id,
        model_invocation_terminal_event_id=(
            attempt.terminal_event.id
            if attempt is not None and isinstance(attempt.terminal_event, Event)
            else None
        ),
        model_input_message_ids=(
            model_input_message_ids
            if attempt is not None and isinstance(attempt.terminal_event, Event)
            else ()
        ),
        trace_event=result.trace_event,
    )
