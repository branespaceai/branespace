from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

TRACE_RECORDED_STATE = "recorded"
TRACE_SKIPPED_STATE = "skipped"
TRACE_FAILED_STATE = "failed"
TRACE_RECORDED_REASON = "trace event recorded."
TRACE_SKIPPED_REASON = "invocation was not trace-eligible."
TRACE_FAILED_REASON = "trace event could not be recorded."


@dataclass(frozen=True)
class CapabilityProviderTracedInvocationResult:
    invocation_result: Any
    trace_state: str
    trace_reason: str
    trace_event_id: str | None
    trace_event_sequence: int | None


@dataclass(frozen=True)
class CapabilityInvocationTraceEntry:
    sequence: int
    event_id: str
    actor_id: str | None
    source: str
    created_at: str
    schema_version: int
    invocation_id: str | None
    command_name: str
    command_origin: str
    caller_plugin_id: str | None
    initiator: Mapping[str, Any] | None
    capability_name: str
    requested_provider_id: str | None
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_capability_name: str | None
    selected_risk_class: str | None
    invocation_state: str
    invocation_reason: str
    provider_error_type: str | None
    provider_error_reason: str | None
    response_error: str | None
    payload_persisted: bool
    response_data_persisted: bool
    protected_resource_invocation: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class InvalidCapabilityInvocationTraceEntry:
    sequence: int
    event_id: str
    created_at: str
    error: str


@dataclass(frozen=True)
class CapabilityInvocationTraceListResult:
    app_home: Path
    database_error: str | None
    after_sequence: int
    limit: int
    returned_count: int
    invalid_trace_count: int
    traces: tuple[CapabilityInvocationTraceEntry, ...]
    invalid_traces: tuple[InvalidCapabilityInvocationTraceEntry, ...]
