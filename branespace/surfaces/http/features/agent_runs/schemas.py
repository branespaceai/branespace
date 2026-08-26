from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from branespace.kernel.domain.agents.agent_run_primitives import AGENT_RUN_EXECUTION_PROFILE
from branespace.kernel.domain.agents.memory_aware_primitives import (
    AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS,
)
from branespace.surfaces.http.features.agent_runs.contracts import (
    AgentRunCommandProjection,
    AgentRunModelAuthorityProjection,
    MemoryAwareAgentRunCommandProjection,
    MemoryAwareAgentRunLaneProjection,
)


class AgentRunTextBlockRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    type: Literal["text"]
    text: str = Field(min_length=1)


class AgentRunPayloadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal[1]
    goal: list[AgentRunTextBlockRequest] = Field(min_length=1)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("schema_version", mode="before")
    @classmethod
    def require_integer_schema_version(cls, value: Any) -> Any:
        if type(value) is not int or value != 1:
            raise ValueError("schema_version must be integer 1.")
        return value

    @field_validator("metadata")
    @classmethod
    def require_empty_metadata(cls, value: dict[str, Any]) -> dict[str, Any]:
        if value:
            raise ValueError("metadata must be an empty object.")
        return value


class AgentRunCommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    agent_provider_id: str
    model_provider_id: str
    model_id: str
    request: AgentRunPayloadRequest


class AgentRunModelAuthorityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    agent_provider_id: str = Field(min_length=1, max_length=255)
    expected_agent_provider_plugin_id: str = Field(min_length=1, max_length=255)
    model_provider_id: str = Field(min_length=1, max_length=255)
    expected_model_provider_plugin_id: str = Field(min_length=1, max_length=255)
    model_id: str = Field(min_length=1, max_length=255)
    execution_profile: str = Field(
        default=AGENT_RUN_EXECUTION_PROFILE,
        min_length=1,
        max_length=255,
    )


class AgentRunModelAuthorityGrantResponse(BaseModel):
    kind: str
    state: Literal["active", "missing", "revoked"]
    authority_scope_schema_id: str
    authority_scope_digest: str


class AgentRunModelAuthorityResponse(BaseModel):
    operation: Literal["inspect", "grant", "revoke"]
    state: Literal["active", "missing", "revoked"]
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
    capability_name: Literal["model.infer"]
    risk_class: Literal["high"]
    execution_profile: str
    binding_digest: str
    required_grants: list[AgentRunModelAuthorityGrantResponse]
    conjunction_active: bool
    already_granted: bool
    reactivated: bool
    grant_found: bool
    already_revoked: bool

    @classmethod
    def from_projection(
        cls,
        projection: AgentRunModelAuthorityProjection,
    ) -> AgentRunModelAuthorityResponse:
        return cls(
            operation=projection.operation,
            state=projection.state,
            reason=projection.reason,
            agent_provider_id=projection.agent_provider_id,
            agent_provider_plugin_id=projection.agent_provider_plugin_id,
            model_provider_id=projection.model_provider_id,
            model_provider_plugin_id=projection.model_provider_plugin_id,
            model_id=projection.model_id,
            provider_class=projection.provider_class,
            data_egress_class=projection.data_egress_class,
            connection_type_id=projection.connection_type_id,
            caller_plugin_id=projection.caller_plugin_id,
            capability_name=projection.capability_name,
            risk_class=projection.risk_class,
            execution_profile=projection.execution_profile,
            binding_digest=projection.binding_digest,
            required_grants=[
                AgentRunModelAuthorityGrantResponse(
                    kind=grant.kind,
                    state=grant.state,
                    authority_scope_schema_id=grant.authority_scope_schema_id,
                    authority_scope_digest=grant.authority_scope_digest,
                )
                for grant in projection.required_grants
            ],
            conjunction_active=projection.conjunction_active,
            already_granted=projection.already_granted,
            reactivated=projection.reactivated,
            grant_found=projection.grant_found,
            already_revoked=projection.already_revoked,
        )


class AgentRunTextBlockResponse(BaseModel):
    type: Literal["text"]
    text: str


class AgentRunPayloadResponse(BaseModel):
    schema_version: Literal[1]
    job_id: str
    run_id: str
    move_id: str
    output: list[AgentRunTextBlockResponse]


class AgentRunCommandResponse(BaseModel):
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
    response: AgentRunPayloadResponse | None
    trace_event_id: str | None
    trace_event_sequence: int | None

    @classmethod
    def from_projection(cls, projection: AgentRunCommandProjection) -> AgentRunCommandResponse:
        response = (
            AgentRunPayloadResponse.model_validate(projection.response_payload)
            if projection.response_payload is not None
            else None
        )
        return cls(
            command_name=projection.command_name,
            command_origin=projection.command_origin,
            initiator_kind=projection.initiator_kind,
            initiator_id=projection.initiator_id,
            capability_name=projection.capability_name,
            requested_agent_provider_id=projection.requested_agent_provider_id,
            requested_model_provider_id=projection.requested_model_provider_id,
            selected_model_id=projection.selected_model_id,
            result_state=projection.result_state,
            result_reason=projection.result_reason,
            idempotency_state=projection.idempotency_state,
            idempotency_reason=projection.idempotency_reason,
            idempotency_record_state=projection.idempotency_record_state,
            idempotency_failure_category=projection.idempotency_failure_category,
            idempotency_failure_reason=projection.idempotency_failure_reason,
            invocation_state=projection.invocation_state,
            invocation_reason=projection.invocation_reason,
            agent_run_invocation_id=projection.agent_run_invocation_id,
            job_id=projection.job_id,
            run_id=projection.run_id,
            move_id=projection.move_id,
            child_model_invocation_id=projection.child_model_invocation_id,
            response=response,
            trace_event_id=projection.trace_event_id,
            trace_event_sequence=projection.trace_event_sequence,
        )


