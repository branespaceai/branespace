from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
)

SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_AVAILABLE = "available"
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_UNAVAILABLE = "unavailable"
SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_INDETERMINATE = "indeterminate"


@dataclass(frozen=True, slots=True)
class SequentialAgentRunCompositionPresetResult:
    family: str
    execution_profile: str
    preset_id: str
    display_name: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str
    compaction_provider_id: str | None = field(default=None, kw_only=True)
    compaction_provider_plugin_id: str | None = field(default=None, kw_only=True)
    memory_mode: str
    memory_plugin_id: str | None
    memory_recall_provider_id: str | None
    memory_observe_provider_id: str | None
    memory_scope_id: str | None
    computer_resource_reference: str
    revision: str
    status: str
    created_at: str
    updated_at: str
    deleted_at: str | None


@dataclass(frozen=True, slots=True)
class SequentialAgentRunCompositionPresetResultV2(SequentialAgentRunCompositionPresetResult):
    image_generation_provider_id: str | None
    image_generation_provider_plugin_id: str | None
    image_generation_model_id: str | None
    web_search_provider_id: str | None
    web_search_provider_plugin_id: str | None
    web_search_model_id: str | None


@dataclass(frozen=True, slots=True)
class SequentialAgentRunCompositionPresetResultV5:
    family: str
    execution_profile: str
    preset_id: str
    display_name: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str
    compaction_provider_id: str | None = field(default=None, kw_only=True)
    compaction_provider_plugin_id: str | None = field(default=None, kw_only=True)
    memory_mode: str
    memory_plugin_id: str | None
    memory_recall_provider_id: str | None
    memory_observe_provider_id: str | None
    memory_scope_id: str | None
    computer_selection_id: str
    image_generation_provider_id: str | None
    image_generation_provider_plugin_id: str | None
    image_generation_model_id: str | None
    web_search_provider_id: str | None
    web_search_provider_plugin_id: str | None
    web_search_model_id: str | None
    revision: str
    status: str
    created_at: str
    updated_at: str
    deleted_at: str | None


@dataclass(frozen=True, slots=True)
class SequentialAgentRunFunctionToolPresetResult(SequentialAgentRunCompositionPresetResultV5):
    function_tool_bindings: tuple[Mapping[str, Any], ...]
    function_tool_binding_set_digest: str


@dataclass(frozen=True, slots=True)
class SequentialAgentRunFunctionToolPresetListResult:
    presets: tuple[SequentialAgentRunFunctionToolPresetResult, ...]
    limit: int
    returned_count: int
    next_after_preset_id: str | None


SequentialAgentRunCompositionPresetAnyResult = (
    SequentialAgentRunCompositionPresetResult
    | SequentialAgentRunCompositionPresetResultV2
    | SequentialAgentRunCompositionPresetResultV5
    | SequentialAgentRunFunctionToolPresetResult
)


@dataclass(frozen=True, slots=True)
class SequentialAgentRunCompositionPresetMutationResult:
    preset: SequentialAgentRunCompositionPresetAnyResult
    changed: bool


@dataclass(frozen=True, slots=True)
class SequentialAgentRunCompositionPresetDefaultResult:
    preset_id: str
    preset_revision: str
    set_at: str


@dataclass(frozen=True, slots=True)
class SequentialAgentRunCompositionPresetDefaultMutationResult:
    default: SequentialAgentRunCompositionPresetDefaultResult | None
    changed: bool


@dataclass(frozen=True, slots=True)
class SequentialAgentRunCompositionPresetListResult:
    family: str
    execution_profile: str
    limit: int
    returned_count: int
    next_after_preset_id: str | None
    default: SequentialAgentRunCompositionPresetDefaultResult | None
    presets: tuple[SequentialAgentRunCompositionPresetAnyResult, ...]


@dataclass(frozen=True, slots=True)
class SequentialAgentRunCompositionPresetAvailabilityResult:
    state: str
    reason: str | None
    supports_image_input: bool | None = None

    def __post_init__(self) -> None:
        if self.state not in {
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_AVAILABLE,
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_UNAVAILABLE,
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_INDETERMINATE,
        }:
            raise ValueError("sequential composition preset availability is invalid.")
        if self.state == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_AVAILABLE:
            if self.reason is not None:
                raise ValueError("available sequential preset must not have a reason.")
            return
        if (
            not isinstance(self.reason, str)
            or not self.reason
            or self.reason != self.reason.strip()
            or len(self.reason.encode("utf-8")) > 160
        ):
            raise ValueError("unavailable sequential preset requires a bounded reason.")


class FunctionToolAuthorityUnavailable(RuntimeError):
    """Content-free failed preparation or command, never a tool settlement."""


class FunctionToolAuthorityToolsChanged(FunctionToolAuthorityUnavailable):
    """The saved catalog lineage requires Profile review, not another grant."""


class FunctionToolAuthorityCatalogExpired(FunctionToolAuthorityUnavailable):
    """The saved tool catalog needs an explicit refresh before grant review."""


class FunctionToolAuthorityConflict(FunctionToolAuthorityUnavailable):
    """An exact requirement, revision, or idempotency coordinate changed."""


class FunctionToolAuthorityOutcomeUnknown(FunctionToolAuthorityUnavailable):
    """The local grant transaction could not be acknowledged; inspect before retrying."""


@dataclass(frozen=True, slots=True)
class FunctionToolGrantRequirement:
    requirement_id: str
    role: str
    grant: ScopedPermissionGrant
    grant_status: str
    grant_revision: int | None
    tool_binding_id: str | None
    destination: str
    effect_class: str
    data_egress_class: str
    operation_approval_class: str | None
    # Exact grants are shared authority, including with other saved Profiles.
    # This is deliberately not a claim that revocation affects only this row.
    revocation_scope: str = "all_exact_grant_dependents"
    authentication_class: str | None = None


@dataclass(frozen=True, slots=True)
class FunctionToolGrantInspection:
    grant_requirements_snapshot_id: str
    preset_id: str
    preset_revision: str
    binding_digest: str
    requirements: tuple[FunctionToolGrantRequirement, ...]
    expires_in_seconds: int
    compaction_configuration_revision: str | None = None


@dataclass(frozen=True, slots=True)
class FunctionToolAuthorityMutationResult:
    preset_id: str
    preset_revision: str
    operation: str
    duplicate: bool
    grant_states: tuple[
        tuple[ScopedPermissionGrant, ScopedPermissionGrantRecord | None, int | None], ...
    ] = ()
