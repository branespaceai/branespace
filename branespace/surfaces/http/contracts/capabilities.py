from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class CapabilitySourceErrorProjection:
    manifest_path: str
    message: str


@dataclass(frozen=True)
class CapabilitySourceConflictProjection:
    canonical_id: str
    manifest_paths: tuple[str, ...]


@dataclass(frozen=True)
class CapabilityDeclarationProjection:
    capability_name: str
    plugin_id: str
    direction: str
    risk_class: str | None


@dataclass(frozen=True)
class CapabilityCatalogProjection:
    source_roots: tuple[str, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[CapabilitySourceErrorProjection, ...]
    source_conflicts: tuple[CapabilitySourceConflictProjection, ...]
    declared_count: int
    provided_count: int
    required_count: int
    active_provider_count: int
    declarations: tuple[CapabilityDeclarationProjection, ...]


class CapabilityCatalogReader(Protocol):
    def list_capabilities(self) -> CapabilityCatalogProjection: ...
