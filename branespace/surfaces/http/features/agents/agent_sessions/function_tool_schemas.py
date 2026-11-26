"""Closed controls for the Accepted function-tool initial and operation variants."""

from __future__ import annotations

import hashlib
from typing import Any, Literal

from pydantic import Field, model_validator

from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    parse_sequential_run_challenge_packet,
    parse_sequential_run_prepare_result,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    is_function_tool_variant,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.schema_primitives import (
    AuthorityScope,
    CanonicalFingerprint,
    CanonicalHmac,
    CanonicalSha256,
    CanonicalTimestamp,
    CanonicalUuid,
    ExactOne,
    Identifier,
    NonnegativeSigned64,
    PositiveSigned64,
    ShellOrigin,
    StrictSchema,
    WebShellPresenterProofSchema,
)
from branespace.surfaces.http.features.agents.sequential_presets.function_tool_schemas import (
    PresetId,
    PresetRevision,
)

from .schemas import (
    AgentSessionAttachmentRequest,
    AgentSessionTextBlockRequest,
    AgentSessionTurnSubmissionResponse,
)


class FunctionToolSubmissionReceiptResponse(StrictSchema):
    state: Literal["pending", "accepted"]
    submission: AgentSessionTurnSubmissionResponse | None

    @model_validator(mode="after")
    def exact_receipt_state(self):
        if (self.state == "pending") != (self.submission is None):
            raise ValueError("Submission receipt state is inconsistent.")
        return self


class FunctionToolReadRequests(StrictSchema):
    binding_id: CanonicalUuid
    maximum_call_count: int = Field(ge=1, le=32)
    arguments: list[dict[str, Any]] = Field(min_length=1, max_length=32)


class FunctionToolConstructionSelection(StrictSchema):
    schema_id: Literal["agent.run.sequential.response_construction_selection.v1"]
    schema_version: ExactOne
    operator_provider_ids: list[Identifier] = Field(max_length=32)


class FunctionToolTurnSubmitRequest(StrictSchema):
    preset_id: PresetId
    expected_revision: PresetRevision
    goal: list[AgentSessionTextBlockRequest] = Field(min_length=1, max_length=32)
    attachments: list[AgentSessionAttachmentRequest] = Field(default_factory=list, max_length=8)
    attachment_egress_confirmed: bool = False
    computer_allowance: int = Field(ge=1, le=MAX_EXACT_INTEGER)
    delegation_lifetime_seconds: int = Field(ge=1, le=MAX_EXACT_INTEGER)
    read_requests: list[FunctionToolReadRequests] = Field(default_factory=list, max_length=32)
    response_construction: FunctionToolConstructionSelection | None = None

    @model_validator(mode="after")
    def bounded_read_requests(self):
        from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

        if (
            sum(len(entry.arguments) for entry in self.read_requests) > 32
            or sum(entry.maximum_call_count for entry in self.read_requests) > 32
            or len(canonical_json_bytes([entry.model_dump() for entry in self.read_requests]))
            > 131_072
        ):
            raise ValueError("Read request set exceeds its limits.")
        return self


class InteractiveFunctionToolTurnSubmitRequest(FunctionToolTurnSubmitRequest):
    """Only a direct Agent turn may use a grant for a live app window."""

    app_document_grant: str | None = Field(default=None, min_length=36, max_length=36)


class RememberedToolConsentQuery(StrictSchema):
    profile_id: PresetId
    after_id: CanonicalUuid | None = None


class RememberedToolConsentRevoke(StrictSchema):
    profile_id: PresetId
    expected_revision: int = Field(ge=1, le=2)


class RememberedToolConsentResponse(StrictSchema):
    consent_id: CanonicalUuid
    profile_id: PresetId
    conversation_id: CanonicalUuid | None
    revision: int = Field(ge=1, le=2)
    state: Literal["active", "revoked"]
    scope: Literal["conversation", "profile"]
    tool_name: str = Field(min_length=1, max_length=1024)
    source_id: str = Field(min_length=1, max_length=1024)
    provider_plugin_id: Identifier
    connection_binding_digest: CanonicalSha256 | None
    issued_at: CanonicalTimestamp


class RememberedToolConsentPage(StrictSchema):
    profile_id: PresetId
    approvals: list[RememberedToolConsentResponse] = Field(max_length=50)
    next_cursor: CanonicalUuid | None


class FunctionToolInitialQuery(StrictSchema):
    after_revision: NonnegativeSigned64 = 0
    wait_ms: int = Field(default=0, ge=0, le=30_000)


class FunctionToolInitialDecisionRequest(StrictSchema):
    challenge_packet: dict[str, Any]
    presenter_proof: WebShellPresenterProofSchema
    wait_ms: int = Field(default=30_000, ge=0, le=30_000)

    @model_validator(mode="after")
    def exact_function_tool_packet(self):
        packet = parse_sequential_run_challenge_packet(self.challenge_packet)
        proof = self.presenter_proof
        if (
            not is_function_tool_variant(self.challenge_packet, "challenge_packet")
            or proof.target_kind != "run_plan"
            or proof.target_id != packet.challenge_id
        ):
            raise ValueError("Function-tool initial decision is invalid.")
        return self


