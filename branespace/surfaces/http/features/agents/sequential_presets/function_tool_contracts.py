"""Public, non-authorizing projections for the additive function-tool family."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from .contracts import SequentialAgentRunCompositionPresetProjection

if TYPE_CHECKING:
    from .function_tool_grant_contracts import (
        FunctionToolAccessStatusProjection,
        FunctionToolGrantMutationProjection,
        FunctionToolGrantReviewProjection,
    )


@dataclass(frozen=True, slots=True)
class FunctionToolAgentChoiceProjection:
    provider_id: str
    provider_plugin_id: str


@dataclass(frozen=True, slots=True)
class FunctionToolModelChoiceProjection(FunctionToolAgentChoiceProjection):
    model_id: str
    provider_class: str
    data_egress_class: str


@dataclass(frozen=True, slots=True)
class FunctionToolComputerChoiceProjection:
    resource_reference: str
    computer_selection_id: str
    display_label: str
    target_kind: str
    trust_class: str
    containment: str


@dataclass(frozen=True, slots=True)
class FunctionToolCompositionChoicesProjection:
    execution_profile: str
    host_generation_id: str
    agent_options: tuple[FunctionToolAgentChoiceProjection, ...]
    model_options: tuple[FunctionToolModelChoiceProjection, ...]
    computer_options: tuple[FunctionToolComputerChoiceProjection, ...]


@dataclass(frozen=True, slots=True)
class FunctionToolOptionProjection:
    binding_id: str
    source_class: str
    source_id: str
    public_name: str
    public_description: str
    risk_class: str
    effect_class: str
    data_egress_class: str
    provider_id: str
    projection_id: str | None
    remote_tool_id: str | None
    catalog_operation_id: str | None
    connection_id: str | None
    selection_key: str
    review_digest: str
    tool_scope_digest: str
    gateway_renewal_digest: str | None = field(default=None, kw_only=True)


@dataclass(frozen=True, slots=True)
class FunctionToolOptionsProjection:
    schema_id: str
    tool_options_snapshot_id: str
    model_provider_id: str
    model_id: str
    model_contract_id: str
    model_scope_digest: str
    preset_id: str | None
    preset_revision: str | None
    options: tuple[FunctionToolOptionProjection, ...]
    expires_in_seconds: int


@dataclass(frozen=True, slots=True)
class FunctionToolSelectionProjection(FunctionToolOptionProjection):
    ordinal: int


@dataclass(frozen=True, slots=True, kw_only=True)
class FunctionToolPresetProjection(SequentialAgentRunCompositionPresetProjection):
    function_tool_bindings: tuple[FunctionToolSelectionProjection, ...]
    function_tool_binding_set_digest: str


@dataclass(frozen=True, slots=True)
class FunctionToolPresetMutationProjection:
    preset: FunctionToolPresetProjection
    changed: bool


@dataclass(frozen=True, slots=True)
class FunctionToolPresetListProjection:
    presets: tuple[FunctionToolPresetProjection, ...]
    limit: int
    returned_count: int
    next_after_preset_id: str | None


@dataclass(frozen=True, slots=True)
class FunctionToolGrantKeyProjection:
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    authority_scope_schema_id: str
    authority_scope_digest: str


@dataclass(frozen=True, slots=True)
class FunctionToolDependentSelectionProjection:
    binding_id: str
    public_name: str


@dataclass(frozen=True, slots=True)
class FunctionToolDependentProfileProjection:
    preset_id: str
    preset_revision: str
    display_name: str
    selections: tuple[FunctionToolDependentSelectionProjection, ...]


@dataclass(frozen=True, slots=True)
class FunctionToolLeafDependentsProjection:
    preset_id: str
    preset_revision: str
    preset_status: str
    tool_binding_id: str
    grant: FunctionToolGrantKeyProjection
    profiles: tuple[FunctionToolDependentProfileProjection, ...]
    limit: int
    examined_profile_count: int
    next_after_preset_id: str | None
    coverage: str
    other_paths_may_depend: bool


class FunctionToolPresetEndpoint(Protocol):
    def inspect_access_status(self, **query) -> FunctionToolAccessStatusProjection: ...

    def inspect_grant_requirements(self, **query) -> FunctionToolGrantReviewProjection: ...

    def authorize_grant_requirements(self, **command) -> FunctionToolGrantMutationProjection: ...

    def revoke_grant_requirement(self, **command) -> FunctionToolGrantMutationProjection: ...

    def leaf_dependents(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        tool_binding_id: str,
        limit: int,
        after_preset_id: str | None,
    ) -> FunctionToolLeafDependentsProjection: ...

    def composition_choices(
        self, *, execution_profile: str
    ) -> FunctionToolCompositionChoicesProjection: ...

    def tool_options(
        self,
        *,
        model_provider_id: str,
        model_id: str,
        execution_profile: str,
        preset_id: str | None,
        preset_revision: str | None,
        remote_catalog_operation_ids: list[str],
        purpose: str = "selection",
    ) -> FunctionToolOptionsProjection: ...

    def list_presets(
        self,
        *,
        limit: int,
        after_preset_id: str | None,
    ) -> FunctionToolPresetListProjection: ...

    def get_preset(self, *, preset_id: str) -> FunctionToolPresetProjection: ...

    def create_preset(
        self,
        *,
        document: Mapping[str, object],
        tool_options_snapshot_id: str,
        tool_binding_ids: Sequence[str],
    ) -> FunctionToolPresetMutationProjection: ...

    def replace_preset(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        document: Mapping[str, object],
        tool_options_snapshot_id: str,
        tool_binding_ids: Sequence[str],
    ) -> FunctionToolPresetMutationProjection: ...

    def delete_preset(
        self,
        *,
        preset_id: str,
        expected_revision: str,
    ) -> FunctionToolPresetMutationProjection: ...
