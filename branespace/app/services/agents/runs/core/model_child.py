from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import replace
from typing import Any

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.extensions.runtime import (
    handler_ready_active_capabilities,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
    decide_capability_invocation_command,
)
from branespace.app.services.governance.capabilities.invocation_traces.commands import (
    trace_payload_from_result,
)
from branespace.app.services.governance.capabilities.invocation_traces.dtos import (
    TRACE_RECORDED_REASON,
)
from branespace.app.services.governance.capabilities.invocations import (
    CapabilityProviderInvocationResult,
    PreparedCapabilityProviderInvocation,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_untyped_prepared_capability_provider,
)
from branespace.app.services.models.inference.authority_queries import (
    read_exact_model_inference_grant,
)
from branespace.app.services.models.inference.bindings import (
    model_inference_provider_binding_context_from_plan,
    plan_model_inference_provider_bindings,
)
from branespace.app.services.models.inference.invocation_events import (
    ModelInvocationEventContext,
    model_invocation_context_from_prepared,
    model_terminal_fields,
    record_model_invocation_terminal_event_in_current_transaction,
    terminal_metadata_from_result,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_facts import (
    parse_agent_run_memory_aware_model_inference_intent_payload,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_SCHEMA_ID,
)
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    parse_agent_run_model_inference_intent_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_RISK_CLASS,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
    CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON,
    CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON,
    CAPABILITY_INVOCATION_SUCCEEDED_REASON,
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
    CapabilityInvocationResponseEnvelope,
)
from branespace.kernel.domain.capabilities.provider_failures import (
    provider_failure_code_or_default,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
    ModelInferenceContractValidationError,
    ModelInferenceRequest,
    ModelInferenceResponse,
    selected_model_id,
)
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
    ContextualModelInferenceRequest,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    MODEL_RESPONSE_CONTRACT_INVALID_REASON,
    model_invocation_started_payload,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageSession
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
    TransactionScope,
)

from .context import (
    BOUND_MODEL_UNAVAILABLE_REASON,
    AgentRunBoundModelAttemptResult,
    unavailable_attempt_result,
)


def execute_strict_model_child(
    *,
    prepared: PreparedCapabilityProviderInvocation,
    intent_actor_id: str,
    intent_payload_factory: Callable[[str], Mapping[str, Any]],
    pre_provider_revalidation: Callable[[], str | None] | None = None,
    activity_sink: Callable[[str, Mapping[str, Any]], None] | None = None,
    native_model_request=None,
    reasoning_effort=None,
    native_authority_guard=None,
    connection_record_validator=None,
    context_journal=None,
    prepared_context=None,
) -> AgentRunBoundModelAttemptResult:
    request = prepared.request_envelope
    child_invocation_id = getattr(request, "invocation_id", None)
    context = model_invocation_context_from_prepared(prepared)
    if child_invocation_id is None or context is None:
        return unavailable_attempt_result()
    try:
        publication = prepared.runtime_loading_result._publication_metadata
        if (
            publication.storage_provider is not prepared._storage_provider
            or intent_actor_id != context.caller_plugin_id
            or (context_journal is None) != (prepared_context is None)
        ):
            raise ValueError("Model child owner differs from its captured publication.")
        # Caller metadata is captured before opening storage. It confers no authority.
        payload = intent_payload_factory(child_invocation_id)
        storage = RunStorage(prepared._storage_provider, publication.history)
    except Exception:
        return incomplete_attempt("unavailable", child_model_invocation_id=child_invocation_id)

    with closing(storage):
        return _execute_owned_model_child(
            prepared=prepared,
            context=context,
            intent_payload=payload,
            storage=storage,
            pre_provider_revalidation=pre_provider_revalidation,
            activity_sink=activity_sink,
            native_model_request=native_model_request,
            native_authority_guard=native_authority_guard,
            reasoning_effort=reasoning_effort,
            connection_record_validator=connection_record_validator,
            context_journal=context_journal,
            prepared_context=prepared_context,
        )


