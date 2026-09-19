from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.surfaces.http.features.governance.capabilities.contracts import (
    CapabilityCatalogProjection,
    CapabilityDeclarationProjection,
    CapabilityInvocationCommandProjection,
    CapabilityInvocationEnvelopeMetadataProjection,
    CapabilityInvocationPreflightProjection,
    CapabilityInvocationPreflightProviderProjection,
    CapabilityInvocationResponseDataProjection,
    CapabilityInvocationTraceListProjection,
    CapabilityInvocationTraceProjection,
    CapabilitySourceConflictProjection,
    CapabilitySourceErrorProjection,
    InvalidCapabilityInvocationTraceProjection,
)


class CapabilitySourceErrorResponse(BaseModel):
    manifest_path: str
    message: str

    @classmethod
    def from_projection(
        cls,
        error: CapabilitySourceErrorProjection,
    ) -> CapabilitySourceErrorResponse:
        return cls(manifest_path=error.manifest_path, message=error.message)


class CapabilitySourceConflictResponse(BaseModel):
    canonical_id: str
    manifest_paths: tuple[str, ...]

    @classmethod
    def from_projection(
        cls,
        conflict: CapabilitySourceConflictProjection,
    ) -> CapabilitySourceConflictResponse:
        return cls(canonical_id=conflict.canonical_id, manifest_paths=conflict.manifest_paths)


class CapabilityDeclarationResponse(BaseModel):
    capability_name: str
    plugin_id: str
    direction: str
    risk_class: str | None

    @classmethod
    def from_projection(
        cls,
        declaration: CapabilityDeclarationProjection,
    ) -> CapabilityDeclarationResponse:
        return cls(
            capability_name=declaration.capability_name,
            plugin_id=declaration.plugin_id,
            direction=declaration.direction,
            risk_class=declaration.risk_class,
        )


