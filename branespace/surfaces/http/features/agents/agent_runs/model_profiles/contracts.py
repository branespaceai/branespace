from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from branespace.kernel.domain.agents.runs.agent_run_primitives import AGENT_RUN_EXECUTION_PROFILE


class AgentRunCommandAdmissionPaused(RuntimeError):
    """This command was not admitted while an application update hold was active."""


@dataclass(frozen=True, slots=True)
class AgentRunCommandProjection:
    command_name: str
    command_origin: str
    initiator_kind: str
    initiator_id: str
    capability_name: str
    requested_agent_provider_id: str
    requested_model_provider_id: str
    selected_model_id: str
    result_state: str
    result_reason: str
    idempotency_state: str | None
    idempotency_reason: str | None
    idempotency_record_state: str | None
    idempotency_failure_category: str | None
    idempotency_failure_reason: str | None
    invocation_state: str | None
    invocation_reason: str | None
    agent_run_invocation_id: str | None
    job_id: str | None
    run_id: str | None
    move_id: str | None
    child_model_invocation_id: str | None
    response_payload: Mapping[str, Any] | None
    trace_event_id: str | None
    trace_event_sequence: int | None
    model_invocation_terminal_event_id: str | None = None
    model_input_message_ids: tuple[str, ...] = ()


class AgentRunCommand(Protocol):
    def invoke(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        agent_provider_id: str,
        model_provider_id: str,
        model_id: str,
        request_payload: Mapping[str, Any],
        activity_sink: Callable[[str, Mapping[str, Any]], None] | None = None,
        execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
        conversation_history_source: Callable[[Callable[[Any], None]], Any] | None = None,
    ) -> AgentRunCommandProjection:
        raise NotImplementedError


class AgentRunModelAuthorityEndpointError(RuntimeError):
    pass


class AgentRunModelAuthorityEndpointRejected(AgentRunModelAuthorityEndpointError):
    pass


class AgentRunModelAuthorityEndpointUnavailable(AgentRunModelAuthorityEndpointError):
    pass


class AgentRunModelAuthorityEndpointOutcomeUnknown(AgentRunModelAuthorityEndpointUnavailable):
    pass


@dataclass(frozen=True, slots=True)
class AgentRunModelAuthorityGrantProjection:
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
class AgentRunModelAuthorityProjection:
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
    required_grants: tuple[AgentRunModelAuthorityGrantProjection, ...]
    conjunction_active: bool
    already_granted: bool
    reactivated: bool
    grant_found: bool
    already_revoked: bool


