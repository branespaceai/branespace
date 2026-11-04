from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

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
from branespace.app.services.governance.permissions.storage import permission_storage_scope
from branespace.app.services.models.inference.commands import (
    prepare_model_inference_provider_invocation,
)
from branespace.app.services.models.inference.invocation_events import (
    ModelInvocationEventContext,
    model_invocation_context_from_prepared,
    record_model_invocation_terminal_event_in_current_transaction,
    terminal_metadata_from_result,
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
    native_authority_guard=None,
    connection_record_validator=None,
) -> AgentRunBoundModelAttemptResult:
    request = prepared.request_envelope
    child_invocation_id = getattr(request, "invocation_id", None)
    context = model_invocation_context_from_prepared(prepared)
    if child_invocation_id is None or context is None:
        return unavailable_attempt_result()

    try:
        intent = append_strict_event(
            app_home=prepared.preparation.app_home,
            event_type=AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
            actor_id=intent_actor_id,
            source=AGENT_RUN_EVENT_SOURCE,
            payload=intent_payload_factory(child_invocation_id),
            storage_provider=prepared._storage_provider,
        )
    except TransactionOutcomeUnknownError:
        return incomplete_attempt(
            "outcome_unknown",
            child_model_invocation_id=child_invocation_id,
        )
    except Exception:
        return incomplete_attempt(
            "unavailable",
            child_model_invocation_id=child_invocation_id,
        )

    revalidation_failure = revalidate_strict_model_prepared(prepared)
    if revalidation_failure is not None:
        return incomplete_attempt(
            revalidation_failure,
            child_model_invocation_id=child_invocation_id,
            intent_event=intent,
        )

    try:
        started = append_model_started_event(
            app_home=prepared.preparation.app_home,
            context=context,
            storage_provider=prepared._storage_provider,
        )
    except TransactionOutcomeUnknownError:
        return incomplete_attempt(
            "outcome_unknown",
            child_model_invocation_id=child_invocation_id,
            intent_event=intent,
        )
    except Exception:
        return incomplete_attempt(
            "provenance_invalid",
            child_model_invocation_id=child_invocation_id,
            intent_event=intent,
        )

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
        return None if pre_provider_revalidation is None else pre_provider_revalidation()

    try:
        result = _invoke_untyped_prepared_capability_provider(
            prepared,
            revalidate=False,
            pre_handler_check=admit_provider,
            activity_sink=model_activity_sink,
            native_model_request=native_model_request,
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
            (
                "authority_denied"
                if result.invocation_state == "admission_denied"
                else "unavailable"
            ),
            child_model_invocation_id=child_invocation_id,
            intent_event=intent,
            started_event=started,
        )
    result, terminal_reason = validate_model_result(result)
    metadata = terminal_metadata_from_result(result, terminal_reason=terminal_reason)
    try:
        terminal = append_model_terminal_event(
            app_home=prepared.preparation.app_home,
            context=context,
            terminal_state=metadata.terminal_state,
            terminal_reason=metadata.terminal_reason,
            provider_error_type=metadata.provider_error_type,
            provider_error_reason=metadata.provider_error_reason,
            response_error=metadata.response_error,
            storage_provider=prepared._storage_provider,
        )
    except TransactionOutcomeUnknownError:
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

    try:
        trace = append_strict_event(
            app_home=prepared.preparation.app_home,
            event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            actor_id=context.caller_plugin_id,
            source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            payload=trace_payload_from_result(result),
            storage_provider=prepared._storage_provider,
        )
    except TransactionOutcomeUnknownError:
        return incomplete_attempt(
            "outcome_unknown",
            child_model_invocation_id=child_invocation_id,
            intent_event=intent,
            started_event=started,
            terminal_event=terminal,
        )
    except Exception:
        return incomplete_attempt(
            "provenance_invalid",
            child_model_invocation_id=child_invocation_id,
            intent_event=intent,
            started_event=started,
            terminal_event=terminal,
        )

    provider_result = bound_provider_result(result, trace=trace)
    if result.invocation_state == "succeeded":
        attempt_state = "succeeded"
    elif result.invocation_state == "response_invalid":
        attempt_state = "response_invalid"
    else:
        attempt_state = "failed"
    return AgentRunBoundModelAttemptResult(
        attempt_state=attempt_state,
        provider_result=provider_result,
        child_model_invocation_id=child_invocation_id,
        intent_event=intent,
        started_event=started,
        terminal_event=terminal,
        trace_event=trace,
    )


