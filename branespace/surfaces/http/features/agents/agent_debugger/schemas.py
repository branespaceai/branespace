"""Closed portable projections; captured content is untrusted display data."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from branespace.surfaces.http.features.agents.sequential_presets.function_tool_schemas import (
    OpaqueId,
    PresetId,
    PresetRevision,
)

Label = Annotated[str, Field(min_length=1, max_length=512)]
Timestamp = Annotated[str, Field(min_length=1, max_length=64)]
CaptureState = Literal["captured", "omitted", "not_captured"]


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    @field_validator("*", mode="after")
    @classmethod
    def scalar_text(cls, value):
        if isinstance(value, str):
            value.encode("utf-8")
        return value

    @field_validator("schema_version", mode="before", check_fields=False)
    @classmethod
    def exact_version(cls, value):
        if type(value) is not int:
            raise ValueError("Schema version must be an exact integer.")
        return value


class AgentDebuggerQuery(_Closed):
    expected_revision: PresetRevision


class AgentDebuggerCaptureRequest(AgentDebuggerQuery):
    enabled: bool


class AgentDebuggerDetail(_Closed):
    label: Label
    value: str = Field(max_length=4096)


class AgentDebuggerNode(_Closed):
    id: Label
    label: Label
    kind: str = Field(min_length=1, max_length=128)
    owner_plugin_id: Label | None
    source_revision: Label | None
    content_state: Literal["captured", "not_captured", "metadata"]
    content: str | None = Field(max_length=1_048_576)
    content_format: Literal["text", "json", "none"]
    details: list[AgentDebuggerDetail] = Field(max_length=64)

    @model_validator(mode="after")
    def content_is_consistent(self):
        if (self.content is None) != (self.content_format == "none"):
            raise ValueError("Content format and presence differ.")
        if self.content_state == "not_captured" and self.content is not None:
            raise ValueError("Uncaptured content is unavailable.")
        if self.content_state == "captured" and self.content is None:
            raise ValueError("Captured content is missing.")
        if self.content is not None and len(self.content.encode("utf-8")) > 1_048_576:
            raise ValueError("Captured node content exceeds its byte bound.")
        return self


class AgentDebuggerEdge(_Closed):
    source: Label
    target: Label
    label: Label


class AgentDebuggerGraph(_Closed):
    nodes: list[AgentDebuggerNode] = Field(max_length=512)
    edges: list[AgentDebuggerEdge] = Field(max_length=1024)

    @model_validator(mode="after")
    def exact_edges(self):
        ids = {node.id for node in self.nodes}
        if len(ids) != len(self.nodes):
            raise ValueError("Graph node identities repeat.")
        if any(edge.source not in ids or edge.target not in ids for edge in self.edges):
            raise ValueError("Graph edge endpoint is missing.")
        return self


class AgentDebuggerCapture(_Closed):
    enabled: bool
    enabled_until: Timestamp | None
    ttl_seconds: Literal[900]
    max_snapshot_bytes: Literal[1_048_576]
    max_total_bytes: Literal[16_777_216]
    max_snapshots: Literal[64]
    captured_requests: int = Field(ge=0, le=64)

    @model_validator(mode="after")
    def exact_enablement(self):
        if self.enabled != (self.enabled_until is not None):
            raise ValueError("Capture enablement expiry is inconsistent.")
        return self


class AgentDebuggerRound(_Closed):
    move_id: OpaqueId
    ordinal: int = Field(ge=1)
    created_at: Timestamp
    capture_state: CaptureState
    reason: str | None = Field(max_length=4096)


class AgentDebuggerRun(_Closed):
    run_id: OpaqueId
    job_id: OpaqueId
    session_id: OpaqueId | None
    turn_id: OpaqueId | None
    profile_revision: PresetRevision
    created_at: Timestamp
    rounds_limited: bool
    rounds: list[AgentDebuggerRound] = Field(max_length=256)


class AgentDebuggerProfile(_Closed):
    preset_id: PresetId
    revision: PresetRevision
    display_name: Label
    execution_profile: Label


class AgentDebuggerOverview(_Closed):
    schema_version: Literal[1]
    profile: AgentDebuggerProfile
    capture: AgentDebuggerCapture
    configured_graph: AgentDebuggerGraph
    history_limit: Literal[20]
    runs: list[AgentDebuggerRun] = Field(max_length=20)


class AgentDebuggerRequest(_Closed):
    schema_version: Literal[1]
    preset_id: PresetId
    profile_revision: PresetRevision
    run_id: OpaqueId
    job_id: OpaqueId
    session_id: OpaqueId | None
    turn_id: OpaqueId | None
    move_id: OpaqueId
    ordinal: int = Field(ge=1)
    prepared_at: Timestamp | None
    expires_at: Timestamp | None
    capture_state: CaptureState
    reason: str | None = Field(max_length=4096)
    graph: AgentDebuggerGraph


class AgentDebuggerCaptureResult(_Closed):
    schema_version: Literal[1]
    preset_id: PresetId
    profile_revision: PresetRevision
    capture: AgentDebuggerCapture
