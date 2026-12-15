"""Closed additive schemas; legacy request/response unions are unchanged."""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .function_tool_contracts import (
    FunctionToolCompositionChoicesProjection,
    FunctionToolLeafDependentsProjection,
    FunctionToolPresetListProjection,
    FunctionToolPresetMutationProjection,
    FunctionToolPresetProjection,
)
from .schemas import (
    SequentialAgentRunCompositionPresetDocumentRequest,
    SequentialAgentRunCompositionPresetResponseV5,
)

OpaqueId = Annotated[
    str, Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
]
PresetId = Annotated[str, Field(pattern=r"^preset_[0-9a-f]{32}$")]
PresetRevision = Annotated[str, Field(pattern=r"^rev_[0-9a-f]{32}$")]
Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
FunctionToolExecutionProfile = Literal[
    "agent.run.sequential.conversation_function_tools_trusted_host.v1",
    "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1",
    "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2",
    "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3",
    "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4",
]


class FunctionToolCompositionChoicesQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    execution_profile: FunctionToolExecutionProfile


class FunctionToolAgentChoiceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    provider_id: str = Field(min_length=1, max_length=255)
    provider_plugin_id: str = Field(min_length=1, max_length=255)


class FunctionToolModelChoiceResponse(FunctionToolAgentChoiceResponse):
    model_id: str = Field(min_length=1, max_length=255)
    provider_class: str = Field(min_length=1, max_length=255)
    data_egress_class: str = Field(min_length=1, max_length=255)


class FunctionToolComputerChoiceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    resource_reference: OpaqueId
    computer_selection_id: Digest
    display_label: str = Field(min_length=1, max_length=255)
    target_kind: str = Field(min_length=1, max_length=255)
    trust_class: str = Field(min_length=1, max_length=255)
    containment: str = Field(min_length=1, max_length=255)


class FunctionToolCompositionChoicesResponse(FunctionToolCompositionChoicesQuery):
    host_generation_id: OpaqueId
    agent_options: list[FunctionToolAgentChoiceResponse] = Field(max_length=256)
    model_options: list[FunctionToolModelChoiceResponse] = Field(max_length=256)
    computer_options: list[FunctionToolComputerChoiceResponse] = Field(max_length=256)

    @model_validator(mode="after")
    def ordered_unique_choices(self):
        for identities in (
            [item.provider_id for item in self.agent_options],
            [(item.provider_id, item.model_id) for item in self.model_options],
            [item.computer_selection_id for item in self.computer_options],
        ):
            if identities != sorted(set(identities)):
                raise ValueError("Choices must be sorted and unique.")
        refs = [item.resource_reference for item in self.computer_options]
        if len(refs) != len(set(refs)):
            raise ValueError("Computer references must be unique.")
        return self

    @classmethod
    def from_projection(cls, projection: FunctionToolCompositionChoicesProjection):
        values = asdict(projection)
        for name in ("agent_options", "model_options", "computer_options"):
            values[name] = list(values[name])
        return cls.model_validate(values)


class FunctionToolLeafDependentsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_revision: PresetRevision
    tool_binding_id: OpaqueId
    limit: int = Field(default=50, ge=1, le=100)
    after_preset_id: PresetId | None = None


class FunctionToolGrantKeyResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    caller_plugin_id: str = Field(min_length=1, max_length=255)
    capability_name: Literal["mcp.tool.invoke"]
    risk_class: Literal["critical"]
    authority_scope_schema_id: Literal["mcp.tool.invoke.authority_scope.v1"]
    authority_scope_digest: Digest


class FunctionToolDependentSelectionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    binding_id: OpaqueId
    public_name: str = Field(min_length=1, max_length=128)


class FunctionToolDependentProfileResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    preset_id: PresetId
    preset_revision: PresetRevision
    display_name: str = Field(min_length=1, max_length=255)
    selections: list[FunctionToolDependentSelectionResponse] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def unique_bindings(self):
        values = [item.binding_id for item in self.selections]
        if len(values) != len(set(values)):
            raise ValueError("Dependent bindings must be unique.")
        return self


class FunctionToolLeafDependentsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    preset_id: PresetId
    preset_revision: PresetRevision
    preset_status: Literal["active", "deleted"]
    tool_binding_id: OpaqueId
    grant: FunctionToolGrantKeyResponse
    profiles: list[FunctionToolDependentProfileResponse] = Field(max_length=100)
    limit: int = Field(ge=1, le=100)
    examined_profile_count: int = Field(ge=0, le=100)
    next_after_preset_id: PresetId | None
    coverage: Literal["active_saved_function_tool_profiles"]
    other_paths_may_depend: Literal[True]

    @model_validator(mode="after")
    def bounded_page(self):
        ids = [item.preset_id for item in self.profiles]
        if ids != sorted(set(ids)) or not len(ids) <= self.examined_profile_count <= self.limit:
            raise ValueError("Dependency page is inconsistent.")
        if self.next_after_preset_id is not None and (
            self.examined_profile_count != self.limit
            or any(identity > self.next_after_preset_id for identity in ids)
        ):
            raise ValueError("Dependency continuation is inconsistent.")
        return self

    @classmethod
    def from_projection(cls, projection: FunctionToolLeafDependentsProjection):
        values = asdict(projection)
        values["profiles"] = [
            dict(item, selections=list(item["selections"])) for item in values["profiles"]
        ]
        return cls.model_validate(values)


class FunctionToolPresetCreateRequest(SequentialAgentRunCompositionPresetDocumentRequest):
    execution_profile: FunctionToolExecutionProfile
    tool_options_snapshot_id: OpaqueId
    tool_binding_ids: list[OpaqueId] = Field(max_length=32)

    @model_validator(mode="after")
    def unique_selection(self):
        if len(set(self.tool_binding_ids)) != len(self.tool_binding_ids):
            raise ValueError("Tool selection contains duplicate binding IDs.")
        return self

    def command_values(self) -> dict[str, object]:
        values = self.model_dump()
        selected = {
            name: values.pop(name) for name in ("tool_options_snapshot_id", "tool_binding_ids")
        }
        if "expected_revision" in values:
            selected["expected_revision"] = values.pop("expected_revision")
        return {"document": values, **selected}


class FunctionToolPresetReplaceRequest(FunctionToolPresetCreateRequest):
    expected_revision: PresetRevision


class FunctionToolOptionsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    purpose: Literal["selection", "preview"] = "selection"
    model_provider_id: str = Field(min_length=1, max_length=255)
    model_id: str = Field(min_length=1, max_length=255)
    execution_profile: FunctionToolExecutionProfile
    preset_id: PresetId | None = None
    preset_revision: PresetRevision | None = None
    remote_catalog_operation_ids: list[OpaqueId] = Field(default_factory=list, max_length=16)

    @model_validator(mode="after")
    def paired_preset(self):
        if (self.preset_id is None) != (self.preset_revision is None):
            raise ValueError("Preset identity and revision must be supplied together.")
        if any(value != value.strip() for value in (self.model_provider_id, self.model_id)):
            raise ValueError("Model selection must not be padded.")
        if len(set(self.remote_catalog_operation_ids)) != len(self.remote_catalog_operation_ids):
            raise ValueError("Catalog selection contains duplicate operation IDs.")
        return self


class FunctionToolOptionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    binding_id: OpaqueId
    selection_key: Digest
    review_digest: Digest
    tool_scope_digest: Digest
    gateway_renewal_digest: Digest | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    source_class: Literal["typed_capability", "remote_mcp"]
    source_id: str
    public_name: str
    public_description: str
    provider_id: str = Field(min_length=1, max_length=255)
    projection_id: str | None = Field(min_length=1, max_length=255)
    remote_tool_id: str | None = Field(min_length=1, max_length=255)
    catalog_operation_id: OpaqueId | None
    connection_id: Annotated[str, Field(pattern=r"^conn_[0-9a-f]{32}$")] | None
    risk_class: Literal["low", "medium", "high", "critical"]
    effect_class: Literal[
        "read_only", "idempotent_write", "non_idempotent_write", "unclassified_external"
    ]
    data_egress_class: Literal[
        "none",
        "external_provider",
        "delegated",
        "local_process",
        "local_network",
        "user_owned_remote",
    ]

    @model_validator(mode="after")
    def exact_source_coordinates(self):
        typed = self.source_class == "typed_capability"
        if (self.projection_id is not None) != typed or (self.remote_tool_id is None) != typed:
            raise ValueError("Tool source identity is inconsistent.")
        if typed and (
            self.catalog_operation_id is not None or self.gateway_renewal_digest is not None
        ):
            raise ValueError("Typed tools have no remote catalog or gateway.")
        if (
            typed
            and self.connection_id is not None
            and self.data_egress_class != "external_provider"
        ):
            raise ValueError("A connected typed tool must disclose its external provider egress.")
        return self

    @model_validator(mode="after")
    def catalog_origin(self):
        if self.source_class == "remote_mcp" and (
            (self.catalog_operation_id is None) != (self.connection_id is None)
        ):
            raise ValueError("Catalog origin must be paired.")
        return self


class FunctionToolOptionsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_id: Literal["agent.tool.options_snapshot.v1"]
    tool_options_snapshot_id: OpaqueId
    model_provider_id: str
    model_id: str
    model_scope_digest: Digest
    model_contract_id: Literal[
        "model.infer.tools.v1",
        "model.infer.contextual_tools.v1",
        "model.infer.contextual_tools.v2",
        "model.infer.contextual_tools.v3",
        "model.infer.contextual_tools.v4",
    ]
    preset_id: PresetId | None
    preset_revision: PresetRevision | None
    options: list[FunctionToolOptionResponse] = Field(max_length=256)
    expires_in_seconds: int = Field(ge=0, le=60)

    @model_validator(mode="after")
    def current_remote_origins(self):
        if any(
            item.source_class == "remote_mcp" and item.catalog_operation_id is None
            for item in self.options
        ):
            raise ValueError("Remote options require exact catalog origins.")
        return self


class FunctionToolSelectionResponse(FunctionToolOptionResponse):
    ordinal: int = Field(ge=1, le=32)

    @model_validator(mode="after")
    def catalog_origin(self):
        # Override the live-options pair: a saved historical connection is an
        # inspectable target, while a live catalog operation is never restored.
        if self.catalog_operation_id is not None:
            raise ValueError("Saved intent does not project live catalog custody.")
        return self


class FunctionToolPresetResponse(SequentialAgentRunCompositionPresetResponseV5):
    model_config = ConfigDict(extra="forbid", strict=True)
    family: Literal["agent.run.composition_preset.sequential_function_tools_trusted_host.v1"]
    execution_profile: FunctionToolExecutionProfile
    function_tool_bindings: list[FunctionToolSelectionResponse] = Field(max_length=32)
    function_tool_binding_set_digest: Digest

    @classmethod
    def from_projection(cls, projection: FunctionToolPresetProjection):
        values = asdict(projection)
        values.pop("computer_resource_reference")
        values["function_tool_bindings"] = list(values["function_tool_bindings"])
        return cls.model_validate(values)


class FunctionToolPresetMutationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    preset: FunctionToolPresetResponse
    changed: bool

    @classmethod
    def from_projection(cls, projection: FunctionToolPresetMutationProjection):
        return cls(
            preset=FunctionToolPresetResponse.from_projection(projection.preset),
            changed=projection.changed,
        )


class FunctionToolPresetListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    presets: list[FunctionToolPresetResponse] = Field(max_length=100)
    limit: int = Field(ge=1, le=100)
    returned_count: int = Field(ge=0, le=100)
    next_after_preset_id: PresetId | None

    @classmethod
    def from_projection(cls, projection: FunctionToolPresetListProjection):
        return cls(
            presets=[
                FunctionToolPresetResponse.from_projection(preset) for preset in projection.presets
            ],
            limit=projection.limit,
            returned_count=projection.returned_count,
            next_after_preset_id=projection.next_after_preset_id,
        )
