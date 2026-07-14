from __future__ import annotations

from pathlib import Path

from branespace.app.services.capability_invocation_traces import (
    CapabilityInvocationTraceEntry,
    CapabilityInvocationTraceListResult,
    InvalidCapabilityInvocationTraceEntry,
    list_capability_invocation_traces,
)
from branespace.surfaces.http.contracts.capability_invocation_traces import (
    CapabilityInvocationTraceListProjection,
    CapabilityInvocationTraceProjection,
    InvalidCapabilityInvocationTraceProjection,
)


class AppCapabilityInvocationTraceReader:
    def __init__(self, *, app_home: Path) -> None:
        self._app_home = app_home

    def list_traces(
        self,
        *,
        after_sequence: int,
        limit: int,
    ) -> CapabilityInvocationTraceListProjection:
        return capability_invocation_trace_list_projection_from_result(
            list_capability_invocation_traces(
                home=self._app_home,
                after_sequence=after_sequence,
                limit=limit,
            )
        )


def capability_invocation_trace_list_projection_from_result(
    result: CapabilityInvocationTraceListResult,
) -> CapabilityInvocationTraceListProjection:
    return CapabilityInvocationTraceListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        after_sequence=result.after_sequence,
        limit=result.limit,
        returned_count=result.returned_count,
        invalid_trace_count=result.invalid_trace_count,
        traces=tuple(
            capability_invocation_trace_projection_from_entry(trace) for trace in result.traces
        ),
        invalid_traces=tuple(
            invalid_capability_invocation_trace_projection_from_entry(invalid_trace)
            for invalid_trace in result.invalid_traces
        ),
    )


def capability_invocation_trace_projection_from_entry(
    entry: CapabilityInvocationTraceEntry,
) -> CapabilityInvocationTraceProjection:
    return CapabilityInvocationTraceProjection(
        sequence=entry.sequence,
        event_id=entry.event_id,
        actor_id=entry.actor_id,
        source=entry.source,
        created_at=entry.created_at,
        schema_version=entry.schema_version,
        invocation_id=entry.invocation_id,
        command_name=entry.command_name,
        command_origin=entry.command_origin,
        caller_plugin_id=entry.caller_plugin_id,
        initiator=entry.initiator,
        capability_name=entry.capability_name,
        requested_provider_id=entry.requested_provider_id,
        selected_provider_id=entry.selected_provider_id,
        selected_provider_plugin_id=entry.selected_provider_plugin_id,
        selected_capability_name=entry.selected_capability_name,
        selected_risk_class=entry.selected_risk_class,
        invocation_state=entry.invocation_state,
        invocation_reason=entry.invocation_reason,
        provider_error_type=entry.provider_error_type,
        provider_error_reason=entry.provider_error_reason,
        response_error=entry.response_error,
        payload_persisted=entry.payload_persisted,
        response_data_persisted=entry.response_data_persisted,
    )


def invalid_capability_invocation_trace_projection_from_entry(
    entry: InvalidCapabilityInvocationTraceEntry,
) -> InvalidCapabilityInvocationTraceProjection:
    return InvalidCapabilityInvocationTraceProjection(
        sequence=entry.sequence,
        event_id=entry.event_id,
        created_at=entry.created_at,
        error=entry.error,
    )
