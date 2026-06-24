from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CapabilityInvocationEnvelopeMetadata:
    invocation_id: str
    selected_provider_id: str
    selected_provider_plugin_id: str
    selected_capability_name: str
    selected_risk_class: str


@dataclass(frozen=True)
class CapabilityInvocationResponseData:
    invocation_id: str
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    data: Mapping[str, Any]


@dataclass(frozen=True)
class LocalHttpCapabilityInvocationResult:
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
    request_envelope: CapabilityInvocationEnvelopeMetadata | None
    response_envelope: CapabilityInvocationResponseData | None
    trace_state: str | None
    trace_reason: str | None
    trace_event_id: str | None
    trace_event_sequence: int | None
