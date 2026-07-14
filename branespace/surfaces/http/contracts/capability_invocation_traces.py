from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class CapabilityInvocationTraceProjection:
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


@dataclass(frozen=True)
class InvalidCapabilityInvocationTraceProjection:
    sequence: int
    event_id: str
    created_at: str
    error: str


@dataclass(frozen=True)
class CapabilityInvocationTraceListProjection:
    app_home: str
    database_error: str | None
    after_sequence: int
    limit: int
    returned_count: int
    invalid_trace_count: int
    traces: tuple[CapabilityInvocationTraceProjection, ...]
    invalid_traces: tuple[InvalidCapabilityInvocationTraceProjection, ...]


class CapabilityInvocationTraceReader(Protocol):
    def list_traces(
        self,
        *,
        after_sequence: int,
        limit: int,
    ) -> CapabilityInvocationTraceListProjection: ...
