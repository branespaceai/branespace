from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from branespace.kernel.domain.json_values import to_json_compatible
from branespace.surfaces.http.contracts.capability_invocations import (
    CapabilityInvocationCommandProjection,
    CapabilityInvocationEnvelopeMetadataProjection,
    CapabilityInvocationResponseDataProjection,
)


class CapabilityInvocationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    caller_plugin_id: str
    capability_name: str
    provider_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class CapabilityInvocationEnvelopeMetadataResponse(BaseModel):
    invocation_id: str
    selected_provider_id: str
    selected_provider_plugin_id: str
    selected_capability_name: str
    selected_risk_class: str

    @classmethod
    def from_projection(
        cls,
        projection: CapabilityInvocationEnvelopeMetadataProjection,
    ) -> CapabilityInvocationEnvelopeMetadataResponse:
        return cls(
            invocation_id=projection.invocation_id,
            selected_provider_id=projection.selected_provider_id,
            selected_provider_plugin_id=projection.selected_provider_plugin_id,
            selected_capability_name=projection.selected_capability_name,
            selected_risk_class=projection.selected_risk_class,
        )


class CapabilityInvocationResponseDataResponse(BaseModel):
    invocation_id: str
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    data: dict[str, Any]

    @classmethod
    def from_projection(
        cls,
        projection: CapabilityInvocationResponseDataProjection,
    ) -> CapabilityInvocationResponseDataResponse:
        return cls(
            invocation_id=projection.invocation_id,
            provider_id=projection.provider_id,
            provider_plugin_id=projection.provider_plugin_id,
            capability_name=projection.capability_name,
            data=plain_response_data(projection.data),
        )


class CapabilityInvocationResponse(BaseModel):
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
    request_envelope: CapabilityInvocationEnvelopeMetadataResponse | None
    response_envelope: CapabilityInvocationResponseDataResponse | None
    trace_state: str | None
    trace_reason: str | None
    trace_event_id: str | None
    trace_event_sequence: int | None

    @classmethod
    def from_projection(
        cls,
        projection: CapabilityInvocationCommandProjection,
    ) -> CapabilityInvocationResponse:
        request_envelope = (
            CapabilityInvocationEnvelopeMetadataResponse.from_projection(
                projection.request_envelope
            )
            if projection.request_envelope is not None
            else None
        )
        response_envelope = (
            CapabilityInvocationResponseDataResponse.from_projection(
                projection.response_envelope
            )
            if projection.response_envelope is not None
            else None
        )
        return cls(
            command_name=projection.command_name,
            command_origin=projection.command_origin,
            caller_plugin_id=projection.caller_plugin_id,
            capability_name=projection.capability_name,
            requested_provider_id=projection.requested_provider_id,
            result_state=projection.result_state,
            result_reason=projection.result_reason,
            idempotency_state=projection.idempotency_state,
            idempotency_reason=projection.idempotency_reason,
            idempotency_record_state=projection.idempotency_record_state,
            idempotency_failure_category=projection.idempotency_failure_category,
            idempotency_failure_reason=projection.idempotency_failure_reason,
            invocation_state=projection.invocation_state,
            invocation_reason=projection.invocation_reason,
            request_envelope=request_envelope,
            response_envelope=response_envelope,
            trace_state=projection.trace_state,
            trace_reason=projection.trace_reason,
            trace_event_id=projection.trace_event_id,
            trace_event_sequence=projection.trace_event_sequence,
        )


def plain_response_data(data: Any) -> dict[str, Any]:
    compatible = to_json_compatible(data)
    if not isinstance(compatible, dict):
        raise ValueError("capability invocation response data must be a JSON object.")
    return compatible
