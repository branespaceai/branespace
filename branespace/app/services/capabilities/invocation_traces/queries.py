from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.events.store import (
    EventReadError,
    EventReadResult,
    read_event_results_by_type_after,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    CapabilityInvocationTraceValidationError,
    parse_capability_invocation_trace_payload_union,
)
from branespace.kernel.domain.substrate.events import Event

from .dtos import (
    CapabilityInvocationTraceEntry,
    CapabilityInvocationTraceListResult,
    InvalidCapabilityInvocationTraceEntry,
)

DEFAULT_TRACE_LIMIT = 50
MAX_TRACE_LIMIT = 100


def list_capability_invocation_traces(
    *,
    home: Path | None,
    after_sequence: int = 0,
    limit: int = DEFAULT_TRACE_LIMIT,
) -> CapabilityInvocationTraceListResult:
    normalized_after_sequence = _validate_after_sequence(after_sequence)
    normalized_limit = _validate_limit(limit)
    app_home = resolve_home(home)
    db_path = database_path(app_home)

    if not db_path.is_file():
        return CapabilityInvocationTraceListResult(
            app_home=app_home,
            database_error="database does not exist.",
            after_sequence=normalized_after_sequence,
            limit=normalized_limit,
            returned_count=0,
            invalid_trace_count=0,
            traces=(),
            invalid_traces=(),
        )

    try:
        event_results = read_event_results_by_type_after(
            db_path,
            event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            after_sequence=normalized_after_sequence,
            limit=normalized_limit,
        )
    except EventReadError as exc:
        return CapabilityInvocationTraceListResult(
            app_home=app_home,
            database_error=str(exc),
            after_sequence=normalized_after_sequence,
            limit=normalized_limit,
            returned_count=0,
            invalid_trace_count=0,
            traces=(),
            invalid_traces=(),
        )

    traces: list[CapabilityInvocationTraceEntry] = []
    invalid_traces: list[InvalidCapabilityInvocationTraceEntry] = []
    for event_result in event_results:
        if event_result.event is None:
            invalid_traces.append(_invalid_trace_entry_from_read_result(event_result))
            continue
        try:
            traces.append(_trace_entry_from_event(event_result.event))
        except CapabilityInvocationTraceValidationError as exc:
            invalid_traces.append(
                _invalid_trace_entry_from_event(event_result.event, error=str(exc))
            )

    return CapabilityInvocationTraceListResult(
        app_home=app_home,
        database_error=None,
        after_sequence=normalized_after_sequence,
        limit=normalized_limit,
        returned_count=len(event_results),
        invalid_trace_count=len(invalid_traces),
        traces=tuple(traces),
        invalid_traces=tuple(invalid_traces),
    )


def _validate_after_sequence(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("after_sequence must be an integer.")
    if value < 0:
        raise ValueError("after_sequence must be non-negative.")
    return value


def _validate_limit(value: int) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 1
        or value > MAX_TRACE_LIMIT
    ):
        raise ValueError(f"limit must be between 1 and {MAX_TRACE_LIMIT}.")
    return value


def _trace_entry_from_event(event: Event) -> CapabilityInvocationTraceEntry:
    if event.event_type != CAPABILITY_INVOCATION_TRACED_EVENT_TYPE:
        raise CapabilityInvocationTraceValidationError(
            "event type does not match capability invocation trace event."
        )
    if event.source != CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE:
        raise CapabilityInvocationTraceValidationError(
            "trace event source does not match expected source."
        )

    if event.payload.get("schema_version") == 3:
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.direct_invocations import (
            parse_direct_resource_trace,
        )

        try:
            payload = parse_direct_resource_trace(event.payload)
        except ValueError:
            raise CapabilityInvocationTraceValidationError(
                "protected-resource trace is invalid."
            ) from None
    else:
        payload = parse_capability_invocation_trace_payload_union(event.payload)
    expected_actor = (
        payload["caller_plugin_id"]
        if payload["schema_version"] != 2
        else payload["initiator"]["actor_id"]
    )
    if event.actor_id != expected_actor:
        raise CapabilityInvocationTraceValidationError(
            "trace event actor does not match caller identity."
        )
    return CapabilityInvocationTraceEntry(
        sequence=event.sequence,
        event_id=event.id,
        actor_id=event.actor_id,
        source=event.source,
        created_at=event.created_at,
        schema_version=payload["schema_version"],
        invocation_id=payload["invocation_id"],
        command_name=payload["command_name"],
        command_origin=payload["command_origin"],
        caller_plugin_id=payload.get("caller_plugin_id"),
        initiator=payload.get("initiator"),
        capability_name=payload["capability_name"],
        requested_provider_id=payload["requested_provider_id"],
        selected_provider_id=payload["selected_provider_id"],
        selected_provider_plugin_id=payload["selected_provider_plugin_id"],
        selected_capability_name=payload["selected_capability_name"],
        selected_risk_class=payload["selected_risk_class"],
        invocation_state=payload["invocation_state"],
        invocation_reason=payload["invocation_reason"],
        provider_error_type=payload["provider_error_type"],
        provider_error_reason=payload["provider_error_reason"],
        response_error=payload["response_error"],
        payload_persisted=payload["payload_persisted"],
        response_data_persisted=payload["response_data_persisted"],
        protected_resource_invocation=payload.get("protected_resource_invocation"),
    )


def _invalid_trace_entry_from_event(
    event: Event,
    *,
    error: str,
) -> InvalidCapabilityInvocationTraceEntry:
    return InvalidCapabilityInvocationTraceEntry(
        sequence=event.sequence,
        event_id=event.id,
        created_at=event.created_at,
        error=error,
    )


def _invalid_trace_entry_from_read_result(
    event_result: EventReadResult,
) -> InvalidCapabilityInvocationTraceEntry:
    return InvalidCapabilityInvocationTraceEntry(
        sequence=event_result.sequence,
        event_id=event_result.event_id,
        created_at=event_result.created_at,
        error=event_result.error or "event row could not be materialized.",
    )