class FunctionToolInitialResponse(StrictSchema):
    revision: PositiveSigned64
    state: Literal["preparing", "prepared", "running", "finished", "unavailable", "outcome_unknown"]
    session_id: CanonicalUuid
    turn_id: CanonicalUuid
    job_id: CanonicalUuid | None
    run_id: CanonicalUuid | None
    tool_presenter_ready: bool
    prepare_result: dict[str, Any] | None
    rendering: str | None = Field(max_length=8_388_608)

    @model_validator(mode="after")
    def exact_initial_projection(self):
        if (
            (self.state == "prepared") != (self.prepare_result is not None)
            or (self.prepare_result is None) != (self.rendering is None)
            or (self.job_id is None) != (self.run_id is None)
            or self.tool_presenter_ready
            and (self.state != "running" or self.job_id is None)
        ):
            raise ValueError("Function-tool initial projection is inconsistent.")
        if self.prepare_result is not None:
            prepared = parse_sequential_run_prepare_result(self.prepare_result)
            plan = prepared.plan.payload
            if (
                not is_function_tool_variant(self.prepare_result, "prepare_result")
                or plan["command_origin"] != "local.http"
                or plan["request"]["metadata"]["branespace.conversation_turn.v1"]["turn_id"]
                != self.turn_id
                or not self.rendering.isascii()
                or "challenge_token" in self.rendering
            ):
                raise ValueError("Function-tool initial projection is invalid.")
        return self


class FunctionToolInitialDecisionResponse(StrictSchema):
    state: Literal[
        "pending",
        "rejected",
        "initialized",
        "denied",
        "expired",
        "already_decided",
        "unavailable",
        "outcome_unknown",
    ]
    challenge_id: CanonicalUuid
    job_id: CanonicalUuid | None
    run_id: CanonicalUuid | None


class FunctionToolPresenterSession(StrictSchema):
    schema_id: Literal["agent.run.web_shell_tool_operation_session.v1"]
    schema_version: ExactOne
    job_id: CanonicalUuid
    parent_presenter_session_id: CanonicalUuid
    host_generation_id: CanonicalUuid
    presenter_session_id: CanonicalUuid
    shell_origin: ShellOrigin
    actor_id: Literal["local.node.operator"]
    authority_scope: AuthorityScope
    issued_at: CanonicalTimestamp
    expires_at: CanonicalTimestamp


class FunctionToolPresenterResponse(StrictSchema):
    job_id: CanonicalUuid
    session: FunctionToolPresenterSession


class FunctionToolPresenterRetirementResponse(StrictSchema):
    job_id: CanonicalUuid
    presenter_session_id: CanonicalUuid
    retired: bool


class FunctionToolApprovalQuery(FunctionToolInitialQuery):
    tool_presenter_session_id: CanonicalUuid


class FunctionToolApprovalResponse(StrictSchema):
    remember_scopes: list[Literal["request", "request_connection", "conversation", "profile"]] = (
        Field(default_factory=list, max_length=4)
    )
    job_id: CanonicalUuid
    presenter_session_id: CanonicalUuid
    state: Literal[
        "idle",
        "pending",
        "approved",
        "denied",
        "expired",
        "invalidated",
        "unavailable",
        "outcome_unknown",
        "closed",
    ]
    approval_revision: NonnegativeSigned64
    approval_id: CanonicalUuid | None
    approval: dict[str, Any] | None
    rendering: str | None = Field(
        min_length=1, max_length=393_216, pattern=r"^[\t\n\r\x20-\x7e]+$"
    )

    @model_validator(mode="after")
    def exact_operation_review(self):
        if (self.state == "pending") != (self.approval is not None) or (self.approval is None) != (
            self.rendering is None
        ):
            raise ValueError("Function-tool operation review is inconsistent.")
        if self.approval is not None:
            approval = ToolOperationApproval(self.approval).payload
            digest = "sha256:" + hashlib.sha256(self.rendering.encode("utf-8")).hexdigest()
            if (
                approval["approval_id"] != self.approval_id
                or approval["job_id"] != self.job_id
                or approval["presenter_session_id"] != self.presenter_session_id
                or approval["trusted_rendering_digest"] != digest
            ):
                raise ValueError("Function-tool operation review does not match its approval.")
        return self


class FunctionToolOperationProof(StrictSchema):
    schema_id: Literal["agent.run.web_shell_tool_operation_presenter_proof.v1"]
    schema_version: ExactOne
    presenter_session_id: CanonicalUuid
    target_kind: Literal["tool_operation"]
    approval_id: CanonicalUuid
    challenge_id: CanonicalUuid
    decision: Literal["approve", "deny"]
    canonical_request_digest: CanonicalSha256
    trusted_rendering_digest: CanonicalSha256
    fingerprint: CanonicalFingerprint
    actor_id: Identifier
    authority_scope: AuthorityScope
    shell_origin: ShellOrigin
    issued_at: CanonicalTimestamp
    expires_at: CanonicalTimestamp
    presenter_nonce: CanonicalUuid
    mac: CanonicalHmac


class FunctionToolRememberedOperationProof(FunctionToolOperationProof):
    schema_id: Literal["agent.run.web_shell_tool_operation_presenter_proof.v2"]
    decision: Literal["approve"]
    remember_scope: Literal["request", "request_connection", "conversation", "profile"]


class FunctionToolOperationDecisionRequest(StrictSchema):
    tool_presenter_session_id: CanonicalUuid
    run_id: CanonicalUuid
    worker_generation: CanonicalUuid
    approval_revision: PositiveSigned64
    presenter_proof: FunctionToolOperationProof | FunctionToolRememberedOperationProof = Field(
        discriminator="schema_id"
    )
    wait_ms: int = Field(default=30_000, ge=0, le=30_000)


class FunctionToolOperationDecisionResponse(StrictSchema):
    approval_id: CanonicalUuid
    state: Literal[
        "pending",
        "approved",
        "denied",
        "expired",
        "invalidated",
        "rejected",
        "unavailable",
        "outcome_unknown",
    ]
    approval_revision: PositiveSigned64