def _execute_owned_model_child(
    *,
    prepared,
    context,
    intent_payload,
    storage,
    pre_provider_revalidation,
    activity_sink,
    native_model_request,
    native_authority_guard,
    reasoning_effort,
    connection_record_validator,
    context_journal,
    prepared_context,
):
    child_invocation_id = context.invocation_id
    try:
        with storage.write("single_model.claim") as phase:
            failure = revalidate_strict_model_prepared(prepared, storage_phase=phase)
            if failure is not None:
                return incomplete_attempt(failure, child_model_invocation_id=child_invocation_id)
            intent, started = append_model_start_in_current_transaction(
                session=phase.session,
                scope=phase.scope,
                context=context,
                intent_payload=intent_payload,
            )
    except TransactionOutcomeUnknownError, TransactionCommittedCleanupError:
        return incomplete_attempt("outcome_unknown", child_model_invocation_id=child_invocation_id)
    except Exception:
        return incomplete_attempt("unavailable", child_model_invocation_id=child_invocation_id)

    model_activity_sink = None
    if activity_sink is not None:

        def emit_model_activity(kind: str, payload: Mapping[str, Any]) -> None:
            if kind != "output_text_delta":
                raise ValueError("model provider activity is unsupported.")
            activity_sink(kind, payload)

        model_activity_sink = emit_model_activity

    def admit_provider():
        if native_model_request is not None:
            if native_authority_guard is None or native_authority_guard() is not True:
                return "unavailable"
            return None
        if pre_provider_revalidation is not None:
            return pre_provider_revalidation()
        # Standalone host use has no composed parent callback. Its effect admits
        # current authority after the acknowledged claim and before provider entry.
        with storage.read("single_model.dispatch") as phase:
            return revalidate_strict_model_prepared(prepared, storage_phase=phase)

    try:
        result = _invoke_untyped_prepared_capability_provider(
            prepared,
            revalidate=False,
            pre_handler_check=admit_provider,
            activity_sink=model_activity_sink,
            native_model_request=native_model_request,
            model_reasoning_effort=reasoning_effort,
            operation_authority_guard=native_authority_guard,
            connection_record_validator=connection_record_validator,
        )
    except Exception:
        return incomplete_attempt(
            "unavailable",
            child_model_invocation_id=child_invocation_id,
            intent_event=intent,
            started_event=started,
        )
    if result.invocation_state == "outcome_unknown":
        return incomplete_attempt(
            "outcome_unknown",
            child_model_invocation_id=child_invocation_id,
            intent_event=intent,
            started_event=started,
        )
    if result.invocation_state not in {"succeeded", "provider_failed", "response_invalid"}:
        return incomplete_attempt(
            "authority_denied" if result.invocation_state == "admission_denied" else "unavailable",
            child_model_invocation_id=child_invocation_id,
            intent_event=intent,
            started_event=started,
        )
    try:
        with storage.write("single_model.settle") as phase:
            result, terminal, trace = append_model_terminal_and_trace_in_current_transaction(
                session=phase.session,
                scope=phase.scope,
                context=context,
                result=result,
                context_journal=context_journal,
                prepared_context=prepared_context,
            )
    except TransactionOutcomeUnknownError, TransactionCommittedCleanupError:
        return incomplete_attempt(
            "outcome_unknown",
            child_model_invocation_id=child_invocation_id,
            intent_event=intent,
            started_event=started,
        )
    except Exception:
        return incomplete_attempt(
            "provenance_invalid",
            child_model_invocation_id=child_invocation_id,
            intent_event=intent,
            started_event=started,
        )
    attempt_state = {"succeeded": "succeeded", "response_invalid": "response_invalid"}.get(
        result.invocation_state, "failed"
    )
    return AgentRunBoundModelAttemptResult(
        attempt_state=attempt_state,
        provider_result=bound_provider_result(result, trace=trace),
        child_model_invocation_id=child_invocation_id,
        intent_event=intent,
        started_event=started,
        terminal_event=terminal,
        trace_event=trace,
    )


