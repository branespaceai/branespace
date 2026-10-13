"""Read and validate event endpoints for model-inference provenance inspection."""

from __future__ import annotations

from typing import Any

from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    CapabilityInvocationTraceValidationError,
    parse_capability_invocation_trace_payload,
)
from branespace.kernel.domain.models.model_inference_delegation import (
    MODEL_INFERENCE_DELEGATION_EVENT_SOURCE,
    MODEL_INFERENCE_DELEGATION_INTENT_EVENT_TYPE,
    ModelInferenceDelegationValidationError,
    parse_model_inference_delegation_intent_payload,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    ModelInvocationValidationError,
    parse_model_invocation_terminal_payload,
)
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.ports.agents.conversation_storage import ConversationEventStore
from branespace.kernel.ports.substrate.events import EventReadError, EventReadResult

from .dtos import (
    CapabilityInvocationTraceInspectResult,
    ModelInferenceDelegationIntentInspectResult,
    TerminalModelInvocationEventInspectResult,
)

_MODEL_INVOCATION_TERMINAL_EVENT_TYPES = (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
)


def inspect_capability_invocation_trace_event(
    events: ConversationEventStore,
    *,
    event_id: str,
) -> CapabilityInvocationTraceInspectResult:
    try:
        result = event_read_result(events, event_id)
    except EventReadError, EventValidationError:
        return capability_trace_event_error(
            event_id=event_id,
            found=False,
            event_error="trace event unavailable",
        )
    if result is None:
        return capability_trace_event_not_found(event_id)
    return capability_trace_event_from_read_result(result)


def inspect_delegation_intent_event(
    events: ConversationEventStore,
    *,
    event_id: str,
) -> ModelInferenceDelegationIntentInspectResult:
    try:
        result = event_read_result(events, event_id)
    except EventReadError, EventValidationError:
        return delegation_intent_event_error(
            event_id=event_id,
            found=False,
            event_error="delegation intent event unavailable",
        )
    if result is None:
        return delegation_intent_event_not_found(event_id)
    return delegation_intent_event_from_read_result(result)


def inspect_terminal_model_invocation_event(
    events: ConversationEventStore,
    *,
    event_id: str,
) -> TerminalModelInvocationEventInspectResult:
    try:
        result = event_read_result(events, event_id)
    except EventReadError, EventValidationError:
        return terminal_event_error(
            event_id=event_id,
            found=False,
            event_error="terminal event unavailable",
        )
    if result is None:
        return terminal_event_not_found(event_id)
    return terminal_event_from_read_result(result)


def event_read_result(events: ConversationEventStore, event_id: str) -> EventReadResult | None:
    event = events.get_event(event_id)
    if event is None:
        return None
    return EventReadResult(
        event_id=event.id,
        sequence=event.sequence,
        event_type=event.event_type,
        created_at=event.created_at,
        event=event,
        error=None,
    )


def delegation_intent_event_from_read_result(
    result: EventReadResult,
) -> ModelInferenceDelegationIntentInspectResult:
    event = result.event
    if event is None:
        return delegation_intent_event_error(
            event_id=result.event_id,
            found=True,
            event_type=result.event_type,
            sequence=result.sequence,
            created_at=result.created_at,
            event_error="delegation intent event invalid",
        )
    if event.event_type != MODEL_INFERENCE_DELEGATION_INTENT_EVENT_TYPE:
        return delegation_intent_event_error(
            event_id=event.id,
            found=True,
            event_type=event.event_type,
            sequence=event.sequence,
            created_at=event.created_at,
            actor_id=event.actor_id,
            event_error="delegation intent event type unsupported",
        )
    if event.source != MODEL_INFERENCE_DELEGATION_EVENT_SOURCE:
        return delegation_intent_event_error(
            event_id=event.id,
            found=True,
            event_type=event.event_type,
            sequence=event.sequence,
            created_at=event.created_at,
            actor_id=event.actor_id,
            event_error="delegation intent event source unsupported",
        )
    try:
        payload = parse_model_inference_delegation_intent_payload(event.payload)
    except ModelInferenceDelegationValidationError:
        return delegation_intent_event_error(
            event_id=event.id,
            found=True,
            event_type=event.event_type,
            sequence=event.sequence,
            created_at=event.created_at,
            actor_id=event.actor_id,
            event_error="delegation intent event payload invalid",
        )

    return ModelInferenceDelegationIntentInspectResult(
        event_id=event.id,
        found=True,
        event_type=event.event_type,
        sequence=event.sequence,
        created_at=event.created_at,
        actor_id=event.actor_id,
        parent_invocation_id=text_or_none(payload["parent_invocation_id"]),
        original_caller_plugin_id=text_or_none(payload["original_caller_plugin_id"]),
        delegator_plugin_id=text_or_none(payload["delegator_plugin_id"]),
        capability_name=text_or_none(payload["capability_name"]),
        primary_provider_id=text_or_none(payload["primary_provider_id"]),
        primary_provider_plugin_id=text_or_none(payload["primary_provider_plugin_id"]),
        downstream_provider_id=text_or_none(payload["downstream_provider_id"]),
        downstream_provider_plugin_id=text_or_none(payload["downstream_provider_plugin_id"]),
        selected_model_id=text_or_none(payload["selected_model_id"]),
        execution_profile=text_or_none(payload["execution_profile"]),
        binding_digest=text_or_none(payload["binding_digest"]),
        payload_persisted=bool_or_none(payload["payload_persisted"]),
        response_data_persisted=bool_or_none(payload["response_data_persisted"]),
        event_error=None,
    )


