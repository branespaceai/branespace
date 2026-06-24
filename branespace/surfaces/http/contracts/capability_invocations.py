from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class CapabilityInvocationEnvelopeMetadataProjection:
    invocation_id: str
    selected_provider_id: str
    selected_provider_plugin_id: str
    selected_capability_name: str
    selected_risk_class: str


@dataclass(frozen=True)
class CapabilityInvocationResponseDataProjection:
    invocation_id: str
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    data: Mapping[str, Any]


@dataclass(frozen=True)
class CapabilityInvocationCommandProjection:
    command_name: str
    command_origin: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    result_state: str
    result_reason: str
    idempotency_state: str | None
    idempotency_reason: str | None
    idempotency_record_state: str | None
    idempotency_failure_category: str | None
    idempotency_failure_reason: str | None
    invocation_state: str | None
    invocation_reason: str | None
    request_envelope: CapabilityInvocationEnvelopeMetadataProjection | None
    response_envelope: CapabilityInvocationResponseDataProjection | None
    trace_state: str | None
    trace_reason: str | None
    trace_event_id: str | None
    trace_event_sequence: int | None


class CapabilityInvocationCommand(Protocol):
    def invoke(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        caller_plugin_id: str,
        capability_name: str,
        provider_id: str | None,
        payload: Mapping[str, Any],
    ) -> CapabilityInvocationCommandProjection:
        raise NotImplementedError
