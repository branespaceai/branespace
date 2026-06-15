from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class CapabilitySourceErrorResult:
    manifest_path: str
    message: str


@dataclass(frozen=True)
class CapabilitySourceConflictResult:
    canonical_id: str
    manifest_paths: tuple[str, ...]


@dataclass(frozen=True)
class CapabilityDeclarationResult:
    capability_name: str
    plugin_id: str
    direction: str
    risk_class: str | None


@dataclass(frozen=True)
class CapabilityCatalogResult:
    source_roots: tuple[Path, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[CapabilitySourceErrorResult, ...]
    source_conflicts: tuple[CapabilitySourceConflictResult, ...]
    declared_count: int
    provided_count: int
    required_count: int
    active_provider_count: int
    declarations: tuple[CapabilityDeclarationResult, ...]
