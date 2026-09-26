"""Closed HTTP projection of read and model-disclosure reviews."""

import hashlib
from typing import Any, Literal

from pydantic import Field, model_validator

from branespace.kernel.domain.computer.resources.artifact_approvals import ComputerArtifactApproval
from branespace.surfaces.http.features.agents.agent_runs.sequential.schema_primitives import (
    CanonicalUuid,
    ExactOne,
    NonnegativeSigned64,
    PositiveSigned64,
    StrictSchema,
)

from .function_tool_schemas import FunctionToolOperationProof


class ComputerArtifactReview(StrictSchema):
    approval: dict[str, Any]
    rendering: str = Field(min_length=1, max_length=24_576)


class ComputerArtifactApprovalResponse(StrictSchema):
    schema_id: Literal["agent.run.computer_artifact_approval_inspection.v1"]
    schema_version: ExactOne
    job_id: CanonicalUuid
    run_id: CanonicalUuid
    worker_generation: CanonicalUuid
    presenter_session_id: CanonicalUuid
    approval_revision: NonnegativeSigned64
    state: Literal[
        "idle",
        "pending",
        "approved",
        "denied",
        "expired",
        "invalidated",
        "outcome_unknown",
        "unavailable",
        "closed",
    ]
    approval_id: CanonicalUuid | None
    review: ComputerArtifactReview | None

    @model_validator(mode="after")
    def exact_review(self):
        if (self.state == "pending") != (self.review is not None):
            raise ValueError("Artifact approval review state is inconsistent.")
        if self.review is not None:
            record = ComputerArtifactApproval(self.review.approval).payload
            if (
                record["state"] != "prepared"
                or any(
                    record[key] != getattr(self, key)
                    for key in (
                        "job_id",
                        "run_id",
                        "worker_generation",
                        "presenter_session_id",
                        "approval_id",
                    )
                )
                or record["trusted_rendering_digest"]
                != "sha256:" + hashlib.sha256(self.review.rendering.encode("utf-8")).hexdigest()
            ):
                raise ValueError("Artifact approval review identity is inconsistent.")
        return self


class ComputerArtifactProof(FunctionToolOperationProof):
    schema_id: Literal["agent.run.web_shell_computer_artifact_presenter_proof.v1"]
    target_kind: Literal["computer_artifact"]
    stage: Literal["read", "disclose"]


class ComputerArtifactDecisionRequest(StrictSchema):
    tool_presenter_session_id: CanonicalUuid
    run_id: CanonicalUuid
    worker_generation: CanonicalUuid
    approval_revision: PositiveSigned64
    presenter_proof: ComputerArtifactProof
    wait_ms: int = Field(default=30_000, ge=0, le=30_000)


class ComputerArtifactDecisionResponse(StrictSchema):
    schema_id: Literal["agent.run.computer_artifact_approval_decision.v1"]
    schema_version: ExactOne
    job_id: CanonicalUuid
    approval_id: CanonicalUuid
    approval_revision: PositiveSigned64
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
