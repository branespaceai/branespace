from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from branespace.surfaces.http.contracts.agent_runs import AgentRunCommandProjection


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
