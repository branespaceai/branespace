from __future__ import annotations

from dataclasses import dataclass, field

AGENT_RUN_COMPOSITION_PRESET_AVAILABLE = "available"
AGENT_RUN_COMPOSITION_PRESET_UNAVAILABLE = "unavailable"
AGENT_RUN_COMPOSITION_PRESET_INDETERMINATE = "indeterminate"


@dataclass(frozen=True, slots=True)
class AgentRunCompositionPresetResult:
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
    revision: str
    status: str
    created_at: str
    updated_at: str
    deleted_at: str | None


@dataclass(frozen=True, slots=True)
class AgentRunCompositionPresetMutationResult:
    preset: AgentRunCompositionPresetResult
    changed: bool


@dataclass(frozen=True, slots=True)
class AgentRunCompositionPresetDefaultResult:
    preset_id: str
    preset_revision: str
    set_at: str


@dataclass(frozen=True, slots=True)
class AgentRunCompositionPresetDefaultMutationResult:
    default: AgentRunCompositionPresetDefaultResult | None
    changed: bool


@dataclass(frozen=True, slots=True)
class AgentRunCompositionPresetListResult:
    family: str
    execution_profile: str
    limit: int
    returned_count: int
    next_after_preset_id: str | None
    default: AgentRunCompositionPresetDefaultResult | None
    presets: tuple[AgentRunCompositionPresetResult, ...]


@dataclass(frozen=True, slots=True)
class AgentRunCompositionPresetAvailabilityResult:
    state: str
    reason: str | None
    supports_image_input: bool | None = None

    def __post_init__(self) -> None:
        if self.state not in {
            AGENT_RUN_COMPOSITION_PRESET_AVAILABLE,
            AGENT_RUN_COMPOSITION_PRESET_UNAVAILABLE,
            AGENT_RUN_COMPOSITION_PRESET_INDETERMINATE,
        }:
            raise ValueError("composition preset availability state is invalid.")
        if self.state == AGENT_RUN_COMPOSITION_PRESET_AVAILABLE:
            if self.reason is not None:
                raise ValueError("available composition preset must not have a reason.")
            return
        if (
            not isinstance(self.reason, str)
            or not self.reason
            or self.reason != self.reason.strip()
            or len(self.reason.encode("utf-8")) > 160
        ):
            raise ValueError("unavailable composition preset requires a bounded reason.")