_PROFILE_ID_PATTERN = r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$"


class MemoryAwareAgentRunSelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    provider_id: str = Field(min_length=1, max_length=255, pattern=_PROFILE_ID_PATTERN)
    memory_scope_id: str = Field(min_length=1, max_length=255, pattern=_PROFILE_ID_PATTERN)
    required: bool


class MemoryAwareAgentRunCommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    agent_provider_id: str = Field(min_length=1, max_length=255)
    model_provider_id: str = Field(min_length=1, max_length=255)
    model_id: str = Field(min_length=1, max_length=255)
    memory_recall: list[MemoryAwareAgentRunSelectionRequest] = Field(
        max_length=AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS
    )
    memory_observe: list[MemoryAwareAgentRunSelectionRequest] = Field(
        max_length=AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS
    )
    request: AgentRunPayloadRequest

    @model_validator(mode="after")
    def require_role_distinct_provider_ids(self) -> MemoryAwareAgentRunCommandRequest:
        for selections in (self.memory_recall, self.memory_observe):
            provider_ids = tuple(selection.provider_id for selection in selections)
            if len(provider_ids) != len(set(provider_ids)):
                raise ValueError("Memory provider ids must be unique within each role.")
        return self


class MemoryAwareAgentRunLaneResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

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

    @classmethod
    def from_projection(
        cls,
        projection: MemoryAwareAgentRunLaneProjection,
    ) -> MemoryAwareAgentRunLaneResponse:
        return cls(
            role=projection.role,
            capability_name=projection.capability_name,
            provider_id=projection.provider_id,
            provider_plugin_id=projection.provider_plugin_id,
            participant_ordinal=projection.participant_ordinal,
            participant_required=projection.participant_required,
            memory_scope_digest=projection.memory_scope_digest,
            binding_schema_id=projection.binding_schema_id,
            binding_digest=projection.binding_digest,
            authority_scope_schema_id=projection.authority_scope_schema_id,
            authority_scope_digest=projection.authority_scope_digest,
        )


class MemoryAwareAgentRunCommandResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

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
    response: AgentRunPayloadResponse | None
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
    memory_recall_lanes: list[MemoryAwareAgentRunLaneResponse] | None
    memory_observe_lanes: list[MemoryAwareAgentRunLaneResponse] | None

    @classmethod
    def from_projection(
        cls,
        projection: MemoryAwareAgentRunCommandProjection,
        *,
        result_reason: str,
        invocation_reason: str | None,
    ) -> MemoryAwareAgentRunCommandResponse:
        response = (
            AgentRunPayloadResponse.model_validate(projection.response_payload)
            if projection.response_payload is not None
            else None
        )
        return cls(
            command_name=projection.command_name,
            command_origin=projection.command_origin,
            initiator_kind=projection.initiator_kind,
            initiator_id=projection.initiator_id,
            capability_name=projection.capability_name,
            requested_agent_provider_id=projection.requested_agent_provider_id,
            requested_model_provider_id=projection.requested_model_provider_id,
            selected_model_id=projection.selected_model_id,
            result_state=projection.result_state,
            result_reason=result_reason,
            idempotency_state=projection.idempotency_state,
            idempotency_reason=projection.idempotency_reason,
            idempotency_record_state=projection.idempotency_record_state,
            idempotency_failure_category=projection.idempotency_failure_category,
            idempotency_failure_reason=projection.idempotency_failure_reason,
            invocation_state=projection.invocation_state,
            invocation_reason=invocation_reason,
            agent_run_invocation_id=projection.agent_run_invocation_id,
            job_id=projection.job_id,
            run_id=projection.run_id,
            move_id=projection.move_id,
            child_model_invocation_id=projection.child_model_invocation_id,
            response=response,
            trace_event_id=projection.trace_event_id,
            trace_event_sequence=projection.trace_event_sequence,
            execution_profile=projection.execution_profile,
            agent_provider_plugin_id=projection.agent_provider_plugin_id,
            model_provider_plugin_id=projection.model_provider_plugin_id,
            binding_schema_id=projection.binding_schema_id,
            binding_digest=projection.binding_digest,
            authority_scope_schema_id=projection.authority_scope_schema_id,
            authority_scope_digest=projection.authority_scope_digest,
            model_authority_scope_schema_id=(projection.model_authority_scope_schema_id),
            model_authority_scope_digest=projection.model_authority_scope_digest,
            runtime_requirement_digest=projection.runtime_requirement_digest,
            memory_recall_lanes=lane_responses(projection.memory_recall_lanes),
            memory_observe_lanes=lane_responses(projection.memory_observe_lanes),
        )


def lane_responses(
    projections: tuple[MemoryAwareAgentRunLaneProjection, ...] | None,
) -> list[MemoryAwareAgentRunLaneResponse] | None:
    if projections is None:
        return None
    return [MemoryAwareAgentRunLaneResponse.from_projection(item) for item in projections]
