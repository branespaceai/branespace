from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class CapabilitySourceErrorProjection:
    manifest_path: str
    message: str


@dataclass(frozen=True)
class CapabilitySourceConflictProjection:
    canonical_id: str
    manifest_paths: tuple[str, ...]


@dataclass(frozen=True)
class CapabilityDeclarationProjection:
    capability_name: str
    plugin_id: str
    direction: str
    risk_class: str | None


@dataclass(frozen=True)
class CapabilityCatalogProjection:
    source_roots: tuple[str, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[CapabilitySourceErrorProjection, ...]
    source_conflicts: tuple[CapabilitySourceConflictProjection, ...]
    declared_count: int
    provided_count: int
    required_count: int
    active_provider_count: int
    declarations: tuple[CapabilityDeclarationProjection, ...]


class CapabilityCatalogReader(Protocol):
    def list_capabilities(self) -> CapabilityCatalogProjection: ...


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
    protected_resource_invocation: Mapping[str, Any] | None = None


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
