from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PluginContractSourceErrorResult:
    manifest_path: str
    message: str


@dataclass(frozen=True)
class PluginContractSourceConflictResult:
    canonical_id: str
    manifest_paths: tuple[str, ...]


@dataclass(frozen=True)
class PluginContractDeclarationResult:
    kind: str
    contract_name: str
    plugin_id: str


@dataclass(frozen=True)
class PluginContractCatalogResult:
    source_roots: tuple[Path, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[PluginContractSourceErrorResult, ...]
    source_conflicts: tuple[PluginContractSourceConflictResult, ...]
    declared_count: int
    brane_type_count: int
    relation_type_count: int
    event_type_count: int
    projection_count: int
    stream_count: int
    declarations: tuple[PluginContractDeclarationResult, ...]
