from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class PluginContractSourceErrorProjection:
    manifest_path: str
    message: str


@dataclass(frozen=True)
class PluginContractSourceConflictProjection:
    canonical_id: str
    manifest_paths: tuple[str, ...]


@dataclass(frozen=True)
class PluginContractDeclarationProjection:
    kind: str
    contract_name: str
    plugin_id: str


@dataclass(frozen=True)
class PluginContractCatalogProjection:
    source_roots: tuple[str, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[PluginContractSourceErrorProjection, ...]
    source_conflicts: tuple[PluginContractSourceConflictProjection, ...]
    declared_count: int
    brane_type_count: int
    relation_type_count: int
    event_type_count: int
    projection_count: int
    stream_count: int
    declarations: tuple[PluginContractDeclarationProjection, ...]


class PluginContractCatalogReader(Protocol):
    def list_plugin_contracts(self) -> PluginContractCatalogProjection: ...
