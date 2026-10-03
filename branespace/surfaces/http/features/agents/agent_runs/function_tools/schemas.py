"""Closed additive response schemas; no raw arguments, results or live custody."""

from typing import Annotated, Any, Literal

from pydantic import AfterValidator, Field, model_validator

from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.surfaces.http.features.agents.agent_runs.sequential.schema_primitives import (
    CanonicalSha256,
    ExactOne,
    Identifier,
    NonnegativeSigned64,
    PositiveSigned64,
    StrictSchema,
)

type Correlation = Annotated[str, AfterValidator(require_correlation_id)]
type Timestamp = Annotated[str, Field(min_length=1, max_length=40)]
type TurnState = Literal[
    "queued",
    "running",
    "cancellation_requested",
    "completed",
    "failed",
    "cancelled",
    "outcome_unknown",
]
type Classification = Literal[
    "running",
    "completed",
    "failed",
    "cancelled",
    "outcome_unknown",
    "unavailable",
    "structural_invalid",
]


class FunctionToolReceiptResponse(StrictSchema):
    attempt_id: Correlation
    move_id: Correlation | None
    source_model_move_id: Correlation
    sequence: PositiveSigned64
    display_name: Annotated[str, Field(min_length=1, max_length=255)]
    binding_digest: CanonicalSha256 | None
    source_class: Literal["remote_mcp", "typed_capability"] | None
    source_id: Identifier | None
    connection_binding_digest: CanonicalSha256 | None
    settlement: Literal["succeeded", "failed"]
    effect_certainty: Literal["no_effect", "confirmed"]
    stage: Literal["proposal", "binding", "authorization", "connection", "dispatch", "response"]
    reason_code: Identifier | None
    recovery: Literal[
        "repair_arguments",
        "engine_may_replan",
        "tool_disabled_for_run",
        "user_action_required",
        "stop",
    ]
    next_action: Literal[
        "none", "inspect_run", "revise_request", "review_tool_settings", "review_authorization"
    ]
    observed_at: Timestamp
    settled_at: Timestamp | None
    rejected_at: Timestamp | None

    @model_validator(mode="after")
    def known_receipt(self):
        rejected = self.move_id is None
        if rejected != (self.rejected_at is not None) or rejected == (self.settled_at is not None):
            raise ValueError("known_receipt_timestamp_invalid")
        if rejected and (self.settlement != "failed" or self.effect_certainty != "no_effect"):
            raise ValueError("proposal_rejection_invalid")
        return self


class FunctionToolReceiptItemsResponse(StrictSchema):
    items: Annotated[list[FunctionToolReceiptResponse], Field(max_length=256)]
    next_after_sequence: PositiveSigned64 | None


class NativeToolActivityResponse(StrictSchema):
    kind: Literal[
        "web_search", "image_generation", "computer_execution", "computer_artifact_acquisition"
    ]
    succeeded: NonnegativeSigned64
    unsuccessful: NonnegativeSigned64
    unresolved: Annotated[int, Field(strict=True, ge=0, le=1)]

    @model_validator(mode="after")
    def nonempty(self):
        if self.succeeded + self.unsuccessful + self.unresolved == 0:
            raise ValueError("native_tool_activity_empty")
        return self


class FunctionToolTurnReceiptPageResponse(FunctionToolReceiptItemsResponse):
    schema_id: Literal["conversation.turn.tool_receipt_page.v1"]
    schema_version: ExactOne
    session_id: Correlation
    turn_id: Correlation
    state: TurnState
    revision: PositiveSigned64
    execution_profile: Identifier
    job_id: Correlation | None
    run_id: Correlation | None
    invocation_id: Correlation | None
    run_classification: Classification | None
    known_attempt_count: NonnegativeSigned64
    known_unsuccessful_count: NonnegativeSigned64
    completed_with_tool_limitations: bool
    native_tool_activity: Annotated[list[NativeToolActivityResponse], Field(max_length=4)]

    @model_validator(mode="after")
    def summary(self):
        if (
            len({item.kind for item in self.native_tool_activity}) != len(self.native_tool_activity)
            or sum(item.unresolved for item in self.native_tool_activity) > 1
            or self.job_id is None
            and self.native_tool_activity
            or self.run_classification == "completed"
            and any(item.unresolved or item.unsuccessful for item in self.native_tool_activity)
        ):
            raise ValueError("native_tool_activity_invalid")
        if (
            self.known_unsuccessful_count > self.known_attempt_count
            or len(self.items) > self.known_attempt_count
        ):
            raise ValueError("receipt_counts_invalid")
        if self.completed_with_tool_limitations != (
            self.state == "completed"
            and self.run_classification == "completed"
            and self.known_unsuccessful_count > 0
        ):
            raise ValueError("receipt_summary_invalid")
        return self