def capability_trace_event_from_read_result(
    result: EventReadResult,
) -> CapabilityInvocationTraceInspectResult:
    event = result.event
    if event is None:
        return capability_trace_event_error(
            event_id=result.event_id,
            found=True,
            event_type=result.event_type,
            sequence=result.sequence,
            created_at=result.created_at,
            event_error="trace event invalid",
        )
    if event.event_type != CAPABILITY_INVOCATION_TRACED_EVENT_TYPE:
        return capability_trace_event_error(
            event_id=event.id,
            found=True,
            event_type=event.event_type,
            sequence=event.sequence,
            created_at=event.created_at,
            event_error="trace event type unsupported",
        )
    if event.source != CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE:
        return capability_trace_event_error(
            event_id=event.id,
            found=True,
            event_type=event.event_type,
            sequence=event.sequence,
            created_at=event.created_at,
            event_error="trace event source unsupported",
        )
    try:
        payload = parse_capability_invocation_trace_payload(event.payload)
    except CapabilityInvocationTraceValidationError:
        return capability_trace_event_error(
            event_id=event.id,
            found=True,
            event_type=event.event_type,
            sequence=event.sequence,
            created_at=event.created_at,
            event_error="trace event payload invalid",
        )

    return CapabilityInvocationTraceInspectResult(
        event_id=event.id,
        found=True,
        event_type=event.event_type,
        sequence=event.sequence,
        created_at=event.created_at,
        invocation_id=text_or_none(payload["invocation_id"]),
        command_name=text_or_none(payload["command_name"]),
        command_origin=text_or_none(payload["command_origin"]),
        caller_plugin_id=text_or_none(payload["caller_plugin_id"]),
        capability_name=text_or_none(payload["capability_name"]),
        requested_provider_id=text_or_none(payload["requested_provider_id"]),
        selected_provider_id=text_or_none(payload["selected_provider_id"]),
        selected_provider_plugin_id=text_or_none(payload["selected_provider_plugin_id"]),
        selected_capability_name=text_or_none(payload["selected_capability_name"]),
        selected_risk_class=text_or_none(payload["selected_risk_class"]),
        invocation_state=text_or_none(payload["invocation_state"]),
        invocation_reason=text_or_none(payload["invocation_reason"]),
        provider_error_type=text_or_none(payload["provider_error_type"]),
        provider_error_reason=text_or_none(payload["provider_error_reason"]),
        response_error=text_or_none(payload["response_error"]),
        payload_persisted=bool_or_none(payload["payload_persisted"]),
        response_data_persisted=bool_or_none(payload["response_data_persisted"]),
        event_error=None,
    )


