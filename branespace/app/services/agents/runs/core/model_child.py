from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import closing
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
from branespace.app.services.models.inference.commands import (
    prepare_model_inference_provider_invocation,
)
from branespace.app.services.models.inference.invocation_events import (
    ModelInvocationEventContext,
    model_invocation_context_from_prepared,
    terminal_metadata_from_result,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
    CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON,
    CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON,
    CAPABILITY_INVOCATION_SUCCEEDED_REASON,
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.capabilities.provider_failures import (
    provider_failure_code_or_default,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_RESPONSE_SCHEMA_ID,
    ModelInferenceContractValidationError,
    ModelInferenceResponse,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    MODEL_RESPONSE_CONTRACT_INVALID_REASON,
    model_invocation_started_payload,
    model_invocation_terminal_payload,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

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

    try:
        result = _invoke_untyped_prepared_capability_provider(
            prepared,
            revalidate=False,
            pre_handler_check=pre_provider_revalidation,
            activity_sink=model_activity_sink,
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
            home=prepared.preparation.app_home,
            caller_plugin_id=request.caller_plugin_id,
            command_origin=request.command_origin,
            payload=request.payload,
            provider_id=request.selected_provider_id,
            plugin_source_roots=prepared.plugin_source_roots,
            vault=prepared.vault,
            runtime_loading_result=prepared.runtime_loading_result,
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


def append_strict_event(
    *,
    app_home: Any,
    event_type: str,
    actor_id: str | None,
    source: str,
    payload: Mapping[str, Any],
) -> Event:
    with closing(connect_existing_database(database_path(app_home))) as connection:
        events = SQLiteEventStore(connection)
        transactions = SQLiteUnitOfWork(connection)
        with transactions.transaction() as scope:
            transactions.require_active(scope)
            written = events.append(
                event_type=event_type,
                actor_id=actor_id,
                source=source,
                payload=payload,
            )
        try:
            readback = events.get_event(written.id)
        except Exception as exc:
            raise TransactionOutcomeUnknownError(
                "strict event commit readback could not be completed."
            ) from exc
        if readback != written:
            raise TransactionOutcomeUnknownError(
                "strict event commit readback did not match the written event."
            )
        return readback


def append_model_started_event(
    *,
    app_home: Any,
    context: ModelInvocationEventContext,
) -> Event:
    return append_strict_event(
        app_home=app_home,
        event_type=MODEL_INVOCATION_STARTED_EVENT_TYPE,
        actor_id=context.caller_plugin_id,
        source=MODEL_INVOCATION_EVENT_SOURCE,
        payload=model_invocation_started_payload(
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
        ),
    )


def append_model_terminal_event(
    *,
    app_home: Any,
    context: ModelInvocationEventContext,
    terminal_state: str,
    terminal_reason: str,
    provider_error_type: str | None,
    provider_error_reason: str | None,
    response_error: str | None,
) -> Event:
    with closing(connect_existing_database(database_path(app_home))) as connection:
        events = SQLiteEventStore(connection)
        transactions = SQLiteUnitOfWork(connection)
        with transactions.transaction() as scope:
            transactions.require_active(scope)
            event_types = {
                "completed": MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                "failed": MODEL_INVOCATION_FAILED_EVENT_TYPE,
                "response_invalid": MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
            }
            written = events.append(
                event_type=event_types[terminal_state],
                actor_id=context.caller_plugin_id,
                source=MODEL_INVOCATION_EVENT_SOURCE,
                payload=model_invocation_terminal_payload(
                    invocation_id=context.invocation_id,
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
                    terminal_state=terminal_state,
                    terminal_reason=terminal_reason,
                    provider_error_type=provider_error_type,
                    provider_error_reason=provider_error_reason,
                    response_error=response_error,
                    usage_summary={},
                    provider_trace_summary={},
                    payload_persisted=False,
                    response_data_persisted=False,
                ),
            )
        try:
            readback = events.get_event(written.id)
        except Exception as exc:
            raise TransactionOutcomeUnknownError(
                "strict model terminal commit readback could not be completed."
            ) from exc
        if readback != written:
            raise TransactionOutcomeUnknownError(
                "strict model terminal commit readback did not match the written event."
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
