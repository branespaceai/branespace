"""Strict selected-v2 sequential Run schemas for the local HTTP surface."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field, model_validator

from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AgentRunSequentialResponseConstructionSelection,
    parse_agent_run_sequential_response_construction_display,
    parse_agent_run_sequential_response_construction_selection,
    parse_agent_run_sequential_response_construction_stage_display,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionChallengePacket,
    SequentialRunResponseConstructionDisplayedPlan,
    SequentialRunResponseConstructionPrepareRequest,
    SequentialRunResponseConstructionPrepareResult,
    parse_sequential_run_response_construction_challenge_packet,
    parse_sequential_run_response_construction_prepare_request,
    parse_sequential_run_response_construction_prepare_result,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.surfaces.http.features.agents.agent_runs.sequential.schema_primitives import (
    MAX_CHALLENGE_PACKET_BYTES,
    MAX_INITIAL_DECISION_BYTES,
    MAX_PREPARE_REQUEST_BYTES,
    MAX_PREPARE_RESULT_BYTES,
    AgentRunRequestSchema,
    AuthorityScope,
    CanonicalBase64url32,
    CanonicalFingerprint,
    CanonicalHmac,
    CanonicalSha256,
    CanonicalTimestamp,
    CanonicalUuid,
    ComputerPredicateSchema,
    ExactOne,
    Identifier,
    StrictSchema,
    WebShellPresenterProofSchema,
    bounded,
    plain_object,
)

type ExactTwo = Annotated[int, Field(strict=True, ge=2, le=2)]


class SequentialRunResponseConstructionSelectionSchema(StrictSchema):
    schema_id: Literal["agent.run.sequential.response_construction_selection.v1"]
    schema_version: ExactOne
    operator_provider_ids: list[Identifier] = Field(max_length=32)

    @model_validator(mode="after")
    def validate_exact_contract(self) -> SequentialRunResponseConstructionSelectionSchema:
        parse_agent_run_sequential_response_construction_selection(self.to_payload())
        return self

    def to_domain(self) -> AgentRunSequentialResponseConstructionSelection:
        return parse_agent_run_sequential_response_construction_selection(self.to_payload())

    def to_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_unset=True)


class SequentialRunResponseConstructionStageDisplaySchema(StrictSchema):
    ordinal: Annotated[int, Field(strict=True, ge=1, le=32)]
    provider_id: Identifier
    provider_plugin_id: Identifier
    capability_name: Literal["agent.run.sequential.response.transform"]
    risk_class: Literal[
        "low",
        "medium",
        "high",
        "critical",
        "physical.observe",
        "physical.simulate",
        "physical.actuate",
        "physical.emergency_stop",
    ]
    activated_manifest_digest: CanonicalSha256
    runtime_artifact_revision: CanonicalSha256
    steward_plugin_id: Literal["ai.branespace.core.agent_runtime"]
    contract_id: Literal["agent.run.sequential.response.transform.public_text.v1"]
    contract_digest: Literal[
        "sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b"
    ]
    handler_shape: Literal["immutable_subject_transform.v1"]
    configuration_digest: Literal[
        "sha256:74535188a345f2109e368d691b2507e0aceb6fbac9211f4b2dd3285e1a1044a7"
    ]

    @model_validator(mode="after")
    def validate_exact_contract(self) -> SequentialRunResponseConstructionStageDisplaySchema:
        parse_agent_run_sequential_response_construction_stage_display(
            self.model_dump(mode="json", exclude_unset=True)
        )
        return self


class SequentialRunResponseConstructionDisplaySchema(StrictSchema):
    schema_id: Literal["agent.run.sequential.response_construction_display.v1"]
    schema_version: ExactOne
    profile_id: Literal["agent.run.sequential.response_construction.explicit.v1"]
    profile_revision: Literal[
        "sha256:794fa721ff2d1c64b192363c414a4b94b81be43c606edc39114f560f55d59596"
    ]
    selection: SequentialRunResponseConstructionSelectionSchema
    selection_digest: CanonicalSha256
    source_adapter_id: Literal["agent.run.sequential.response_source.v1"]
    source_response_schema_id: Literal["agent.run.sequential.response.v1"]
    construction_port_id: Literal["agent.run.sequential.response.before_disclosure.v1"]
    subject_id: Literal["agent.run.sequential.public_text_subject.v1"]
    operator_capability_name: Literal["agent.run.sequential.response.transform"]
    operator_contract_id: Literal["agent.run.sequential.response.transform.public_text.v1"]
    operator_contract_digest: Literal[
        "sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b"
    ]
    operator_request_schema_id: Literal[
        "agent.run.sequential.response.transform.request.public_text.v1"
    ]
    operator_response_schema_id: Literal[
        "agent.run.sequential.response.transform.response.public_text.v1"
    ]
    stages: list[SequentialRunResponseConstructionStageDisplaySchema] = Field(max_length=32)
    execution_location: Literal["local_same_process"]
    mediated_nested_effects: Literal["none"]
    containment: Literal["none"]
    purpose: Literal[
        "Transform the current public response candidate before mandatory host disclosure gating."
    ]
    gate_id: Literal["agent.run.sequential.public_response_gate.v1"]
    sink_contract_id: Literal["agent.run.sequential.public_response_disclosure.v1"]
    sink_adapter_id: Literal["agent.run.sequential.public_response_sink.local_http.v1"]
    command_result_schema_id: Literal["agent.run.sequential.command_result.v2"]
    failure_policy: Literal["withhold"]
    fallback_policy: Literal["none"]
    retry_policy: Literal["none"]

    @model_validator(mode="after")
    def validate_exact_contract(self) -> SequentialRunResponseConstructionDisplaySchema:
        parse_agent_run_sequential_response_construction_display(
            self.model_dump(mode="json", exclude_unset=True)
        )
        return self


class SequentialRunResponseConstructionPrepareRequestSchema(StrictSchema):
    schema_id: Literal["agent.run.prepare_request.sequential_trusted_host.v2"]
    schema_version: ExactTwo
    agent_provider_id: Identifier
    model_provider_id: Identifier
    model_id: Identifier
    presenter_session_id: CanonicalUuid | None
    memory_mode: Literal["disabled", "bound"]
    memory_recall_provider_id: Identifier | None
    memory_observe_provider_id: Identifier | None
    memory_scope_id: Identifier | None
    resource_reference: CanonicalUuid
    computer_cwd: str = Field(min_length=1)
    computer_predicates: list[ComputerPredicateSchema] = Field(min_length=1, max_length=16)
    computer_allowance: Annotated[int, Field(strict=True, ge=1, le=MAX_EXACT_INTEGER)]
    delegation_lifetime_seconds: Annotated[int, Field(strict=True, ge=1, le=MAX_EXACT_INTEGER)]
    request: AgentRunRequestSchema
    response_construction_selection: SequentialRunResponseConstructionSelectionSchema

    @model_validator(mode="after")
    def validate_exact_contract(
        self,
    ) -> SequentialRunResponseConstructionPrepareRequestSchema:
        parse_sequential_run_response_construction_prepare_request(self.to_payload())
        bounded(
            self.to_payload(),
            maximum=MAX_PREPARE_REQUEST_BYTES,
            label="response-construction prepare request",
        )
        return self

    def to_domain(self) -> SequentialRunResponseConstructionPrepareRequest:
        return parse_sequential_run_response_construction_prepare_request(self.to_payload())

    def to_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_unset=True)


class SequentialRunResponseConstructionChallengePacketSchema(StrictSchema):
    schema_id: Literal["agent.run.challenge_packet.sequential_trusted_host.v2"]
    schema_version: ExactTwo
    challenge_id: CanonicalUuid
    challenge_token: CanonicalBase64url32
    safe_computer_resource_descriptor: dict[str, Any]
    prepare_request: SequentialRunResponseConstructionPrepareRequestSchema

    @model_validator(mode="after")
    def validate_exact_contract(
        self,
    ) -> SequentialRunResponseConstructionChallengePacketSchema:
        payload = self.to_payload()
        parse_sequential_run_response_construction_challenge_packet(payload)
        bounded(
            payload,
            maximum=MAX_CHALLENGE_PACKET_BYTES,
            label="response-construction challenge packet",
        )
        return self

    def to_domain(self) -> SequentialRunResponseConstructionChallengePacket:
        return parse_sequential_run_response_construction_challenge_packet(self.to_payload())

    def to_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_unset=True)


class SequentialRunResponseConstructionDisplayedPlanSchema(StrictSchema):
    schema_id: Literal["agent.run.plan.sequential_trusted_host.v2"]
    schema_version: ExactTwo
    execution_profile: Literal["agent.run.sequential.trusted_host.v1"]
    challenge_id: CanonicalUuid
    invocation_id: CanonicalUuid
    host_generation_id: CanonicalUuid
    command_name: Literal["kernel.agent_runs.invoke"]
    command_origin: Literal["local.http"]
    actor_id: Literal["local.node.operator"]
    authority_scope: AuthorityScope
    presenter_id: Identifier
    approval_method: Identifier
    warning_id: Literal["agent.run.warning.trusted_host_delegation.v2"]
    presenter_nonce: CanonicalBase64url32
    presenter_session_id: CanonicalUuid | None
    agent_worker_trust_class: Literal["trusted_local_plugin"]
    agent_worker_containment: Literal["none"]
    agent_provider_id: Identifier
    agent_provider_plugin_id: Identifier
    agent_runtime_artifact_revision: CanonicalSha256
    model_provider_id: Identifier
    model_provider_plugin_id: Identifier
    model_id: Identifier
    model_provider_class: Identifier
    model_data_egress_class: Identifier
    memory_mode: Literal["disabled", "bound"]
    memory_plugin_id: Identifier | None
    memory_recall_provider_id: Identifier | None
    memory_observe_provider_id: Identifier | None
    memory_scope_id: Identifier | None
    resource_reference: CanonicalUuid
    resource_descriptor_digest: CanonicalSha256
    principal_class: Literal["current_user"]
    computer_cwd: str = Field(min_length=1)
    computer_predicates: list[ComputerPredicateSchema] = Field(min_length=1, max_length=16)
    computer_allowance: Annotated[int, Field(strict=True, ge=1, le=MAX_EXACT_INTEGER)]
    delegation_lifetime_seconds: Annotated[int, Field(strict=True, ge=1, le=MAX_EXACT_INTEGER)]
    concurrency: ExactOne
    agent_binding_digest: CanonicalSha256
    computer_binding_digest: CanonicalSha256
    policy_digest: CanonicalSha256
    limits_digest: CanonicalSha256
    computer_output_flow_id: Literal["computer.output_to_agent_bound_model_and_local_operator.v1"]
    issued_at: CanonicalTimestamp
    challenge_expires_at: CanonicalTimestamp
    request_schema_id: Literal["agent.run.request.v1"]
    request: AgentRunRequestSchema
    response_construction: SequentialRunResponseConstructionDisplaySchema
    response_construction_display_digest: CanonicalSha256

    @model_validator(mode="after")
    def validate_exact_contract(
        self,
    ) -> SequentialRunResponseConstructionDisplayedPlanSchema:
        SequentialRunResponseConstructionDisplayedPlan(
            self.model_dump(mode="json", exclude_unset=True)
        )
        return self


class SequentialRunResponseConstructionPrepareResultResponse(StrictSchema):
    schema_id: Literal["agent.run.prepare_result.sequential_trusted_host.v2"]
    schema_version: ExactTwo
    challenge_packet: SequentialRunResponseConstructionChallengePacketSchema
    plan: SequentialRunResponseConstructionDisplayedPlanSchema
    plan_commitment: CanonicalHmac
    fingerprint: CanonicalFingerprint

    @model_validator(mode="after")
    def validate_exact_contract(
        self,
    ) -> SequentialRunResponseConstructionPrepareResultResponse:
        payload = self.model_dump(mode="json", exclude_unset=True)
        parse_sequential_run_response_construction_prepare_result(payload)
        bounded(
            payload,
            maximum=MAX_PREPARE_RESULT_BYTES,
            label="response-construction prepare result",
        )
        return self

    @classmethod
    def from_domain(
        cls,
        result: SequentialRunResponseConstructionPrepareResult,
    ) -> SequentialRunResponseConstructionPrepareResultResponse:
        if type(result) is not SequentialRunResponseConstructionPrepareResult:
            raise TypeError("response-construction prepare result is unavailable.")
        exact = parse_sequential_run_response_construction_prepare_result(
            result.to_transport_payload()
        )
        if exact != result:
            raise ValueError("response-construction prepare result failed revalidation.")
        response = cls.model_validate(
            plain_object(exact.to_transport_payload(), label="response-construction result")
        )
        return cls.model_validate(response.model_dump(mode="json", exclude_unset=True))


class SequentialRunResponseConstructionInitialApprovalHttpRequestSchema(StrictSchema):
    schema_id: Literal["agent.run.approval_decision.sequential_trusted_host.v2"]
    schema_version: ExactTwo
    challenge_packet: SequentialRunResponseConstructionChallengePacketSchema
    decision: Literal["approve", "deny"]
    presenter_proof: WebShellPresenterProofSchema

    @model_validator(mode="after")
    def validate_exact_contract(
        self,
    ) -> SequentialRunResponseConstructionInitialApprovalHttpRequestSchema:
        packet = self.challenge_packet.to_domain()
        proof = self.presenter_proof
        if (
            packet.prepare_request.payload["presenter_session_id"] is None
            or proof.presenter_session_id != packet.prepare_request.payload["presenter_session_id"]
            or proof.target_kind != "run_plan"
            or proof.target_id != packet.challenge_id
            or proof.decision != self.decision
        ):
            raise ValueError("presenter proof does not match the selected-v2 decision.")
        bounded(
            self.to_payload(),
            maximum=MAX_INITIAL_DECISION_BYTES,
            label="response-construction approval decision",
        )
        return self

    def to_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_unset=True)


SequentialRunResponseConstructionStartRequestSchema = (
    SequentialRunResponseConstructionChallengePacketSchema
)


__all__ = (
    "SequentialRunResponseConstructionChallengePacketSchema",
    "SequentialRunResponseConstructionDisplayedPlanSchema",
    "SequentialRunResponseConstructionInitialApprovalHttpRequestSchema",
    "SequentialRunResponseConstructionPrepareRequestSchema",
    "SequentialRunResponseConstructionPrepareResultResponse",
    "SequentialRunResponseConstructionSelectionSchema",
    "SequentialRunResponseConstructionStartRequestSchema",
)