class CapabilityCatalogResponse(BaseModel):
    source_roots: tuple[str, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[CapabilitySourceErrorResponse, ...]
    source_conflicts: tuple[CapabilitySourceConflictResponse, ...]
    declared_count: int
    provided_count: int
    required_count: int
    active_provider_count: int
    declarations: tuple[CapabilityDeclarationResponse, ...]

    @classmethod
    def from_projection(
        cls,
        projection: CapabilityCatalogProjection,
    ) -> CapabilityCatalogResponse:
        return cls(
            source_roots=projection.source_roots,
            source_discovered_count=projection.source_discovered_count,
            source_error_count=projection.source_error_count,
            source_conflict_count=projection.source_conflict_count,
            source_errors=tuple(
                CapabilitySourceErrorResponse.from_projection(error)
                for error in projection.source_errors
            ),
            source_conflicts=tuple(
                CapabilitySourceConflictResponse.from_projection(conflict)
                for conflict in projection.source_conflicts
            ),
            declared_count=projection.declared_count,
            provided_count=projection.provided_count,
            required_count=projection.required_count,
            active_provider_count=projection.active_provider_count,
            declarations=tuple(
                CapabilityDeclarationResponse.from_projection(declaration)
                for declaration in projection.declarations
            ),
        )


class CapabilityInvocationPreflightProviderResponse(BaseModel):
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str
    handler_registered: bool

    @classmethod
    def from_projection(
        cls,
        projection: CapabilityInvocationPreflightProviderProjection,
    ) -> CapabilityInvocationPreflightProviderResponse:
        return cls(
            provider_id=projection.provider_id,
            provider_plugin_id=projection.provider_plugin_id,
            capability_name=projection.capability_name,
            risk_class=projection.risk_class,
            handler_registered=projection.handler_registered,
        )


class CapabilityInvocationPreflightResponse(BaseModel):
    app_home: str | None
    command_name: str
    command_origin: str
    command_allowed: bool
    command_reason: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    preflight_state: str
    preflight_reason: str
    admission_state: str | None
    admission_reason: str | None
    database_error: str | None
    grant_read_error: str | None
    runtime_lifecycle_error: str | None
    runtime_activation_error: str | None
    runtime_failed_import_count: int
    runtime_failed_entrypoint_count: int
    runtime_failed_provider_validation_count: int
    source_error_count: int
    source_conflict_count: int
    route_state: str | None
    route_reason: str | None
    provider_count: int
    provider_omitted_count: int
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_capability_name: str | None
    selected_risk_class: str | None
    permission_allowed: bool | None
    permission_reason: str | None
    caller_active: bool
    caller_declares_capability: bool
    provider_handler_count: int
    selected_provider_handler_registered: bool | None
    handler_ready: bool | None
    providers: tuple[CapabilityInvocationPreflightProviderResponse, ...]

    @classmethod
    def from_projection(
        cls,
        projection: CapabilityInvocationPreflightProjection,
    ) -> CapabilityInvocationPreflightResponse:
        return cls(
            app_home=projection.app_home,
            command_name=projection.command_name,
            command_origin=projection.command_origin,
            command_allowed=projection.command_allowed,
            command_reason=projection.command_reason,
            caller_plugin_id=projection.caller_plugin_id,
            capability_name=projection.capability_name,
            requested_provider_id=projection.requested_provider_id,
            preflight_state=projection.preflight_state,
            preflight_reason=projection.preflight_reason,
            admission_state=projection.admission_state,
            admission_reason=projection.admission_reason,
            database_error=projection.database_error,
            grant_read_error=projection.grant_read_error,
            runtime_lifecycle_error=projection.runtime_lifecycle_error,
            runtime_activation_error=projection.runtime_activation_error,
            runtime_failed_import_count=projection.runtime_failed_import_count,
            runtime_failed_entrypoint_count=projection.runtime_failed_entrypoint_count,
            runtime_failed_provider_validation_count=(
                projection.runtime_failed_provider_validation_count
            ),
            source_error_count=projection.source_error_count,
            source_conflict_count=projection.source_conflict_count,
            route_state=projection.route_state,
            route_reason=projection.route_reason,
            provider_count=projection.provider_count,
            provider_omitted_count=projection.provider_omitted_count,
            selected_provider_id=projection.selected_provider_id,
            selected_provider_plugin_id=projection.selected_provider_plugin_id,
            selected_capability_name=projection.selected_capability_name,
            selected_risk_class=projection.selected_risk_class,
            permission_allowed=projection.permission_allowed,
            permission_reason=projection.permission_reason,
            caller_active=projection.caller_active,
            caller_declares_capability=projection.caller_declares_capability,
            provider_handler_count=projection.provider_handler_count,
            selected_provider_handler_registered=(projection.selected_provider_handler_registered),
            handler_ready=projection.handler_ready,
            providers=tuple(
                CapabilityInvocationPreflightProviderResponse.from_projection(provider)
                for provider in projection.providers
            ),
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


class CapabilityInvocationTraceV3Response(_CapabilityInvocationTraceResponseBase):
    schema_version: Literal[3]
    caller_plugin_id: str
    protected_resource_invocation: dict[str, Any]


CapabilityInvocationTraceResponse = Annotated[
    CapabilityInvocationTraceV1Response
    | CapabilityInvocationTraceV2Response
    | CapabilityInvocationTraceV3Response,
    Field(discriminator="schema_version"),
]


def capability_invocation_trace_response_from_projection(
    projection: CapabilityInvocationTraceProjection,
) -> (
    CapabilityInvocationTraceV1Response
    | CapabilityInvocationTraceV2Response
    | CapabilityInvocationTraceV3Response
):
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
    if projection.schema_version == 3:
        if (
            projection.caller_plugin_id is None
            or projection.initiator is not None
            or projection.protected_resource_invocation is None
        ):
            raise ValueError("trace caller identity does not match schema_version.")
        return CapabilityInvocationTraceV3Response(
            schema_version=3,
            caller_plugin_id=projection.caller_plugin_id,
            protected_resource_invocation=to_json_compatible(
                projection.protected_resource_invocation
            ),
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


class CapabilityInvocationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    caller_plugin_id: str
    capability_name: str
    provider_id: str | None = None
    payload: dict[str, Any]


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
            CapabilityInvocationResponseDataResponse.from_projection(projection.response_envelope)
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