def revalidate_strict_model_prepared(prepared, *, storage_phase) -> str | None:
    """Validate inert routing plus current runtime/grant facts in the owned cut."""
    try:
        storage_phase.require()
        request, runtime = prepared.request_envelope, prepared.runtime_loading_result
        decision = decide_capability_invocation_command(command_origin=request.command_origin)
        if (
            not decision.allowed
            or prepared.preparation.command_allowed is not True
            or request.command_name != decision.command_name
            or prepared.preparation.command_origin != request.command_origin
            or prepared.preparation.command_name != request.command_name
            or prepared.preparation.caller_plugin_id != request.caller_plugin_id
        ):
            return "unavailable"
        context = model_invocation_context_from_prepared(prepared)
        if (
            context is None
            or runtime_admission_unavailable_reason(
                runtime,
                caller_plugin_id=context.caller_plugin_id,
            )
            is not None
        ):
            return "unavailable"
        if not runtime.active_capabilities.plugin_requires(
            context.caller_plugin_id, MODEL_INFER_CAPABILITY_NAME
        ):
            return "unavailable"
        plan = plan_model_inference_provider_bindings(
            active_capabilities=handler_ready_active_capabilities(
                runtime, capability_name=MODEL_INFER_CAPABILITY_NAME
            ),
            primary_provider_id=context.selected_provider_id,
            downstream_provider_id=None,
            downstream_requirements=runtime.model_inference_downstream_requirements,
        )
        binding = model_inference_provider_binding_context_from_plan(plan)
        if (
            binding is None
            or binding != prepared.operation_binding_context
            or binding.downstream_required
            or request.selected_risk_class != RiskClass.HIGH.value
            or request.capability_name != MODEL_INFER_CAPABILITY_NAME
            or binding.primary.provider_plugin_id != context.selected_provider_plugin_id
        ):
            return "unavailable"
        request_type = (
            ModelInferenceRequest
            if context.request_schema_id == MODEL_INFER_REQUEST_SCHEMA_ID
            else ContextualModelInferenceRequest
        )
        request_type.from_payload(request.payload)
        authority = ModelInferenceAuthorityScope.from_parts(
            provider_id=context.selected_provider_id,
            provider_plugin_id=context.selected_provider_plugin_id,
            provider_class=context.provider_class,
            model_id=context.selected_model_id,
            data_egress_class=context.data_egress_class,
            connection_type_id=context.connection_type_id,
        )
        (record,) = read_exact_model_inference_grant(
            app_home=prepared.preparation.app_home,
            storage_provider=prepared._storage_provider,
            runtime_loading_result=runtime,
            expected=ScopedPermissionGrant(
                context.caller_plugin_id,
                MODEL_INFER_CAPABILITY_NAME,
                RiskClass.HIGH,
                authority.schema_id,
                authority.digest,
            ),
            storage_session=storage_phase.session,
            transaction_scope=storage_phase.scope,
        )
        if (
            record is None
            or record.status is not ScopedPermissionGrantStatus.ACTIVE
            or record.authority_scope != authority.payload
        ):
            return "authority_denied"
        storage_phase.require()
    except Exception:
        return "unavailable"
    return None


def _model_intent_payload(context, intent_payload):
    parser = (
        parse_agent_run_memory_aware_model_inference_intent_payload
        if intent_payload.get("schema_id")
        == AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_SCHEMA_ID
        else parse_agent_run_model_inference_intent_payload
    )
    payload = parser(intent_payload)
    expected = {
        "child_model_invocation_id": context.invocation_id,
        "agent_provider_plugin_id": context.caller_plugin_id,
        "model_provider_id": context.selected_provider_id,
        "model_provider_plugin_id": context.selected_provider_plugin_id,
        "selected_model_id": context.selected_model_id,
        "request_schema_id": context.request_schema_id,
        "model_authority_scope_schema_id": context.authority_scope_schema_id,
        "model_authority_scope_digest": context.authority_scope_digest,
    }
    if any(payload[key] != value for key, value in expected.items()):
        raise ValueError("Model child intent does not match invocation context.")
    return payload


