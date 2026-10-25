"""ADR-171's closed, independently revisioned routing configuration family."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass

from branespace.kernel.domain.agents.routing.contract import validate_profile_routing_alias

from .composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
    AgentRunCompositionPresetStatus,
    validate_preset_id,
    validate_preset_revision,
    validate_timestamp,
)
from .sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
)

ROUTING_PROFILE_FAMILY = "profile.routing.preset.v1"
ROUTING_PROFILE_EVENT_SOURCE = "kernel.profile.routing_presets"
ROUTING_PROFILE_EVENT_PREFIX = "kernel.profile.routing_preset."
ROUTING_PROFILE_CANDIDATE_FAMILIES = frozenset(
    {
        AGENT_RUN_COMPOSITION_PRESET_FAMILY,
        SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
    }
)


def _text(value, maximum, *, empty=False, unpadded=True):
    if (
        type(value) is not str
        or (unpadded and value != value.strip())
        or (not empty and not value)
        or len(value.encode("utf-8")) > maximum
    ):
        raise ValueError("Invalid routing Profile text.")
    return value


def _digest(value):
    if type(value) is not str or re.fullmatch(r"sha256:[0-9a-f]{64}", value) is None:
        raise ValueError("Invalid routing Profile digest.")
    return value


@dataclass(frozen=True, slots=True)
class RoutingProfileCandidate:
    alias: str
    family: str
    preset_id: str
    preset_revision: str
    description: str

    def __post_init__(self):
        validate_profile_routing_alias(self.alias)
        if self.family not in ROUTING_PROFILE_CANDIDATE_FAMILIES:
            raise ValueError("Routing destination family is unsupported.")
        validate_preset_id(self.preset_id)
        validate_preset_revision(self.preset_revision)
        _text(self.description, 4096, empty=True, unpadded=False)


@dataclass(frozen=True, slots=True)
class RoutingProfileDocument:
    display_name: str
    router_provider_id: str
    router_plugin_id: str
    router_manifest_digest: str
    router_runtime_artifact_revision: str
    router_settings_revision: str | None
    candidates: tuple[RoutingProfileCandidate, ...]
    fallback_alias: str | None
    compaction_provider_id: str | None = None
    compaction_provider_plugin_id: str | None = None
    context_strategy: str = "compact"
    recent_context_tokens: int = 20_000
    preparation_timeout_seconds: int = 300

    def __post_init__(self):
        _text(self.display_name, 128)
        from branespace.kernel.domain.model_context.compaction import validate_compaction_selection

        validate_compaction_selection(
            self.compaction_provider_id, self.compaction_provider_plugin_id
        )
        if self.context_strategy not in {"compact", "recent"}:
            raise ValueError("Invalid router context strategy.")
        if type(self.recent_context_tokens) is not int or self.recent_context_tokens < 1:
            raise ValueError("Invalid recent context token budget.")
        if (
            type(self.preparation_timeout_seconds) is not int
            or not 1 <= self.preparation_timeout_seconds <= 3600
        ):
            raise ValueError("Invalid routing preparation timeout.")
        _text(self.router_provider_id, 255)
        _text(self.router_plugin_id, 255)
        _digest(self.router_manifest_digest)
        _text(self.router_runtime_artifact_revision, 255)
        if self.router_settings_revision is not None:
            _text(self.router_settings_revision, 255)
        if (
            type(self.candidates) is not tuple
            or not 1 <= len(self.candidates) <= 32
            or any(type(item) is not RoutingProfileCandidate for item in self.candidates)
            or len({item.alias for item in self.candidates}) != len(self.candidates)
        ):
            raise ValueError("Routing candidates must be unique and bounded.")
        if self.fallback_alias is not None and self.fallback_alias not in {
            item.alias for item in self.candidates
        }:
            raise ValueError("Routing fallback must select an exact candidate.")

    @property
    def payload(self):
        return asdict(self) | {"candidates": [asdict(item) for item in self.candidates]}

    @classmethod
    def from_payload(cls, value):
        if not isinstance(value, Mapping) or set(value) != set(cls.__dataclass_fields__):
            raise ValueError("Routing Profile document is not closed.")
        items = value["candidates"]
        if not isinstance(items, (tuple, list)):
            raise ValueError("Routing candidates are invalid.")
        return cls(
            **(dict(value) | {"candidates": tuple(RoutingProfileCandidate(**v) for v in items)})
        )


@dataclass(frozen=True, slots=True)
class RoutingProfileRecord:
    profile_id: str
    document: RoutingProfileDocument
    revision: str
    status: AgentRunCompositionPresetStatus
    created_at: str
    updated_at: str
    deleted_at: str | None = None

    def __post_init__(self):
        validate_preset_id(self.profile_id)
        validate_preset_revision(self.revision)
        if type(self.document) is not RoutingProfileDocument:
            raise ValueError("Routing Profile document is invalid.")
        object.__setattr__(self, "status", AgentRunCompositionPresetStatus(self.status))
        validate_timestamp(self.created_at)
        validate_timestamp(self.updated_at)
        if self.updated_at < self.created_at:
            raise ValueError("Routing Profile timestamp regressed.")
        if self.status is AgentRunCompositionPresetStatus.DELETED:
            if self.deleted_at != self.updated_at:
                raise ValueError("Routing Profile deletion is inconsistent.")
        elif self.deleted_at is not None:
            raise ValueError("Active routing Profile cannot have a deletion timestamp.")

    @property
    def payload(self):
        return asdict(self) | {"status": self.status.value, "document": self.document.payload}

    @classmethod
    def from_payload(cls, value):
        if not isinstance(value, Mapping) or set(value) != set(cls.__dataclass_fields__):
            raise ValueError("Routing Profile record is not closed.")
        return cls(
            **(dict(value) | {"document": RoutingProfileDocument.from_payload(value["document"])})
        )
