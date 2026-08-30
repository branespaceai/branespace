from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class AgentRunInvocationResult:
    app_home: Path | None
    command_name: str
    command_origin: str
    command_allowed: bool
    command_reason: str
    initiator_kind: str
    initiator_id: str
    caller_plugin_id: str | None
    requested_agent_provider_id: str
    requested_model_provider_id: str
    selected_model_id: str
    invocation_state: str
    invocation_reason: str
    agent_run_invocation_id: str | None = None
    job_id: str | None = None
    run_id: str | None = None
    move_id: str | None = None
    child_model_invocation_id: str | None = None
    model_invocation_terminal_event_id: str | None = None
    model_input_message_ids: tuple[str, ...] = ()
    response_envelope: Any | None = None
    trace_event_id: str | None = None
    trace_event_sequence: int | None = None


@dataclass(frozen=True, slots=True)
class MemoryAwareAgentRunLaneResult:
    """Content-free exact binding summary for one admitted Memory lane."""

    role: str
    capability_name: str
    provider_id: str
    provider_plugin_id: str
    participant_ordinal: int
    participant_required: bool
    memory_scope_digest: str
    binding_schema_id: str
    binding_digest: str
    authority_scope_schema_id: str
    authority_scope_digest: str


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryAwareAgentRunInvocationResult(AgentRunInvocationResult):
    """Agent result plus the exact content-free Memory-aware profile identity."""

    execution_profile: str
    agent_provider_plugin_id: str
    model_provider_plugin_id: str
    binding_schema_id: str
    binding_digest: str
    authority_scope_schema_id: str
    authority_scope_digest: str
    model_authority_scope_schema_id: str
    model_authority_scope_digest: str
    runtime_requirement_digest: str
    memory_recall_lanes: tuple[MemoryAwareAgentRunLaneResult, ...]
    memory_observe_lanes: tuple[MemoryAwareAgentRunLaneResult, ...]


@dataclass(frozen=True, slots=True)
class AgentRunAuthorityCommandResult:
    app_home: Path
    operation: str
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    selected_model_id: str
    execution_profile: str
    binding_digest: str
    authority_scope_schema_id: str
    authority_scope_digest: str
    model_authority_scope_schema_id: str
    model_authority_scope_digest: str
    status: str
    already_granted: bool = False
    reactivated: bool = False
    grant_found: bool = False
    already_revoked: bool = False


@dataclass(frozen=True, slots=True)
class AgentRunModelAuthorityGrantResult:
    """Content-free state for one exact grant required by an Agent Run profile."""

    kind: str
    state: str
    authority_scope_schema_id: str
    authority_scope_digest: str
    caller_plugin_id: str | None = None
    capability_name: str | None = None
    risk_class: str | None = None
    provider_id: str | None = None
    provider_plugin_id: str | None = None
    model_id: str | None = None
    provider_class: str | None = None
    data_egress_class: str | None = None
    connection_type_id: str | None = None


@dataclass(frozen=True, slots=True)
class AgentRunModelAuthorityResult:
    """Content-free state for the exact model authority used by a direct Agent Run."""

    app_home: Path
    operation: str
    state: str
    reason: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str
    provider_class: str
    data_egress_class: str
    connection_type_id: str | None
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    execution_profile: str
    binding_digest: str
    required_grants: tuple[AgentRunModelAuthorityGrantResult, ...]
    conjunction_active: bool
    already_granted: bool = False
    reactivated: bool = False
    grant_found: bool = False
    already_revoked: bool = False


@dataclass(frozen=True, slots=True)
class AgentRunInspectionResult:
    app_home: Path
    job_id: str
    inspection_state: str
    inspection_reason: str
    agent_run_invocation_id: str | None
    run_id: str | None
    move_id: str | None
    child_model_invocation_id: str | None
    job_state: str | None
    run_state: str | None
    move_state: str | None
    relation_id: str | None
    outer_trace_event_id: str | None
    failure_closure_event_id: str | None
    errors: tuple[str, ...] = ()