def append_model_start_in_current_transaction(*, session, scope, context, intent_payload):
    """The acknowledged intent and model start belong to the same pre-dispatch writer."""
    session.require_participants(scope)
    started = dict(
        event_type=MODEL_INVOCATION_STARTED_EVENT_TYPE,
        source=MODEL_INVOCATION_EVENT_SOURCE,
        actor_id=context.caller_plugin_id,
        payload=_model_started_payload(context),
    )
    intent = dict(
        event_type=AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
        source=AGENT_RUN_EVENT_SOURCE,
        actor_id=context.caller_plugin_id,
        payload=_model_intent_payload(context, intent_payload),
    )
    append = getattr(session, "append_single_model_start", None)
    if callable(append):
        result = append(intent, started, scope=scope)
        if result is not NotImplemented:
            session.require_participants(scope)
            return result
    return tuple(
        _append_event_in_current_transaction(session=session, scope=scope, **event)
        for event in (intent, started)
    )


def append_model_intent_in_current_transaction(
    *,
    session: ConversationStorageSession,
    scope: TransactionScope,
    context: ModelInvocationEventContext,
    intent_payload: Mapping[str, Any],
) -> Event:
    """Append tentative intent after the caller admits the canonical parent."""
    session.require_participants(scope)
    _model_started_payload(context)
    payload = _model_intent_payload(context, intent_payload)
    return _append_event_in_current_transaction(
        session=session,
        scope=scope,
        event_type=AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
        actor_id=context.caller_plugin_id,
        source=AGENT_RUN_EVENT_SOURCE,
        payload=payload,
    )


def append_model_started_in_current_transaction(
    *,
    session: ConversationStorageSession,
    scope: TransactionScope,
    context: ModelInvocationEventContext,
) -> Event:
    """Append tentative start; caller must commit it before provider effects."""
    session.require_participants(scope)
    return _append_event_in_current_transaction(
        session=session,
        scope=scope,
        event_type=MODEL_INVOCATION_STARTED_EVENT_TYPE,
        actor_id=context.caller_plugin_id,
        source=MODEL_INVOCATION_EVENT_SOURCE,
        payload=_model_started_payload(context),
    )


def append_model_terminal_and_trace_in_current_transaction(
    *,
    session: ConversationStorageSession,
    scope: TransactionScope,
    context: ModelInvocationEventContext,
    result: CapabilityProviderInvocationResult,
    context_journal=None,
    prepared_context=None,
) -> tuple[CapabilityProviderInvocationResult, Event, Event]:
    """Append closed child evidence after caller-owned attempt/replay admission.

    No commit, retry, parent authorization, or rewriting of uncertain history is
    performed here. The returned result and events are tentative until commit.
    """
    session.require_participants(scope)
    _validate_result_identity(context, result)
    normalized, terminal_reason = validate_model_result(result)
    metadata = terminal_metadata_from_result(normalized, terminal_reason=terminal_reason)
    trace_fields = dict(
        event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
        actor_id=context.caller_plugin_id,
        source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
        payload=trace_payload_from_result(normalized),
    )
    if context_journal is not None:
        from branespace.app.services.models.context.journal import publish_model_return

        fields = model_terminal_fields(
            context=context,
            terminal_state=metadata.terminal_state,
            terminal_reason=metadata.terminal_reason,
            provider_error_type=metadata.provider_error_type,
            provider_error_reason=metadata.provider_error_reason,
            response_error=metadata.response_error,
        )
        published = publish_model_return(
            context_journal, prepared_context, (fields, trace_fields), session=session, scope=scope
        )
        if published is not NotImplemented:
            return normalized, *published
    terminal = _append_model_terminal_in_current_transaction(
        session=session,
        scope=scope,
        context=context,
        terminal_state=metadata.terminal_state,
        terminal_reason=metadata.terminal_reason,
        provider_error_type=metadata.provider_error_type,
        provider_error_reason=metadata.provider_error_reason,
        response_error=metadata.response_error,
    )
    trace = _append_event_in_current_transaction(session=session, scope=scope, **trace_fields)
    if context_journal is not None:
        context_journal.record_model_use_in_session(
            prepared_context, terminal, session=session, scope=scope
        )
    return normalized, terminal, trace