class AgentRunModelAuthorityEndpoint(Protocol):
    def inspect(
        self,
        *,
        agent_provider_id: str,
        expected_agent_provider_plugin_id: str,
        model_provider_id: str,
        expected_model_provider_plugin_id: str,
        model_id: str,
        execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
        conversation_authority_agent_provider_id: str | None = None,
        expected_conversation_authority_agent_provider_plugin_id: str | None = None,
        memory_mode: str = "disabled",
        memory_plugin_id: str | None = None,
        memory_recall_provider_id: str | None = None,
        memory_observe_provider_id: str | None = None,
        memory_scope_id: str | None = None,
        image_generation_provider_id: str | None = None,
        image_generation_provider_plugin_id: str | None = None,
        image_generation_model_id: str | None = None,
        web_search_provider_id: str | None = None,
        web_search_provider_plugin_id: str | None = None,
        web_search_model_id: str | None = None,
        preset_id: str | None = None,
        expected_preset_revision: str | None = None,
        expected_compaction_scope_digest: str | None = None,
        grant_kind: str | None = None,
    ) -> AgentRunModelAuthorityProjection: ...

    def grant(
        self,
        *,
        agent_provider_id: str,
        expected_agent_provider_plugin_id: str,
        model_provider_id: str,
        expected_model_provider_plugin_id: str,
        model_id: str,
        execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
        conversation_authority_agent_provider_id: str | None = None,
        expected_conversation_authority_agent_provider_plugin_id: str | None = None,
        memory_mode: str = "disabled",
        memory_plugin_id: str | None = None,
        memory_recall_provider_id: str | None = None,
        memory_observe_provider_id: str | None = None,
        memory_scope_id: str | None = None,
        image_generation_provider_id: str | None = None,
        image_generation_provider_plugin_id: str | None = None,
        image_generation_model_id: str | None = None,
        web_search_provider_id: str | None = None,
        web_search_provider_plugin_id: str | None = None,
        web_search_model_id: str | None = None,
        preset_id: str | None = None,
        expected_preset_revision: str | None = None,
        expected_compaction_scope_digest: str | None = None,
        grant_kind: str | None = None,
    ) -> AgentRunModelAuthorityProjection: ...

    def revoke(
        self,
        *,
        agent_provider_id: str,
        expected_agent_provider_plugin_id: str,
        model_provider_id: str,
        expected_model_provider_plugin_id: str,
        model_id: str,
        execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
        conversation_authority_agent_provider_id: str | None = None,
        expected_conversation_authority_agent_provider_plugin_id: str | None = None,
        memory_mode: str = "disabled",
        memory_plugin_id: str | None = None,
        memory_recall_provider_id: str | None = None,
        memory_observe_provider_id: str | None = None,
        memory_scope_id: str | None = None,
        image_generation_provider_id: str | None = None,
        image_generation_provider_plugin_id: str | None = None,
        image_generation_model_id: str | None = None,
        web_search_provider_id: str | None = None,
        web_search_provider_plugin_id: str | None = None,
        web_search_model_id: str | None = None,
        preset_id: str | None = None,
        expected_preset_revision: str | None = None,
        expected_compaction_scope_digest: str | None = None,
        grant_kind: str | None = None,
    ) -> AgentRunModelAuthorityProjection: ...


@dataclass(frozen=True, slots=True)
class MemoryAwareAgentRunSelection:
    provider_id: str
    memory_scope_id: str
    required: bool


@dataclass(frozen=True, slots=True)
class MemoryAwareAgentRunLaneProjection:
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


@dataclass(frozen=True, slots=True)
class MemoryAwareAgentRunCommandProjection:
    command_name: str
    command_origin: str
    initiator_kind: str
    initiator_id: str
    capability_name: str
    requested_agent_provider_id: str
    requested_model_provider_id: str
    selected_model_id: str
    result_state: str
    result_reason: str
    idempotency_state: str | None
    idempotency_reason: str | None
    idempotency_record_state: str | None
    idempotency_failure_category: str | None
    idempotency_failure_reason: str | None
    invocation_state: str | None
    invocation_reason: str | None
    agent_run_invocation_id: str | None
    job_id: str | None
    run_id: str | None
    move_id: str | None
    child_model_invocation_id: str | None
    response_payload: Mapping[str, Any] | None
    trace_event_id: str | None
    trace_event_sequence: int | None
    execution_profile: str | None
    agent_provider_plugin_id: str | None
    model_provider_plugin_id: str | None
    binding_schema_id: str | None
    binding_digest: str | None
    authority_scope_schema_id: str | None
    authority_scope_digest: str | None
    model_authority_scope_schema_id: str | None
    model_authority_scope_digest: str | None
    runtime_requirement_digest: str | None
    memory_recall_lanes: tuple[MemoryAwareAgentRunLaneProjection, ...] | None
    memory_observe_lanes: tuple[MemoryAwareAgentRunLaneProjection, ...] | None


class MemoryAwareAgentRunCommand(Protocol):
    def invoke(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        agent_provider_id: str,
        model_provider_id: str,
        model_id: str,
        memory_recall: tuple[MemoryAwareAgentRunSelection, ...],
        memory_observe: tuple[MemoryAwareAgentRunSelection, ...],
        request_payload: Mapping[str, Any],
    ) -> MemoryAwareAgentRunCommandProjection:
        raise NotImplementedError