def terminal_event_from_read_result(
    result: EventReadResult,
) -> TerminalModelInvocationEventInspectResult:
    event = result.event
    if event is None:
        return terminal_event_error(
            event_id=result.event_id,
            found=True,
            event_type=result.event_type,
            sequence=result.sequence,
            created_at=result.created_at,
            event_error="terminal event invalid",
        )
    if event.event_type not in _MODEL_INVOCATION_TERMINAL_EVENT_TYPES:
        return terminal_event_error(
            event_id=event.id,
            found=True,
            event_type=event.event_type,
            sequence=event.sequence,
            created_at=event.created_at,
            event_error="terminal event type unsupported",
        )
    if event.source != MODEL_INVOCATION_EVENT_SOURCE:
        return terminal_event_error(
            event_id=event.id,
            found=True,
            event_type=event.event_type,
            sequence=event.sequence,
            created_at=event.created_at,
            event_error="terminal event source unsupported",
        )
    try:
        payload = parse_model_invocation_terminal_payload(event.payload)
        if event.event_type != f"kernel.model.invocation.{payload['terminal_state']}":
            raise ModelInvocationValidationError("Terminal state contradicts the event type.")
    except ModelInvocationValidationError:
        return terminal_event_error(
            event_id=event.id,
            found=True,
            event_type=event.event_type,
            sequence=event.sequence,
            created_at=event.created_at,
            event_error="terminal event payload invalid",
        )

    return TerminalModelInvocationEventInspectResult(
        event_id=event.id,
        found=True,
        event_type=event.event_type,
        sequence=event.sequence,
        created_at=event.created_at,
        terminal_state=text_or_none(payload["terminal_state"]),
        caller_plugin_id=text_or_none(payload["caller_plugin_id"]),
        selected_provider_id=text_or_none(payload["selected_provider_id"]),
        selected_provider_plugin_id=text_or_none(payload["selected_provider_plugin_id"]),
        selected_model_id=text_or_none(payload["selected_model_id"]),
        request_schema_id=text_or_none(payload["request_schema_id"]),
        response_schema_id=text_or_none(payload["response_schema_id"]),
        provider_class=text_or_none(payload["provider_class"]),
        data_egress_class=text_or_none(payload["data_egress_class"]),
        connection_type_id=text_or_none(payload["connection_type_id"]),
        authority_scope_schema_id=text_or_none(payload["authority_scope_schema_id"]),
        authority_scope_digest=text_or_none(payload["authority_scope_digest"]),
        terminal_reason=text_or_none(payload["terminal_reason"]),
        event_error=None,
        invocation_id=text_or_none(payload["invocation_id"]),
    )


def capability_trace_event_not_found(event_id: str) -> CapabilityInvocationTraceInspectResult:
    return capability_trace_event_error(
        event_id=event_id,
        found=False,
        event_error="trace event not found",
    )


def terminal_event_not_found(event_id: str) -> TerminalModelInvocationEventInspectResult:
    return terminal_event_error(
        event_id=event_id,
        found=False,
        event_error="terminal event not found",
    )


def delegation_intent_event_not_found(
    event_id: str,
) -> ModelInferenceDelegationIntentInspectResult:
    return delegation_intent_event_error(
        event_id=event_id,
        found=False,
        event_error="delegation intent event not found",
    )


def delegation_intent_event_error(
    *,
    event_id: str,
    found: bool,
    event_error: str,
    event_type: str | None = None,
    sequence: int | None = None,
    created_at: str | None = None,
    actor_id: str | None = None,
) -> ModelInferenceDelegationIntentInspectResult:
    return ModelInferenceDelegationIntentInspectResult(
        event_id=event_id,
        found=found,
        event_type=event_type,
        sequence=sequence,
        created_at=created_at,
        actor_id=actor_id,
        parent_invocation_id=None,
        original_caller_plugin_id=None,
        delegator_plugin_id=None,
        capability_name=None,
        primary_provider_id=None,
        primary_provider_plugin_id=None,
        downstream_provider_id=None,
        downstream_provider_plugin_id=None,
        selected_model_id=None,
        execution_profile=None,
        binding_digest=None,
        payload_persisted=None,
        response_data_persisted=None,
        event_error=event_error,
    )


def capability_trace_event_error(
    *,
    event_id: str,
    found: bool,
    event_error: str,
    event_type: str | None = None,
    sequence: int | None = None,
    created_at: str | None = None,
) -> CapabilityInvocationTraceInspectResult:
    return CapabilityInvocationTraceInspectResult(
        event_id=event_id,
        found=found,
        event_type=event_type,
        sequence=sequence,
        created_at=created_at,
        invocation_id=None,
        command_name=None,
        command_origin=None,
        caller_plugin_id=None,
        capability_name=None,
        requested_provider_id=None,
        selected_provider_id=None,
        selected_provider_plugin_id=None,
        selected_capability_name=None,
        selected_risk_class=None,
        invocation_state=None,
        invocation_reason=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
        payload_persisted=None,
        response_data_persisted=None,
        event_error=event_error,
    )


def terminal_event_error(
    *,
    event_id: str,
    found: bool,
    event_error: str,
    event_type: str | None = None,
    sequence: int | None = None,
    created_at: str | None = None,
) -> TerminalModelInvocationEventInspectResult:
    return TerminalModelInvocationEventInspectResult(
        event_id=event_id,
        found=found,
        event_type=event_type,
        sequence=sequence,
        created_at=created_at,
        terminal_state=None,
        caller_plugin_id=None,
        selected_provider_id=None,
        selected_provider_plugin_id=None,
        selected_model_id=None,
        request_schema_id=None,
        response_schema_id=None,
        provider_class=None,
        data_egress_class=None,
        connection_type_id=None,
        authority_scope_schema_id=None,
        authority_scope_digest=None,
        terminal_reason=None,
        event_error=event_error,
    )


def text_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def bool_or_none(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None
