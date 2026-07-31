from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from branespace.app.services.models.inference import prepare_model_inference_provider_invocation
from branespace.app.services.plugin_runtime import PluginRuntimeLoadingResult
from branespace.kernel.domain.agents.agent_run_contracts import (
    AgentRunProviderResult,
    AgentRunResponse,
)
from branespace.kernel.domain.agents.agent_run_facts import (
    agent_run_model_inference_intent_payload_for_initiator,
    build_agent_run_bound_model_inference_request,
)
from branespace.kernel.domain.agents.agent_run_outcomes import (
    classify_agent_run_handler_outcome,
)
from branespace.kernel.domain.agents.agent_run_primitives import (
    AGENT_RUN_EXECUTION_PROFILE,
    AGENT_RUN_HANDLER_OUTCOME_INVALID_REASON,
    AgentRunContractValidationError,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.ports.secrets import SecretVault
from branespace.kernel.services.agent_runs import agent_run_initialized_prefix_matches

from .bindings import PreparedAgentRunBinding
from .context import (
    AgentRunBoundModelAttemptResult,
    AgentRunOperationBindingContext,
    AgentRunProviderInvocationContext,
    BoundModelAttemptController,
)
from .dtos import AgentRunInvocationResult
from .invocation import (
    INITIALIZATION_UNAVAILABLE_REASON,
    PAYLOAD_INVALID_REASON,
    _AgentRunAdmissionPreview,
    _prepare_agent_run_invocation,
    _PreparedAgentRunInvocation,
    invocation_result,
    revalidate_agent_run_child_authority,
    revalidate_agent_run_operation,
)
from .lifecycle import AgentRunLifecycle, initialize_agent_run_lifecycle
from .model_child import execute_strict_model_child, incomplete_attempt
from .terminal_values import (
    LIFECYCLE_INVALID_REASON,
    OUTCOME_UNKNOWN_REASON,
    TERMINALIZATION_UNAVAILABLE_REASON,
    lifecycle_identity,
)
from .terminalization import read_agent_run_facts, write_failure_terminal, write_success_terminal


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
) -> AgentRunInvocationResult:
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
) -> tuple[_AgentRunAdmissionPreview, PluginRuntimeLoadingResult] | AgentRunInvocationResult:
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
    )
    if isinstance(prepared, AgentRunInvocationResult):
        return prepared
    preview = _AgentRunAdmissionPreview(
        app_home=prepared.app_home,
        decision=prepared.decision,
        request=prepared.request,
        requested_agent_provider_id=prepared.requested_agent_provider_id,
        requested_model_provider_id=prepared.requested_model_provider_id,
        selected_agent_provider_id=prepared.binding.agent_provider_id,
        selected_model_id=prepared.selected_model_id,
    )
    return preview, prepared.runtime_loading_result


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
    )
    if isinstance(preparation, AgentRunInvocationResult):
        return preparation
    return _invoke_prepared_agent_run(
        preparation,
        agent_run_invocation_id=agent_run_invocation_id,
    )


def _invoke_prepared_agent_run(
    preparation: _PreparedAgentRunInvocation,
    *,
    agent_run_invocation_id: str | None = None,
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

    try:
        initialized_facts = read_agent_run_facts(
            app_home=app_home,
            job_id=lifecycle.job_id,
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

    current = revalidate_agent_run_operation(
        app_home=app_home,
        prepared=prepared,
        runtime_loading_result=preparation.runtime_loading_result,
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
        )

    def host_attempt(payload: Any) -> AgentRunBoundModelAttemptResult:
        return invoke_bound_model_for_agent(
            app_home=app_home,
            source_roots=source_roots,
            vault=vault,
            prepared=prepared,
            runtime_loading_result=preparation.runtime_loading_result,
            lifecycle=lifecycle,
            agent_run_invocation_id=agent_run_invocation_id,
            payload=payload,
        )

    context = AgentRunProviderInvocationContext(
        operation_binding_context=AgentRunOperationBindingContext(
            schema_version=1,
            execution_profile=AGENT_RUN_EXECUTION_PROFILE,
            binding_digest=prepared.binding.digest,
        ),
        controller=BoundModelAttemptController(host_attempt),
    )
    provider_return: Any = None
    provider_failed = False
    try:
        provider_return = current.agent_handler.handler(request, context)
    except Exception:
        provider_failed = True
    finally:
        snapshot = context._freeze_and_revoke()

    provider_result: AgentRunProviderResult | None = None
    if not provider_failed:
        try:
            provider_result = AgentRunProviderResult.from_payload(provider_return)
        except AgentRunContractValidationError:
            provider_result = None

    try:
        handler_outcome = classify_agent_run_handler_outcome(
            cardinality_violated=snapshot.cardinality_violated,
            attempt_state=(
                snapshot.attempt.attempt_state if snapshot.attempt is not None else None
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
        )

    assert provider_result is not None
    assert snapshot.attempt is not None
    terminal = write_success_terminal(
        app_home=app_home,
        prepared=prepared,
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
        attempt=snapshot.attempt,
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
        )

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
) -> AgentRunBoundModelAttemptResult:
    try:
        request = build_agent_run_bound_model_inference_request(
            payload,
            selected_model_id=prepared.selected_model_id,
        )
    except AgentRunContractValidationError:
        return incomplete_attempt("request_invalid")

    state, current = revalidate_agent_run_child_authority(
        app_home=app_home,
        prepared=prepared,
        runtime_loading_result=runtime_loading_result,
    )
    if current is None:
        return incomplete_attempt(state)

    child = prepare_model_inference_provider_invocation(
        home=app_home,
        caller_plugin_id=current.agent_provider_plugin_id,
        command_origin=current.initiator.command_origin,
        payload=request.payload,
        provider_id=current.model_provider_id,
        plugin_source_roots=source_roots,
        vault=vault,
        runtime_loading_result=runtime_loading_result,
    )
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
        )

    def revalidate_before_provider() -> str | None:
        state, revalidated = revalidate_agent_run_child_authority(
            app_home=app_home,
            prepared=prepared,
            runtime_loading_result=runtime_loading_result,
        )
        return None if revalidated is not None else state

    return execute_strict_model_child(
        prepared=child,
        intent_actor_id=current.agent_provider_plugin_id,
        intent_payload_factory=intent_payload,
        pre_provider_revalidation=revalidate_before_provider,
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
) -> AgentRunInvocationResult:
    result = write_failure_terminal(
        app_home=app_home,
        prepared=prepared,
        lifecycle=lifecycle,
        agent_run_invocation_id=agent_run_invocation_id,
        failure_reason=failure_reason,
        attempt=attempt,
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
        trace_event=result.trace_event,
    )
