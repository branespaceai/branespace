from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class LocalHttpMemoryAwareAgentRunLaneResult:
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
class LocalHttpMemoryAwareAgentRunResult:
    """Content-bounded result for the dedicated local HTTP profile."""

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
    memory_recall_lanes: tuple[LocalHttpMemoryAwareAgentRunLaneResult, ...] | None
    memory_observe_lanes: tuple[LocalHttpMemoryAwareAgentRunLaneResult, ...] | None
