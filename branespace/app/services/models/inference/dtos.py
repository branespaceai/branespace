from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class BoundModelInferenceInvocationResult:
    invocation_state: str
    invocation_reason: str
    response_envelope: Any | None
    provider_error_type: str | None
    provider_error_reason: str | None
    response_error: str | None
    trace_state: str
    trace_reason: str
    trace_event_id: str | None
    trace_event_sequence: int | None


@dataclass(frozen=True)
class LocalModelInferenceInvocationResult:
    app_home: Path | None
    invocation_state: str
    invocation_reason: str
    command_name: str
    command_origin: str
    caller_plugin_id: str
    requested_provider_id: str | None
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_model_id: str
    provider_error_type: str | None
    provider_error_reason: str | None
    response_error: str | None
    trace_state: str
    trace_reason: str
    trace_event_id: str | None
    trace_event_sequence: int | None
    text_outputs: tuple[str, ...]


@dataclass(frozen=True)
class ModelInferenceAuthorityCommandResult:
    app_home: Path
    operation: str
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    provider_id: str
    provider_plugin_id: str
    provider_class: str
    model_id: str
    data_egress_class: str
    connection_type_id: str | None
    authority_scope_schema_id: str
    authority_scope_digest: str
    status: str
    already_granted: bool = False
    reactivated: bool = False
    grant_found: bool = False
    already_revoked: bool = False


@dataclass(frozen=True)
class TerminalModelInvocationEventInspectResult:
    event_id: str
    found: bool
    event_type: str | None
    sequence: int | None
    created_at: str | None
    terminal_state: str | None
    caller_plugin_id: str | None
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_model_id: str | None
    request_schema_id: str | None
    response_schema_id: str | None
    provider_class: str | None
    data_egress_class: str | None
    connection_type_id: str | None
    authority_scope_schema_id: str | None
    authority_scope_digest: str | None
    terminal_reason: str | None
    event_error: str | None
    invocation_id: str | None = None


@dataclass(frozen=True)
class CapabilityInvocationTraceInspectResult:
    event_id: str
    found: bool
    event_type: str | None
    sequence: int | None
    created_at: str | None
    invocation_id: str | None
    command_name: str | None
    command_origin: str | None
    caller_plugin_id: str | None
    capability_name: str | None
    requested_provider_id: str | None
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_capability_name: str | None
    selected_risk_class: str | None
    invocation_state: str | None
    invocation_reason: str | None
    provider_error_type: str | None
    provider_error_reason: str | None
    response_error: str | None
    payload_persisted: bool | None
    response_data_persisted: bool | None
    event_error: str | None


@dataclass(frozen=True)
class ModelInferenceDelegationIntentInspectResult:
    event_id: str
    found: bool
    event_type: str | None
    sequence: int | None
    created_at: str | None
    actor_id: str | None
    parent_invocation_id: str | None
    original_caller_plugin_id: str | None
    delegator_plugin_id: str | None
    capability_name: str | None
    primary_provider_id: str | None
    primary_provider_plugin_id: str | None
    downstream_provider_id: str | None
    downstream_provider_plugin_id: str | None
    selected_model_id: str | None
    execution_profile: str | None
    binding_digest: str | None
    payload_persisted: bool | None
    response_data_persisted: bool | None
    event_error: str | None


@dataclass(frozen=True)
class DelegatedModelInferenceRelationInspectResult:
    relation_id: str
    relation_type: str
    source_event_id: str
    created_at: str
    parent_model_invocation_event_id: str | None
    child_model_inference_trace_event_id: str | None
    delegation_intent_event_id: str | None
    relation_error: str | None
    parent_model_invocation_event: TerminalModelInvocationEventInspectResult
    child_trace_event: CapabilityInvocationTraceInspectResult
    delegation_intent_event: ModelInferenceDelegationIntentInspectResult


@dataclass(frozen=True)
class ModelInvocationDelegatedModelInferenceLinksInspectResult:
    app_home: Path
    database_error: str | None
    model_invocation_event_id: str
    model_invocation_event: TerminalModelInvocationEventInspectResult
    relation_count: int
    relations: tuple[DelegatedModelInferenceRelationInspectResult, ...]


@dataclass(frozen=True)
class DelegatedModelInferenceTraceParentLinksInspectResult:
    app_home: Path
    database_error: str | None
    trace_event_id: str
    trace_event: CapabilityInvocationTraceInspectResult
    relation_count: int
    relations: tuple[DelegatedModelInferenceRelationInspectResult, ...]
