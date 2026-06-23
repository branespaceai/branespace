from __future__ import annotations

from pydantic import BaseModel

from branespace.surfaces.http.contracts.capability_invocation_preflights import (
    CapabilityInvocationPreflightProjection,
    CapabilityInvocationPreflightProviderProjection,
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