class FunctionToolMoveResponse(StrictSchema):
    move_id: Correlation
    sequence: PositiveSigned64
    move_type: Identifier
    state: Literal["running", "completed", "failed"]
    metadata: dict[str, Any]
    receipt_sequence: PositiveSigned64 | None
    created_at: Timestamp
    updated_at: Timestamp


class FunctionToolMovePageResponse(StrictSchema):
    items: Annotated[list[FunctionToolMoveResponse], Field(max_length=256)]
    next_after_sequence: PositiveSigned64 | None


class FunctionToolUnresolvedIntentResponse(StrictSchema):
    invocation_id: Correlation
    move_id: Correlation
    source_model_move_id: Correlation
    binding_digest: CanonicalSha256
    source_class: Literal["remote_mcp", "typed_capability"]
    connection_binding_digest: CanonicalSha256 | None
    reservation_event_id: Correlation
    dispatch_event_id: Correlation | None


class FunctionToolQuarantinedRunResponse(StrictSchema):
    scope: Literal["run"]
    run_id: Correlation
    move_id: Correlation
    binding_digest: CanonicalSha256
    connection_binding_digest: CanonicalSha256 | None


class FunctionToolRunRecordResponse(StrictSchema):
    job_id: Correlation
    run_id: Correlation
    invocation_id: Correlation
    execution_profile: Identifier
    binding_digest: CanonicalSha256
    job_state: Literal["running", "completed", "failed", "cancelled"]
    run_state: Literal["running", "completed", "failed", "cancelled"]
    delegation_id: Correlation
    delegation_state: Literal["active", "exhausted", "expired", "revoked", "closed", "quarantined"]
    delegation_revision: PositiveSigned64
    move_count: NonnegativeSigned64
    active_move_id: Correlation | None
    active_move_sequence: PositiveSigned64 | None
    success_trace_event_id: Correlation | None
    terminal_closure_event_id: Correlation | None
    known_attempt_count: NonnegativeSigned64
    known_unsuccessful_count: NonnegativeSigned64
    completed_with_tool_limitations: bool
    unresolved_tool_intent: FunctionToolUnresolvedIntentResponse | None
    turn_id: Correlation | None
    session_id: Correlation | None
    turn_state: TurnState | None
    turn_terminal_event_id: Correlation | None
    quarantined_resource: FunctionToolQuarantinedRunResponse | None
    moves: FunctionToolMovePageResponse
    receipts: FunctionToolReceiptItemsResponse


class FunctionToolRunInspectionResponse(StrictSchema):
    schema_id: Literal["agent.run.sequential.function_tool_inspection.v1"]
    schema_version: ExactOne
    classification: Classification
    reason_code: Identifier | None
    record: FunctionToolRunRecordResponse | None

    @model_validator(mode="after")
    def canonical_summary(self):
        if (self.record is None) != (self.classification in {"unavailable", "structural_invalid"}):
            raise ValueError("inspection_record_invalid")
        if self.record is not None:
            value = self.record
            if (
                value.known_unsuccessful_count > value.known_attempt_count
                or value.completed_with_tool_limitations
                != (self.classification == "completed" and value.known_unsuccessful_count > 0)
            ):
                raise ValueError("inspection_summary_invalid")
            if self.classification == "outcome_unknown" and (
                value.run_state != "running"
                or value.job_state != "running"
                or value.turn_state != "outcome_unknown"
                or value.unresolved_tool_intent is None
                or value.unresolved_tool_intent.dispatch_event_id is None
                or value.quarantined_resource is None
                or value.quarantined_resource.run_id != value.run_id
                or value.success_trace_event_id is not None
                or value.terminal_closure_event_id is not None
            ):
                raise ValueError("inspection_uncertainty_invalid")
        return self