def _validate_result_identity(
    context: ModelInvocationEventContext,
    result: CapabilityProviderInvocationResult,
) -> None:
    _model_started_payload(context)
    if not isinstance(
        result, CapabilityProviderInvocationResult
    ) or result.invocation_state not in {
        "succeeded",
        "provider_failed",
        "response_invalid",
    }:
        raise ValueError("Model child requires a closed typed provider result.")
    request = result.request_envelope
    if not isinstance(request, CapabilityInvocationRequestEnvelope):
        raise ValueError("Model child result has no typed invocation request.")
    common = {
        "command_name": context.command_name,
        "command_origin": context.command_origin,
        "caller_plugin_id": context.caller_plugin_id,
        "capability_name": context.capability_name,
    }
    expected = common | {
        "invocation_id": context.invocation_id,
        "selected_capability_name": context.capability_name,
        "selected_risk_class": AGENT_RUN_RISK_CLASS,
        "requested_provider_id": context.selected_provider_id,
        "selected_provider_id": context.selected_provider_id,
        "selected_provider_plugin_id": context.selected_provider_plugin_id,
    }
    if (
        not result.command_allowed
        or any(getattr(result, key) != value for key, value in common.items())
        or any(getattr(request, key) != value for key, value in expected.items())
        or result.requested_provider_id != request.requested_provider_id
        or selected_model_id(request.payload) != context.selected_model_id
    ):
        raise ValueError("Model child result does not match invocation context.")
    request_type = (
        ModelInferenceRequest
        if context.request_schema_id == MODEL_INFER_REQUEST_SCHEMA_ID
        else ContextualModelInferenceRequest
    )
    request_type.from_payload(request.payload)
    response = result.response_envelope
    if response is not None and (
        not isinstance(response, CapabilityInvocationResponseEnvelope)
        or response.invocation_id != context.invocation_id
        or response.provider_id != context.selected_provider_id
        or response.provider_plugin_id != context.selected_provider_plugin_id
        or response.capability_name != context.capability_name
    ):
        raise ValueError("Model child response does not match invocation context.")


def _append_event_in_current_transaction(
    *,
    session: ConversationStorageSession,
    scope: TransactionScope,
    event_type: str,
    actor_id: str | None,
    source: str,
    payload: Mapping[str, Any],
) -> Event:
    session.require_participants(scope)
    written = session.events.append_in_current_transaction(
        scope=scope,
        event_type=event_type,
        actor_id=actor_id,
        source=source,
        payload=payload,
    )
    session.require_participants(scope)
    return written


def _model_started_payload(context: ModelInvocationEventContext) -> Mapping[str, Any]:
    if not isinstance(context, ModelInvocationEventContext) or (
        context.capability_name != MODEL_INFER_CAPABILITY_NAME
        or context.request_schema_id
        not in {
            MODEL_INFER_REQUEST_SCHEMA_ID,
            MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
        }
    ):
        raise ValueError("Model child context requires the supported text response profile.")
    authority = ModelInferenceAuthorityScope.from_parts(
        provider_id=context.selected_provider_id,
        provider_plugin_id=context.selected_provider_plugin_id,
        provider_class=context.provider_class,
        model_id=context.selected_model_id,
        data_egress_class=context.data_egress_class,
        connection_type_id=context.connection_type_id,
    )
    if (context.authority_scope_schema_id, context.authority_scope_digest) != (
        authority.schema_id,
        authority.digest,
    ):
        raise ValueError("Model child context does not match its authority scope.")
    return model_invocation_started_payload(
        invocation_id=context.invocation_id,
        command_name=context.command_name,
        command_origin=context.command_origin,
        caller_plugin_id=context.caller_plugin_id,
        capability_name=context.capability_name,
        selected_provider_id=context.selected_provider_id,
        selected_provider_plugin_id=context.selected_provider_plugin_id,
        selected_model_id=context.selected_model_id,
        request_schema_id=context.request_schema_id,
        response_schema_id=MODEL_INFER_RESPONSE_SCHEMA_ID,
        provider_class=context.provider_class,
        data_egress_class=context.data_egress_class,
        connection_type_id=context.connection_type_id,
        authority_scope_schema_id=context.authority_scope_schema_id,
        authority_scope_digest=context.authority_scope_digest,
        payload_persisted=False,
        response_data_persisted=False,
    )