def revalidate_strict_model_prepared(
    prepared: PreparedCapabilityProviderInvocation,
) -> str | None:
    request = prepared.request_envelope
    if request is None:
        return "unavailable"
    try:
        current = prepare_model_inference_provider_invocation(
            native_stats_repository=prepared._native_stats_repository,
            home=prepared.preparation.app_home,
            caller_plugin_id=request.caller_plugin_id,
            command_origin=request.command_origin,
            payload=request.payload,
            provider_id=request.selected_provider_id,
            plugin_source_roots=prepared.plugin_source_roots,
            vault=prepared.vault,
            runtime_loading_result=prepared.runtime_loading_result,
            storage_provider=prepared._storage_provider,
        )
    except Exception:
        return "unavailable"
    state = current.preparation.preparation_state
    if state != "ready":
        return "authority_denied" if state == "admission_denied" else "unavailable"
    current_request = current.request_envelope
    if current_request is None:
        return "unavailable"
    if (
        current_request.selected_provider_id != request.selected_provider_id
        or current_request.selected_provider_plugin_id != request.selected_provider_plugin_id
        or current_request.selected_capability_name != request.selected_capability_name
        or current_request.selected_risk_class != request.selected_risk_class
        or current.operation_binding_context != prepared.operation_binding_context
    ):
        return "unavailable"
    return None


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
    payload = parse_agent_run_model_inference_intent_payload(intent_payload)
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
) -> tuple[CapabilityProviderInvocationResult, Event, Event]:
    """Append closed child evidence after caller-owned attempt/replay admission.

    No commit, retry, parent authorization, or rewriting of uncertain history is
    performed here. The returned result and events are tentative until commit.
    """
    session.require_participants(scope)
    _validate_result_identity(context, result)
    normalized, terminal_reason = validate_model_result(result)
    metadata = terminal_metadata_from_result(normalized, terminal_reason=terminal_reason)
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
    trace = _append_event_in_current_transaction(
        session=session,
        scope=scope,
        event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
        actor_id=context.caller_plugin_id,
        source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
        payload=trace_payload_from_result(normalized),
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


def append_strict_event(
    *,
    app_home: Any,
    event_type: str,
    actor_id: str | None,
    source: str,
    payload: Mapping[str, Any],
    storage_provider=None,
) -> Event:
    committed = confirmed = False
    try:
        with (
            permission_storage_scope(
                app_home, storage_provider, preserve_result=lambda: confirmed
            ) as provider,
            provider.session() as session,
        ):
            with session.transaction() as scope:
                written = _append_event_in_current_transaction(
                    session=session,
                    scope=scope,
                    event_type=event_type,
                    actor_id=actor_id,
                    source=source,
                    payload=payload,
                )
            committed = True
            result = _confirm_event(session, written, "strict event")
            confirmed = True
            return result
    except TransactionOutcomeUnknownError:
        raise
    except Exception as exc:
        if committed:
            raise TransactionOutcomeUnknownError(
                "Strict event acknowledgement is unavailable."
            ) from exc
        raise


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


def append_model_started_event(
    *,
    app_home: Any,
    context: ModelInvocationEventContext,
    storage_provider=None,
) -> Event:
    return append_strict_event(
        app_home=app_home,
        event_type=MODEL_INVOCATION_STARTED_EVENT_TYPE,
        actor_id=context.caller_plugin_id,
        source=MODEL_INVOCATION_EVENT_SOURCE,
        payload=_model_started_payload(context),
        storage_provider=storage_provider,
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
        context=context,
        terminal_state=terminal_state,
        terminal_reason=terminal_reason,
        provider_error_type=provider_error_type,
        provider_error_reason=provider_error_reason,
        response_error=response_error,
    )
    session.require_participants(scope)
    return written


def append_model_terminal_event(
    *,
    app_home: Any,
    context: ModelInvocationEventContext,
    terminal_state: str,
    terminal_reason: str,
    provider_error_type: str | None,
    provider_error_reason: str | None,
    response_error: str | None,
    storage_provider=None,
) -> Event:
    committed = confirmed = False
    try:
        with (
            permission_storage_scope(
                app_home, storage_provider, preserve_result=lambda: confirmed
            ) as provider,
            provider.session() as session,
        ):
            with session.transaction() as scope:
                written = _append_model_terminal_in_current_transaction(
                    session=session,
                    scope=scope,
                    context=context,
                    terminal_state=terminal_state,
                    terminal_reason=terminal_reason,
                    provider_error_type=provider_error_type,
                    provider_error_reason=provider_error_reason,
                    response_error=response_error,
                )
            committed = True
            result = _confirm_event(session, written, "strict model terminal")
            confirmed = True
            return result
    except TransactionOutcomeUnknownError:
        raise
    except Exception as exc:
        if committed:
            raise TransactionOutcomeUnknownError(
                "Strict event acknowledgement is unavailable."
            ) from exc
        raise


def _confirm_event(
    session: ConversationStorageSession,
    written: Event,
    description: str,
) -> Event:
    try:
        readback = session.events.get_event(written.id)
    except Exception as exc:
        raise TransactionOutcomeUnknownError(
            f"{description} commit readback could not be completed."
        ) from exc
    if readback != written:
        raise TransactionOutcomeUnknownError(
            f"{description} commit readback did not match the written event."
        )
    return readback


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
