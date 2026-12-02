"""Strict ADR-123 execution schemas for the local HTTP surface."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Annotated, Any, ClassVar, Literal

from pydantic import Field, model_validator

from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    parse_agent_run_sequential_public_response_disclosure,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResult,
    AgentRunSequentialResponseConstructionCommandResultState,
    parse_agent_run_sequential_response_construction_command_result,
    revalidate_agent_run_sequential_response_construction_command_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResult,
    parse_agent_run_sequential_command_result,
    revalidate_agent_run_sequential_command_result,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalPacket,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_inspection_contracts import (
    AgentRunSequentialInspection,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_MAX_ARGUMENT_AGGREGATE_UTF8_BYTES,
    COMPUTER_EXECUTE_MAX_ARGUMENT_COUNT,
    COMPUTER_EXECUTE_MAX_ARGUMENT_UTF8_BYTES,
    COMPUTER_EXECUTE_MAX_PATH_UTF8_BYTES,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.surfaces.http.features.agents.agent_runs.sequential.contracts import (
    ProfileAwareAgentRunInspectionKind,
    ProfileAwareAgentRunInspectionProjection,
    SequentialComputerOperationApprovalDecisionProjection,
    SequentialComputerOperationApprovalQueryProjection,
    SequentialComputerOperationApprovalQueryState,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.schema_primitives import (
    MAX_CANCEL_BYTES,
    MAX_HTTP_RESPONSE_BYTES,
    MAX_OPERATION_DECISION_BYTES,
    MAX_OPERATION_PACKET_BYTES,
    AgentRunTextBlockSchema,
    CanonicalBase64url32,
    CanonicalFingerprint,
    CanonicalHmac,
    CanonicalTimestamp,
    CanonicalUuid,
    ExactOne,
    NonnegativeSigned64,
    PositiveSigned64,
    StrictSchema,
    WebShellPresenterProofSchema,
    bounded,
    plain_object,
)

_OPERATION_QUERY_SCHEMA_ID = "agent.run.computer_operation_approval_query_result.v1"
_OPERATION_RESULT_SCHEMA_ID = "agent.run.computer_operation_approval_decision_result.v1"
_RESPONSE_CONSTRUCTION_NO_STORE_HEADERS = MappingProxyType({"Cache-Control": "no-store"})
_RESPONSE_CONSTRUCTION_STATUS_BY_STATE = {
    AgentRunSequentialResponseConstructionCommandResultState.COMMAND_DENIED: 422,
    AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE: 503,
    AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_REQUIRED: 409,
    AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_EXPIRED: 410,
    AgentRunSequentialResponseConstructionCommandResultState.APPROVAL_DENIED: 403,
    AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_IN_PROGRESS: 202,
    AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_COMPLETED: 200,
    AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_FAILED: 200,
    AgentRunSequentialResponseConstructionCommandResultState.IDEMPOTENCY_CONFLICT: 409,
    AgentRunSequentialResponseConstructionCommandResultState.ALREADY_RUNNING: 409,
    AgentRunSequentialResponseConstructionCommandResultState.ALREADY_TERMINAL: 409,
    AgentRunSequentialResponseConstructionCommandResultState.CANCELLED: 200,
    AgentRunSequentialResponseConstructionCommandResultState.FAILED: 200,
    AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN: 503,
    AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED: 200,
    AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD: 503,
}


class ComputerExecutionRequestSchema(StrictSchema):
    schema_version: ExactOne
    executable: str = Field(min_length=1)
    arguments: list[str] = Field(max_length=COMPUTER_EXECUTE_MAX_ARGUMENT_COUNT)
    cwd: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_generic_bounds(self) -> ComputerExecutionRequestSchema:
        for field_name, value in (("executable", self.executable), ("cwd", self.cwd)):
            if len(value.encode("utf-8")) > COMPUTER_EXECUTE_MAX_PATH_UTF8_BYTES:
                raise ValueError(f"{field_name} exceeds its UTF-8 byte limit.")
        aggregate = 0
        for argument in self.arguments:
            size = len(argument.encode("utf-8"))
            if size > COMPUTER_EXECUTE_MAX_ARGUMENT_UTF8_BYTES:
                raise ValueError("computer argument exceeds its UTF-8 byte limit.")
            aggregate += size
        if aggregate > COMPUTER_EXECUTE_MAX_ARGUMENT_AGGREGATE_UTF8_BYTES:
            raise ValueError("computer arguments exceed their aggregate UTF-8 byte limit.")
        return self


class SequentialComputerOperationApprovalPlanResponse(StrictSchema):
    schema_id: Literal["agent.run.computer_operation_approval_plan.v1"]
    schema_version: ExactOne
    approval_id: CanonicalUuid
    invocation_id: CanonicalUuid
    job_id: CanonicalUuid
    run_id: CanonicalUuid
    delegation_id: CanonicalUuid
    worker_generation_id: CanonicalUuid
    callback_ordinal: PositiveSigned64
    predicate_ordinal: Annotated[int, Field(ge=1, le=16)]
    approval_requirement: Literal["per_operation"]
    expected_delegation_revision: PositiveSigned64
    operation_id: CanonicalUuid
    prospective_allowance_ordinal: Annotated[int, Field(ge=1, le=MAX_EXACT_INTEGER)]
    operation_request_commitment: CanonicalHmac
    resource_reference: CanonicalUuid
    principal_class: Literal["current_user"]
    computer_output_flow_id: Literal["computer.output_to_agent_bound_model_and_local_operator.v1"]
    presenter_session_id: CanonicalUuid | None
    presenter_nonce: CanonicalBase64url32
    issued_at: CanonicalTimestamp
    expires_at: CanonicalTimestamp
    request: ComputerExecutionRequestSchema


class SequentialComputerOperationApprovalPacketResponse(StrictSchema):
    schema_id: Literal["agent.run.computer_operation_approval_packet.v1"]
    schema_version: ExactOne
    plan: SequentialComputerOperationApprovalPlanResponse
    approval_plan_commitment: CanonicalHmac
    fingerprint: CanonicalFingerprint

    @model_validator(mode="after")
    def validate_fingerprint(self) -> SequentialComputerOperationApprovalPacketResponse:
        expected = self.approval_plan_commitment.removeprefix("hmac-sha256:")[:16]
        if self.fingerprint != expected:
            raise ValueError("operation approval fingerprint does not match commitment.")
        bounded(
            self.model_dump(mode="json", exclude_unset=True),
            maximum=MAX_OPERATION_PACKET_BYTES,
            label="operation approval packet",
        )
        return self


class SequentialComputerOperationApprovalQueryResponse(StrictSchema):
    schema_id: Literal["agent.run.computer_operation_approval_query_result.v1"]
    schema_version: ExactOne
    state: Literal["pending", "none", "unavailable", "outcome_unknown"]
    approval_id: CanonicalUuid | None
    packet: SequentialComputerOperationApprovalPacketResponse | None
    folder_for_request: str | None = Field(
        default=None, min_length=1, max_length=4096, exclude_if=lambda value: value is None
    )
    can_remember_for_request: Literal[True] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def validate_nullable_cross_product(
        self,
    ) -> SequentialComputerOperationApprovalQueryResponse:
        pending = self.state == "pending"
        if pending and (self.approval_id is None or self.packet is None):
            raise ValueError("operation approval query nullable fields are inconsistent.")
        if not pending and (
            self.approval_id is not None
            or self.packet is not None
            or self.can_remember_for_request is not None
            or self.folder_for_request is not None
        ):
            raise ValueError("operation approval query nullable fields are inconsistent.")
        if pending and self.packet is not None and self.packet.plan.approval_id != self.approval_id:
            raise ValueError("operation approval query ids differ.")
        return self

    @classmethod
    def from_projection(
        cls,
        projection: SequentialComputerOperationApprovalQueryProjection,
        *,
        request_scope: bool = False,
        folder_scope: bool = False,
    ) -> SequentialComputerOperationApprovalQueryResponse:
        if type(projection) is not SequentialComputerOperationApprovalQueryProjection:
            raise TypeError("operation approval query result is unavailable.")
        packet_payload: dict[str, Any] | None = None
        domain_packet: SequentialComputerOperationApprovalPacket | None = None
        if projection.state is SequentialComputerOperationApprovalQueryState.PENDING:
            if projection.packet_payload is None or projection.computer_contract_id is None:
                raise ValueError("pending operation approval packet is unavailable.")
            domain_packet = SequentialComputerOperationApprovalPacket.from_payload(
                projection.packet_payload,
                contract_id=projection.computer_contract_id,
            )
            if domain_packet.plan.payload["presenter_session_id"] is None:
                raise ValueError("HTTP operation approval requires a Web presenter session.")
            packet_payload = plain_object(domain_packet.payload, label="operation packet")
        response = cls.model_validate(
            {
                "schema_id": _OPERATION_QUERY_SCHEMA_ID,
                "schema_version": 1,
                "state": projection.state.value,
                "approval_id": projection.approval_id,
                "packet": packet_payload,
                **(
                    {"folder_for_request": projection.folder}
                    if folder_scope and projection.folder
                    else {}
                ),
                **(
                    {"can_remember_for_request": True}
                    if request_scope and projection.can_remember_for_request
                    else {}
                ),
            }
        )
        if packet_payload is not None:
            if domain_packet is None or response.packet is None:
                raise ValueError("pending operation approval packet is unavailable.")
            round_trip = SequentialComputerOperationApprovalPacket.from_payload(
                response.packet.model_dump(mode="json", exclude_unset=True),
                contract_id=projection.computer_contract_id,
            )
            if round_trip != domain_packet:
                raise ValueError("operation approval packet failed exact revalidation.")
        return cls.model_validate(response.model_dump(mode="json", exclude_unset=True))


class SequentialComputerOperationApprovalDecisionSchema(StrictSchema):
    schema_id: Literal["agent.run.computer_operation_approval_decision.v1"]
    schema_version: ExactOne
    approval_id: CanonicalUuid
    approval_plan_commitment: CanonicalHmac
    decision: Literal["approve", "deny"]
    presenter_proof: WebShellPresenterProofSchema | None

    @model_validator(mode="after")
    def validate_presenter_cross_product(
        self,
    ) -> SequentialComputerOperationApprovalDecisionSchema:
        proof = self.presenter_proof
        if proof is not None and (
            proof.target_kind
            not in (
                "computer_operation",
                "computer_operation_for_request",
                "computer_folder_for_request",
            )
            or proof.target_kind
            in ("computer_operation_for_request", "computer_folder_for_request")
            and proof.decision != "approve"
            or proof.target_id != self.approval_id
            or proof.target_commitment != self.approval_plan_commitment
            or proof.decision != self.decision
        ):
            raise ValueError("presenter proof does not match the operation decision.")
        payload = self.model_dump(mode="json", exclude_unset=True)
        bounded(
            payload,
            maximum=MAX_OPERATION_DECISION_BYTES,
            label="operation decision",
        )
        return self

    def to_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_unset=True)


class SequentialComputerOperationApprovalHttpRequestSchema(
    SequentialComputerOperationApprovalDecisionSchema
):
    """HTTP-only branch of the nullable cross-presenter decision DTO."""

    presenter_proof: WebShellPresenterProofSchema


class SequentialComputerOperationApprovalDecisionResultResponse(StrictSchema):
    schema_id: Literal["agent.run.computer_operation_approval_decision_result.v1"]
    schema_version: ExactOne
    approval_id: CanonicalUuid
    state: Literal[
        "approved",
        "denied",
        "expired",
        "already_decided",
        "unavailable",
        "outcome_unknown",
    ]

    @classmethod
    def from_projection(
        cls,
        projection: SequentialComputerOperationApprovalDecisionProjection,
    ) -> SequentialComputerOperationApprovalDecisionResultResponse:
        if type(projection) is not SequentialComputerOperationApprovalDecisionProjection:
            raise TypeError("operation approval decision result is unavailable.")
        response = cls.model_validate(
            {
                "schema_id": _OPERATION_RESULT_SCHEMA_ID,
                "schema_version": 1,
                "approval_id": projection.approval_id,
                "state": projection.state.value,
            }
        )
        return cls.model_validate(response.model_dump(mode="json", exclude_unset=True))


class SequentialRunCancellationRequestSchema(StrictSchema):
    schema_id: Literal["agent.run.cancel_request.sequential_trusted_host.v1"]
    schema_version: ExactOne
    job_id: CanonicalUuid
    run_id: CanonicalUuid
    expected_delegation_revision: PositiveSigned64

    @model_validator(mode="after")
    def validate_size(self) -> SequentialRunCancellationRequestSchema:
        bounded(
            self.model_dump(mode="json", exclude_unset=True),
            maximum=MAX_CANCEL_BYTES,
            label="cancel request",
        )
        return self

    def to_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_unset=True)


class _SequentialRunCommandResultResponse(StrictSchema):
    _command_namespace: ClassVar[AgentRunSequentialCommandNamespace]

    schema_id: Literal["agent.run.sequential.command_result.v1"]
    schema_version: ExactOne
    state: Literal[
        "command_denied",
        "unavailable",
        "challenge_required",
        "challenge_expired",
        "approval_denied",
        "duplicate_in_progress",
        "duplicate_completed",
        "duplicate_failed",
        "idempotency_conflict",
        "already_running",
        "cancellation_in_progress",
        "revision_conflict",
        "already_terminal",
        "cancelled",
        "failed",
        "outcome_unknown",
        "succeeded",
    ]
    lifecycle_present: bool
    challenge_id: CanonicalUuid | None
    invocation_id: CanonicalUuid | None
    job_id: CanonicalUuid | None
    run_id: CanonicalUuid | None
    delegation_id: CanonicalUuid | None
    reason_code: str | None
    duplicate_state: Literal["in_progress", "completed", "failed"] | None
    resource_quarantined: bool
    response: dict[str, Any] | None
    observation_lane_state: (
        Literal[
            "disabled",
            "in_progress",
            "succeeded",
            "failed",
            "outcome_unknown",
            "not_recorded",
        ]
        | None
    )

    @model_validator(mode="after")
    def validate_exact_union(self) -> _SequentialRunCommandResultResponse:
        payload = self.model_dump(mode="json", exclude_unset=True)
        parse_agent_run_sequential_command_result(
            payload,
            command_namespace=self._command_namespace,
        )
        bounded(payload, maximum=MAX_HTTP_RESPONSE_BYTES, label="command result")
        return self

    @classmethod
    def from_domain(
        cls,
        result: AgentRunSequentialCommandResult,
    ) -> _SequentialRunCommandResultResponse:
        exact = revalidate_agent_run_sequential_command_result(result)
        if exact.command_namespace is not cls._command_namespace:
            raise ValueError("command result belongs to a different namespace.")
        response = cls.model_validate(exact.to_payload())
        reparsed = parse_agent_run_sequential_command_result(
            response.model_dump(mode="json", exclude_unset=True),
            command_namespace=cls._command_namespace,
        )
        if reparsed != exact:
            raise ValueError("command result failed exact response revalidation.")
        return response


class SequentialRunStartResultResponse(_SequentialRunCommandResultResponse):
    _command_namespace = AgentRunSequentialCommandNamespace.START


class SequentialRunCancellationResultResponse(_SequentialRunCommandResultResponse):
    _command_namespace = AgentRunSequentialCommandNamespace.CANCELLATION


class SequentialRunPublicResponseDisclosureResponse(StrictSchema):
    """Exact released-disclosure body nested in a selected-v2 result."""

    schema_id: Literal["agent.run.sequential.public_response_disclosure.v1"]
    schema_version: ExactOne
    blocks: list[AgentRunTextBlockSchema] = Field(max_length=4_096)

    @model_validator(mode="after")
    def validate_exact_contract(self) -> SequentialRunPublicResponseDisclosureResponse:
        parse_agent_run_sequential_public_response_disclosure(
            self.model_dump(mode="json", exclude_unset=True)
        )
        return self


class SequentialRunResponseConstructionStartResultResponse(StrictSchema):
    """Exact selected-v2 start result that the HTTP sink can carry."""

    schema_id: Literal["agent.run.sequential.command_result.v2"]
    schema_version: Annotated[int, Field(strict=True, ge=2, le=2)]
    state: Literal[
        "command_denied",
        "unavailable",
        "challenge_required",
        "challenge_expired",
        "approval_denied",
        "duplicate_in_progress",
        "duplicate_completed",
        "duplicate_failed",
        "idempotency_conflict",
        "already_running",
        "already_terminal",
        "cancelled",
        "failed",
        "outcome_unknown",
        "succeeded",
        "disclosure_withheld",
    ]
    lifecycle_present: bool
    challenge_id: CanonicalUuid | None
    invocation_id: CanonicalUuid | None
    job_id: CanonicalUuid | None
    run_id: CanonicalUuid | None
    delegation_id: CanonicalUuid | None
    reason_code: str | None
    duplicate_state: Literal["in_progress", "completed", "failed"] | None
    resource_quarantined: bool
    disclosure_disposition: Literal[
        "not_applicable",
        "released",
        "withheld",
        "failed",
        "outcome_unknown",
        "not_replayed",
    ]
    disclosure: SequentialRunPublicResponseDisclosureResponse | None
    observation_lane_state: (
        Literal[
            "disabled",
            "in_progress",
            "succeeded",
            "failed",
            "outcome_unknown",
            "not_recorded",
        ]
        | None
    )

    @model_validator(mode="after")
    def validate_exact_union(
        self,
    ) -> SequentialRunResponseConstructionStartResultResponse:
        payload = self.model_dump(mode="json", exclude_unset=True)
        parse_agent_run_sequential_response_construction_command_result(payload)
        bounded(
            payload,
            maximum=MAX_HTTP_RESPONSE_BYTES,
            label="response construction command result",
        )
        return self

    @classmethod
    def from_domain(
        cls,
        result: AgentRunSequentialResponseConstructionCommandResult,
    ) -> SequentialRunResponseConstructionStartResultResponse:
        exact = revalidate_agent_run_sequential_response_construction_command_result(result)
        if (
            exact.state
            is AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_FAILED
        ):
            raise ValueError("disclosure_failed has no HTTP result mapping.")
        response = cls.model_validate(exact.to_payload())
        reparsed = parse_agent_run_sequential_response_construction_command_result(
            response.model_dump(mode="json", exclude_unset=True)
        )
        if reparsed != exact:
            raise ValueError(
                "response construction command result failed exact response revalidation."
            )
        return response


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunResponseConstructionStartResultHttpMapping:
    """Bounded v2 response plus exact non-body HTTP mapping metadata.

    Body-byte construction and the one handoff attempt remain route/owner work;
    this adapter does not claim that Pydantic or ``JSONResponse`` preserves the
    domain object's already-built canonical bytes.
    """

    response: SequentialRunResponseConstructionStartResultResponse
    status_code: int
    headers: Mapping[str, str]

    def __post_init__(self) -> None:
        if type(self.response) is not SequentialRunResponseConstructionStartResultResponse:
            raise TypeError("response construction HTTP result is unavailable.")
        state = AgentRunSequentialResponseConstructionCommandResultState(self.response.state)
        if state not in _RESPONSE_CONSTRUCTION_STATUS_BY_STATE:
            raise ValueError("response construction command result has no HTTP mapping.")
        expected_status = _RESPONSE_CONSTRUCTION_STATUS_BY_STATE[state]
        if type(self.status_code) is not int or self.status_code != expected_status:
            raise ValueError("response construction HTTP status is inconsistent.")
        if self.headers is not _RESPONSE_CONSTRUCTION_NO_STORE_HEADERS:
            raise ValueError("response construction HTTP headers are inconsistent.")

    @classmethod
    def from_domain(
        cls,
        result: AgentRunSequentialResponseConstructionCommandResult,
    ) -> SequentialRunResponseConstructionStartResultHttpMapping:
        response = SequentialRunResponseConstructionStartResultResponse.from_domain(result)
        state = AgentRunSequentialResponseConstructionCommandResultState(response.state)
        if state not in _RESPONSE_CONSTRUCTION_STATUS_BY_STATE:
            raise ValueError("response construction command result has no HTTP mapping.")
        status_code = _RESPONSE_CONSTRUCTION_STATUS_BY_STATE[state]
        return cls(
            response=response,
            status_code=status_code,
            headers=_RESPONSE_CONSTRUCTION_NO_STORE_HEADERS,
        )

    def __repr__(self) -> str:
        return "<SequentialRunResponseConstructionStartResultHttpMapping redacted>"


class SequentialRunInspectionResponse(StrictSchema):
    schema_id: Literal["agent.run.sequential.inspection.v1"]
    schema_version: ExactOne
    classification: Literal[
        "running",
        "completed",
        "failed",
        "cancelled",
        "outcome_unknown",
        "invalid",
        "unavailable",
    ]
    reason_code: str | None
    record: dict[str, Any] | None

    @model_validator(mode="after")
    def validate_exact_contract(self) -> SequentialRunInspectionResponse:
        AgentRunSequentialInspection(self.model_dump(mode="json", exclude_unset=True))
        bounded(
            self.model_dump(mode="json", exclude_unset=True),
            maximum=MAX_HTTP_RESPONSE_BYTES,
            label="sequential inspection",
        )
        return self


class SequentialRunInspectionQuerySchema(StrictSchema):
    after_sequence: NonnegativeSigned64 = 0
    page_limit: Annotated[int, Field(strict=True, ge=1, le=256)] = 256


class LegacyAgentRunInspectionResponse(StrictSchema):
    app_home: str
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
    errors: list[str]

    @model_validator(mode="after")
    def validate_response_bound(self) -> LegacyAgentRunInspectionResponse:
        bounded(
            self.model_dump(mode="json", exclude_unset=True),
            maximum=MAX_HTTP_RESPONSE_BYTES,
            label="legacy agent Run inspection",
        )
        return self


type ProfileAwareAgentRunInspectionResponse = (
    SequentialRunInspectionResponse | LegacyAgentRunInspectionResponse
)


def profile_aware_agent_run_inspection_response(
    projection: ProfileAwareAgentRunInspectionProjection,
) -> ProfileAwareAgentRunInspectionResponse:
    if type(projection) is not ProfileAwareAgentRunInspectionProjection:
        raise TypeError("profile-aware agent Run inspection is unavailable.")
    if projection.profile_kind is ProfileAwareAgentRunInspectionKind.SEQUENTIAL:
        response = SequentialRunInspectionResponse.model_validate(
            plain_object(
                projection.sequential_payload,
                label="sequential agent Run inspection",
            )
        )
        return SequentialRunInspectionResponse.model_validate(
            response.model_dump(mode="json", exclude_unset=True)
        )
    response = LegacyAgentRunInspectionResponse.model_validate(
        plain_object(
            projection.legacy_payload,
            label="legacy agent Run inspection",
        )
    )
    return LegacyAgentRunInspectionResponse.model_validate(
        response.model_dump(mode="json", exclude_unset=True)
    )


__all__ = (
    "ComputerExecutionRequestSchema",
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
    "SequentialRunInspectionResponse",
    "SequentialRunInspectionQuerySchema",
    "SequentialRunPublicResponseDisclosureResponse",
    "SequentialRunResponseConstructionStartResultHttpMapping",
    "SequentialRunResponseConstructionStartResultResponse",
    "SequentialRunStartResultResponse",
    "profile_aware_agent_run_inspection_response",
)