def _append_model_terminal_in_current_transaction(
    *,
    session: ConversationStorageSession,
    scope: TransactionScope,
    context: ModelInvocationEventContext,
    terminal_state: str,
    terminal_reason: str,
    provider_error_type: str | None,
    provider_error_reason: str | None,
    response_error: str | None,
) -> Event:
    session.require_participants(scope)
    _model_started_payload(context)
    written = record_model_invocation_terminal_event_in_current_transaction(
        events=session.events,
        scope=scope,
        context=context,
        terminal_state=terminal_state,
        terminal_reason=terminal_reason,
        provider_error_type=provider_error_type,
        provider_error_reason=provider_error_reason,
        response_error=response_error,
    )
    session.require_participants(scope)
    return written


def validate_model_result(
    result: CapabilityProviderInvocationResult,
) -> tuple[CapabilityProviderInvocationResult, str | None]:
    terminal_reason: str | None = None
    if result.invocation_state == "response_invalid":
        terminal_reason = terminal_metadata_from_result(result).terminal_reason
    elif result.invocation_state == "succeeded":
        try:
            if result.response_envelope is None:
                raise ModelInferenceContractValidationError(
                    "successful model invocation has no response envelope."
                )
            ModelInferenceResponse.from_payload(result.response_envelope.data)
        except ModelInferenceContractValidationError:
            terminal_reason = MODEL_RESPONSE_CONTRACT_INVALID_REASON
            result = replace(
                result,
                invocation_state="response_invalid",
                response_envelope=None,
            )

    if result.invocation_state == "succeeded":
        result = replace(
            result,
            invocation_reason=CAPABILITY_INVOCATION_SUCCEEDED_REASON,
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )
    elif result.invocation_state == "provider_failed":
        result = replace(
            result,
            invocation_reason=CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON,
            response_envelope=None,
            provider_error_type=CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
            provider_error_reason=provider_failure_code_or_default(result.provider_error_reason),
            response_error=None,
        )
    elif result.invocation_state == "response_invalid":
        result = replace(
            result,
            invocation_state="response_invalid",
            invocation_reason=CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON,
            response_envelope=None,
            provider_error_type=None,
            provider_error_reason=None,
            response_error=CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON,
        )
    return result, terminal_reason


def bound_provider_result(
    result: CapabilityProviderInvocationResult,
    *,
    trace: Event,
):
    from branespace.app.services.models.inference.dtos import (
        BoundModelInferenceInvocationResult,
    )

    return BoundModelInferenceInvocationResult(
        invocation_state=result.invocation_state,
        invocation_reason=result.invocation_reason,
        response_envelope=(
            result.response_envelope if result.invocation_state == "succeeded" else None
        ),
        provider_error_type=result.provider_error_type,
        provider_error_reason=result.provider_error_reason,
        response_error=result.response_error,
        trace_state="recorded",
        trace_reason=TRACE_RECORDED_REASON,
        trace_event_id=trace.id,
        trace_event_sequence=trace.sequence,
    )


def incomplete_attempt(
    attempt_state: str,
    *,
    child_model_invocation_id: str | None = None,
    intent_event: Event | None = None,
    started_event: Event | None = None,
    terminal_event: Event | None = None,
) -> AgentRunBoundModelAttemptResult:
    unavailable = unavailable_attempt_result().provider_result
    return AgentRunBoundModelAttemptResult(
        attempt_state=attempt_state,
        provider_result=replace(
            unavailable,
            invocation_reason=BOUND_MODEL_UNAVAILABLE_REASON,
            trace_reason=BOUND_MODEL_UNAVAILABLE_REASON,
        ),
        child_model_invocation_id=child_model_invocation_id,
        intent_event=intent_event,
        started_event=started_event,
        terminal_event=terminal_event,
    )
