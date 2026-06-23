from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class CapabilityInvocationPreflightProviderProjection:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str
    handler_registered: bool


@dataclass(frozen=True)
class CapabilityInvocationPreflightProjection:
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
    providers: tuple[CapabilityInvocationPreflightProviderProjection, ...]


class CapabilityInvocationPreflightReader(Protocol):
    def inspect_preflight(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        provider_id: str | None = None,
    ) -> CapabilityInvocationPreflightProjection: ...
