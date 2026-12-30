"""Strict ADR-123 preparation schemas for the local HTTP surface."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field, model_validator

from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_states import (
    SequentialRunApprovalDecisionResult,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunChallengePacket as DomainSequentialRunChallengePacket,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunDisplayedPlan as DomainSequentialRunDisplayedPlan,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunPrepareRequest as DomainSequentialRunPrepareRequest,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunPrepareResult as DomainSequentialRunPrepareResult,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    parse_sequential_run_approval_decision,
    parse_sequential_run_challenge_packet,
    parse_sequential_run_prepare_request,
    parse_sequential_run_prepare_result,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    parse_computer_resource_descriptor,
    revalidate_computer_resource_descriptor,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.surfaces.http.features.agents.agent_runs.sequential.contracts import (
    SequentialRunCompositionOptionsProjection,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.execution_schemas import (
    ComputerExecutionRequestSchema,
    LegacyAgentRunInspectionResponse,
    ProfileAwareAgentRunInspectionResponse,
    SequentialComputerOperationApprovalDecisionResultResponse,
    SequentialComputerOperationApprovalDecisionSchema,
    SequentialComputerOperationApprovalHttpRequestSchema,
    SequentialComputerOperationApprovalPacketResponse,
    SequentialComputerOperationApprovalPlanResponse,
    SequentialComputerOperationApprovalQueryResponse,
    SequentialRunCancellationRequestSchema,
    SequentialRunCancellationResultResponse,
    SequentialRunInspectionQuerySchema,
    SequentialRunInspectionResponse,
    SequentialRunPublicResponseDisclosureResponse,
    SequentialRunResponseConstructionStartResultHttpMapping,
    SequentialRunResponseConstructionStartResultResponse,
    SequentialRunStartResultResponse,
    profile_aware_agent_run_inspection_response,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.schema_primitives import (
    MAX_CHALLENGE_PACKET_BYTES,
    MAX_HTTP_RESPONSE_BYTES,
    MAX_INITIAL_DECISION_BYTES,
    MAX_PREPARE_REQUEST_BYTES,
    MAX_PREPARE_RESULT_BYTES,
    AdvertisedShellPredicateSchema,
    AgentRunRequestSchema,
    AgentRunTextBlockSchema,
    AuthorityScope,
    CanonicalBase64url32,
    CanonicalFingerprint,
    CanonicalHmac,
    CanonicalSha256,
    CanonicalTimestamp,
    CanonicalUuid,
    ComputerPredicateSchema,
    ExactExecutablePredicateSchema,
    ExactOne,
    ExactTrue,
    Identifier,
    MemoryScopeId,
    StrictSchema,
    WebShellPresenterProofSchema,
    bounded,
    plain_object,
)
from branespace.surfaces.http.features.models.schemas import ModelAdviceResponse

_COMPOSITION_OPTIONS_SCHEMA_ID = "agent.run.sequential.composition_options.v2"
type ExactTwo = Annotated[int, Field(strict=True, ge=2, le=2)]


class SequentialRunPrepareRequestSchema(StrictSchema):
    schema_id: Literal["agent.run.prepare_request.sequential_trusted_host.v1"]
    schema_version: ExactOne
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
    computer_allowance: Annotated[int, Field(ge=1, le=MAX_EXACT_INTEGER)]
    delegation_lifetime_seconds: Annotated[int, Field(ge=1, le=MAX_EXACT_INTEGER)]
    request: AgentRunRequestSchema

    @model_validator(mode="after")
    def validate_exact_contract(self) -> SequentialRunPrepareRequestSchema:
        payload = self.model_dump(mode="json", exclude_unset=True)
        parse_sequential_run_prepare_request(payload)
        bounded(payload, maximum=MAX_PREPARE_REQUEST_BYTES, label="prepare request")
        return self

    def to_domain(self) -> DomainSequentialRunPrepareRequest:
        return parse_sequential_run_prepare_request(
            self.model_dump(mode="json", exclude_unset=True)
        )

    def to_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_unset=True)


class SequentialRunChallengePacketSchema(StrictSchema):
    schema_id: Literal["agent.run.challenge_packet.sequential_trusted_host.v1"]
    schema_version: ExactOne
    challenge_id: CanonicalUuid
    challenge_token: CanonicalBase64url32
    safe_computer_resource_descriptor: dict[str, Any]
    prepare_request: SequentialRunPrepareRequestSchema

    @model_validator(mode="after")
    def validate_exact_contract(self) -> SequentialRunChallengePacketSchema:
        payload = self.model_dump(mode="json", exclude_unset=True)
        parse_sequential_run_challenge_packet(payload)
        bounded(payload, maximum=MAX_CHALLENGE_PACKET_BYTES, label="challenge packet")
        return self

    def to_domain(self) -> DomainSequentialRunChallengePacket:
        return parse_sequential_run_challenge_packet(
            self.model_dump(mode="json", exclude_unset=True)
        )

    def to_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_unset=True)


class SequentialRunDisplayedPlanSchema(StrictSchema):
    schema_id: Literal["agent.run.plan.sequential_trusted_host.v1"]
    schema_version: ExactOne
    execution_profile: Literal[
        "agent.run.sequential.trusted_host.v1",
        "agent.run.sequential.contextual_trusted_host.v1",
        "agent.run.sequential.conversation_trusted_host.v1",
        "agent.run.sequential.conversation_contextual_trusted_host.v1",
    ]
    challenge_id: CanonicalUuid
    invocation_id: CanonicalUuid
    host_generation_id: CanonicalUuid
    command_name: Literal["kernel.agent_runs.invoke"]
    command_origin: Literal["local.cli", "local.http"]
    actor_id: Literal["local.node.operator"]
    authority_scope: AuthorityScope
    presenter_id: Identifier
    approval_method: Identifier
    warning_id: Literal["agent.run.warning.trusted_host_delegation.v1"]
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
    computer_allowance: Annotated[int, Field(ge=1, le=MAX_EXACT_INTEGER)]
    delegation_lifetime_seconds: Annotated[int, Field(ge=1, le=MAX_EXACT_INTEGER)]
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

    @model_validator(mode="after")
    def validate_exact_contract(self) -> SequentialRunDisplayedPlanSchema:
        DomainSequentialRunDisplayedPlan(self.model_dump(mode="json", exclude_unset=True))
        return self


class SequentialRunPrepareResultResponse(StrictSchema):
    schema_id: Literal["agent.run.prepare_result.sequential_trusted_host.v1"]
    schema_version: ExactOne
    challenge_packet: SequentialRunChallengePacketSchema
    plan: SequentialRunDisplayedPlanSchema
    plan_commitment: CanonicalHmac
    fingerprint: CanonicalFingerprint

    @model_validator(mode="after")
    def validate_exact_contract(self) -> SequentialRunPrepareResultResponse:
        payload = self.model_dump(mode="json", exclude_unset=True)
        parse_sequential_run_prepare_result(payload)
        bounded(payload, maximum=MAX_PREPARE_RESULT_BYTES, label="prepare result")
        return self

    @classmethod
    def from_domain(
        cls,
        result: DomainSequentialRunPrepareResult,
    ) -> SequentialRunPrepareResultResponse:
        if type(result) is not DomainSequentialRunPrepareResult:
            raise TypeError("sequential prepare result is unavailable.")
        exact = parse_sequential_run_prepare_result(result.to_transport_payload())
        if exact != result:
            raise ValueError("sequential prepare result failed exact revalidation.")
        response = cls.model_validate(plain_object(exact.to_transport_payload(), label="result"))
        return cls.model_validate(response.model_dump(mode="json", exclude_unset=True))


SequentialRunStartRequestSchema = SequentialRunChallengePacketSchema


class SequentialRunInitialApprovalDecisionSchema(StrictSchema):
    schema_id: Literal["agent.run.approval_decision.sequential_trusted_host.v1"]
    schema_version: ExactOne
    challenge_packet: SequentialRunChallengePacketSchema
    decision: Literal["approve", "deny"]
    presenter_proof: WebShellPresenterProofSchema | None

    @model_validator(mode="after")
    def validate_presenter_cross_product(self) -> SequentialRunInitialApprovalDecisionSchema:
        session_id = self.challenge_packet.prepare_request.presenter_session_id
        proof = self.presenter_proof
        if (session_id is None) != (proof is None):
            raise ValueError("presenter proof and selected presenter session are inconsistent.")
        if proof is not None and (
            proof.presenter_session_id != session_id
            or proof.target_kind != "run_plan"
            or proof.target_id != self.challenge_packet.challenge_id
            or proof.decision != self.decision
        ):
            raise ValueError("presenter proof does not match the initial decision.")
        payload = self.model_dump(mode="json", exclude_unset=True)
        if proof is None:
            # The kernel parser owns the exact CLI/null branch. Web proof
            # verification remains in the host-owned application seam.
            parse_sequential_run_approval_decision(payload)
        else:
            parse_sequential_run_challenge_packet(payload["challenge_packet"])
        bounded(payload, maximum=MAX_INITIAL_DECISION_BYTES, label="approval decision")
        return self

    def to_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_unset=True)


class SequentialRunInitialApprovalHttpRequestSchema(SequentialRunInitialApprovalDecisionSchema):
    """HTTP-only branch of the nullable cross-transport decision DTO."""

    presenter_proof: WebShellPresenterProofSchema


class SequentialRunInitialApprovalDecisionResultResponse(StrictSchema):
    schema_id: Literal["agent.run.approval_decision_result.v1"]
    schema_version: ExactOne
    challenge_id: CanonicalUuid
    state: Literal[
        "approved",
        "denied",
        "expired",
        "already_decided",
        "unavailable",
        "outcome_unknown",
    ]

    @classmethod
    def from_domain(
        cls,
        result: SequentialRunApprovalDecisionResult,
    ) -> SequentialRunInitialApprovalDecisionResultResponse:
        if type(result) is not SequentialRunApprovalDecisionResult:
            raise TypeError("initial approval decision result is unavailable.")
        exact = SequentialRunApprovalDecisionResult(result.payload)
        if exact != result:
            raise ValueError("initial approval decision result failed exact revalidation.")
        response = cls.model_validate(plain_object(exact.payload, label="approval result"))
        return cls.model_validate(response.model_dump(mode="json", exclude_unset=True))


class SequentialRunModelOptionResponse(StrictSchema):
    model_provider_id: Identifier
    model_id: Identifier
    model_provider_class: Identifier
    model_data_egress_class: Identifier
    model_advice: ModelAdviceResponse | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def validate_advice(self) -> SequentialRunModelOptionResponse:
        if self.model_advice is not None and (
            self.model_provider_class != "local_runtime"
            or self.model_data_egress_class != "local_process"
        ):
            raise ValueError("model advice requires a local inference provider.")
        return self


class SequentialRunMemoryBoundOptionResponse(StrictSchema):
    memory_recall_provider_id: Identifier
    memory_observe_provider_id: Identifier
    memory_plugin_id: Identifier
    memory_scope_id: MemoryScopeId


class SequentialRunComputerOptionResponse(StrictSchema):
    computer_selection_id: CanonicalSha256
    resource_reference: CanonicalUuid
    descriptor: dict[str, Any]

    @model_validator(mode="after")
    def validate_descriptor(self) -> SequentialRunComputerOptionResponse:
        descriptor = parse_computer_resource_descriptor(self.descriptor)
        if descriptor.resource_reference != self.resource_reference:
            raise ValueError("computer option reference and descriptor differ.")
        return self


class SequentialRunCompositionOptionsResponse(StrictSchema):
    schema_id: Literal["agent.run.sequential.composition_options.v2"]
    schema_version: ExactTwo
    execution_profile: Literal["agent.run.sequential.trusted_host.v1"]
    host_generation_id: CanonicalUuid
    agent_provider_id: Identifier
    model_options: list[SequentialRunModelOptionResponse] = Field(max_length=256)
    memory_disabled_available: ExactTrue
    memory_bound_options: list[SequentialRunMemoryBoundOptionResponse] = Field(max_length=256)
    computer_options: list[SequentialRunComputerOptionResponse] = Field(max_length=256)

    @model_validator(mode="after")
    def validate_order_and_uniqueness(self) -> SequentialRunCompositionOptionsResponse:
        identities = (
            tuple((item.model_provider_id, item.model_id) for item in self.model_options),
            tuple(
                (
                    item.memory_recall_provider_id,
                    item.memory_observe_provider_id,
                    item.memory_scope_id,
                )
                for item in self.memory_bound_options
            ),
            tuple((item.computer_selection_id,) for item in self.computer_options),
        )
        if any(values != tuple(sorted(set(values))) for values in identities):
            raise ValueError("composition options must be sorted and unique.")
        resource_references = tuple(item.resource_reference for item in self.computer_options)
        if len(resource_references) != len(set(resource_references)):
            raise ValueError("computer option resource references must be unique.")
        return self

    @classmethod
    def from_projection(
        cls,
        projection: SequentialRunCompositionOptionsProjection,
        *,
        include_model_advice: bool = False,
    ) -> SequentialRunCompositionOptionsResponse:
        if type(projection) is not SequentialRunCompositionOptionsProjection:
            raise TypeError("sequential composition options are unavailable.")
        model_options = [
            {
                "model_provider_id": item.model_provider_id,
                "model_id": item.model_id,
                "model_provider_class": item.model_provider_class,
                "model_data_egress_class": item.model_data_egress_class,
                "model_advice": item.model_advice if include_model_advice else None,
            }
            for item in projection.model_options
        ]
        memory_options = [
            {
                "memory_recall_provider_id": item.memory_recall_provider_id,
                "memory_observe_provider_id": item.memory_observe_provider_id,
                "memory_plugin_id": item.memory_plugin_id,
                "memory_scope_id": item.memory_scope_id,
            }
            for item in projection.memory_bound_options
        ]
        computer_options: list[dict[str, Any]] = []
        for item in projection.computer_options:
            descriptor = revalidate_computer_resource_descriptor(item.descriptor)
            computer_options.append(
                {
                    "computer_selection_id": item.computer_selection_id,
                    "resource_reference": item.resource_reference,
                    "descriptor": plain_object(
                        descriptor.payload,
                        label="resource descriptor",
                    ),
                }
            )
        response = cls.model_validate(
            {
                "schema_id": _COMPOSITION_OPTIONS_SCHEMA_ID,
                "schema_version": 2,
                "execution_profile": projection.execution_profile,
                "host_generation_id": projection.host_generation_id,
                "agent_provider_id": projection.agent_provider_id,
                "model_options": model_options,
                "memory_disabled_available": projection.memory_disabled_available,
                "memory_bound_options": memory_options,
                "computer_options": computer_options,
            }
        )
        bounded(
            response.model_dump(mode="json", exclude_unset=True),
            maximum=MAX_HTTP_RESPONSE_BYTES,
            label="composition options response",
        )
        return cls.model_validate(response.model_dump(mode="json", exclude_unset=True))


__all__ = (
    "AdvertisedShellPredicateSchema",
    "AgentRunRequestSchema",
    "AgentRunTextBlockSchema",
    "ComputerExecutionRequestSchema",
    "ExactExecutablePredicateSchema",
    "LegacyAgentRunInspectionResponse",
    "ProfileAwareAgentRunInspectionResponse",
    "SequentialComputerOperationApprovalDecisionResultResponse",
    "SequentialComputerOperationApprovalDecisionSchema",
    "SequentialComputerOperationApprovalHttpRequestSchema",
    "SequentialComputerOperationApprovalPacketResponse",
    "SequentialComputerOperationApprovalPlanResponse",
    "SequentialComputerOperationApprovalQueryResponse",
    "SequentialRunCancellationRequestSchema",
    "SequentialRunCancellationResultResponse",
    "SequentialRunChallengePacketSchema",
    "SequentialRunCompositionOptionsResponse",
    "SequentialRunInitialApprovalDecisionResultResponse",
    "SequentialRunInitialApprovalDecisionSchema",
    "SequentialRunInitialApprovalHttpRequestSchema",
    "SequentialRunInspectionResponse",
    "SequentialRunInspectionQuerySchema",
    "SequentialRunPrepareRequestSchema",
    "SequentialRunPrepareResultResponse",
    "SequentialRunPublicResponseDisclosureResponse",
    "SequentialRunResponseConstructionStartResultHttpMapping",
    "SequentialRunResponseConstructionStartResultResponse",
    "SequentialRunStartRequestSchema",
    "SequentialRunStartResultResponse",
    "WebShellPresenterProofSchema",
    "profile_aware_agent_run_inspection_response",
)
