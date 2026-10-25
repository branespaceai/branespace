"""Strict routing receipts keep routing selection separate from execution."""

from typing import Literal

from pydantic import Field, model_validator

from branespace.surfaces.http.features.agents.agent_runs.sequential.schema_primitives import (
    CanonicalUuid,
    ExactOne,
    StrictSchema,
)
from branespace.surfaces.http.features.agents.sequential_presets.function_tool_schemas import (
    PresetId,
    PresetRevision,
)

from .function_tool_schemas import FunctionToolTurnSubmitRequest
from .schemas import AgentSessionTurnSubmissionResponse, ContextCompactionResponse


class RoutingTurnSubmitRequest(FunctionToolTurnSubmitRequest):
    preset_id: PresetId = Field(alias="router_profile_id")


class RoutingSelectedTarget(StrictSchema):
    alias: str = Field(min_length=1, max_length=64)
    family: Literal[
        "agent.run.composition_preset.model_only.v1",
        "agent.run.composition_preset.sequential_function_tools_trusted_host.v1",
        "agent.run.composition_preset.sequential_trusted_host.v5",
    ]
    preset_id: PresetId
    preset_revision: PresetRevision


class RoutingSubmissionResponse(StrictSchema):
    schema_id: Literal["conversation.routing_submission.v1"]
    schema_version: ExactOne
    attempt_id: CanonicalUuid
    session_id: CanonicalUuid
    router_profile_id: PresetId
    router_profile_revision: PresetRevision
    revision: int = Field(ge=1, le=12)
    state: Literal[
        "reserved",
        "classifying",
        "selected",
        "dispatching",
        "submitted",
        "failed",
        "outcome_unknown",
        "cancelled",
    ]
    reason_code: str | None = Field(default=None, max_length=96)
    selected_target: RoutingSelectedTarget | None
    router_invocation_id: CanonicalUuid | None
    classifier_invocation_id: CanonicalUuid | None
    context_compaction: ContextCompactionResponse | None = None
    submission: AgentSessionTurnSubmissionResponse | None

    @model_validator(mode="after")
    def consistent(self):
        if (self.state == "submitted") != (self.submission is not None):
            raise ValueError("Routing submission is inconsistent.")
        if self.state in {"selected", "dispatching", "submitted"} and self.selected_target is None:
            raise ValueError("Routing selection is missing.")
        if self.submission is not None and (
            self.submission.turn.session_id != self.session_id
            or self.submission.turn.selection.preset_id != self.selected_target.preset_id
            or self.submission.turn.selection.preset_revision
            != self.selected_target.preset_revision
        ):
            raise ValueError("Routing target differs from accepted execution.")
        return self
