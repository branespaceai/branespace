from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from branespace.surfaces.http.contracts.capability_invocation_traces import (
    CapabilityInvocationTraceListProjection,
    CapabilityInvocationTraceProjection,
    InvalidCapabilityInvocationTraceProjection,
)


class _CapabilityInvocationTraceResponseBase(BaseModel):
    sequence: int
    event_id: str
    actor_id: str | None
    source: str
    created_at: str
    invocation_id: str | None
    command_name: str
    command_origin: str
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



class CapabilityInvocationTraceV1Response(_CapabilityInvocationTraceResponseBase):
    schema_version: Literal[1]
    caller_plugin_id: str


class CapabilityInvocationTraceV2Response(_CapabilityInvocationTraceResponseBase):
    schema_version: Literal[2]
    initiator: dict[str, Any]


CapabilityInvocationTraceResponse = Annotated[
    CapabilityInvocationTraceV1Response | CapabilityInvocationTraceV2Response,
    Field(discriminator="schema_version"),
]


def capability_invocation_trace_response_from_projection(
    projection: CapabilityInvocationTraceProjection,
) -> CapabilityInvocationTraceV1Response | CapabilityInvocationTraceV2Response:
    common = {
        "sequence": projection.sequence,
        "event_id": projection.event_id,
        "actor_id": projection.actor_id,
        "source": projection.source,
        "created_at": projection.created_at,
        "invocation_id": projection.invocation_id,
        "command_name": projection.command_name,
        "command_origin": projection.command_origin,
        "capability_name": projection.capability_name,
        "requested_provider_id": projection.requested_provider_id,
        "selected_provider_id": projection.selected_provider_id,
        "selected_provider_plugin_id": projection.selected_provider_plugin_id,
        "selected_capability_name": projection.selected_capability_name,
        "selected_risk_class": projection.selected_risk_class,
        "invocation_state": projection.invocation_state,
        "invocation_reason": projection.invocation_reason,
        "provider_error_type": projection.provider_error_type,
        "provider_error_reason": projection.provider_error_reason,
        "response_error": projection.response_error,
        "payload_persisted": projection.payload_persisted,
        "response_data_persisted": projection.response_data_persisted,
    }
    if projection.schema_version == 1:
        if projection.caller_plugin_id is None or projection.initiator is not None:
            raise ValueError("trace caller identity does not match schema_version.")
        return CapabilityInvocationTraceV1Response(
            schema_version=1,
            caller_plugin_id=projection.caller_plugin_id,
            **common,
        )
    if projection.schema_version == 2:
        if projection.caller_plugin_id is not None or projection.initiator is None:
            raise ValueError("trace caller identity does not match schema_version.")
        return CapabilityInvocationTraceV2Response(
            schema_version=2,
            initiator=dict(projection.initiator),
            **common,
        )
    raise ValueError("trace schema_version is unsupported.")


class InvalidCapabilityInvocationTraceResponse(BaseModel):
    sequence: int
    event_id: str
    created_at: str
    error: str

    @classmethod
    def from_projection(
        cls,
        projection: InvalidCapabilityInvocationTraceProjection,
    ) -> InvalidCapabilityInvocationTraceResponse:
        return cls(
            sequence=projection.sequence,
            event_id=projection.event_id,
            created_at=projection.created_at,
            error=projection.error,
        )


class CapabilityInvocationTraceListResponse(BaseModel):
    app_home: str
    database_error: str | None
    after_sequence: int
    limit: int
    returned_count: int
    invalid_trace_count: int
    traces: tuple[CapabilityInvocationTraceResponse, ...]
    invalid_traces: tuple[InvalidCapabilityInvocationTraceResponse, ...]

    @classmethod
    def from_projection(
        cls,
        projection: CapabilityInvocationTraceListProjection,
    ) -> CapabilityInvocationTraceListResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            after_sequence=projection.after_sequence,
            limit=projection.limit,
            returned_count=projection.returned_count,
            invalid_trace_count=projection.invalid_trace_count,
            traces=tuple(
                capability_invocation_trace_response_from_projection(trace)
                for trace in projection.traces
            ),
            invalid_traces=tuple(
                InvalidCapabilityInvocationTraceResponse.from_projection(invalid_trace)
                for invalid_trace in projection.invalid_traces
            ),
        )
