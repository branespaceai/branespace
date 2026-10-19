"""Immutable inert metadata captured when one executable generation is loaded.

The canonical event cursor detects later explicit lifecycle publications. Source
DTOs are materialized as detached values for cold preparation; hot currentness
uses only the exact immutable release tuples, never a caller-visible DTO graph.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangeCursor,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.extensions.runtime_storage import PluginRuntimeStorageProvider
from branespace.kernel.ports.memory.native_vector_layouts import MemoryNativeVectorLayoutProvisioner
from branespace.kernel.ports.substrate.native_stats import NativeStatsRepository
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_payload
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ActivationManifestCandidate,
)
from branespace.kernel.services.extensions.plugins.source_catalog import (
    SourceManifestConflict,
    SourceManifestError,
    SourcePluginDiscovery,
    SourcePluginRecord,
)

# id, manifest digest, artifact revision, required capabilities, Python, pinned
type PublishedPluginRelease = tuple[str, str, str | None, tuple[str, ...], bool, bool]
type PublishedActivationCandidate = tuple[str, str, str | None, str | None, tuple[str, ...]]


@dataclass(frozen=True, slots=True, repr=False)
class RuntimePublicationMetadata:
    cursor: ProfilePreparationChangeCursor
    home: Path
    storage_provider: PluginRuntimeStorageProvider
    source_records: tuple[tuple[str, str, str], ...]
    source_errors: tuple[tuple[str, str, str], ...]
    source_conflicts: tuple[tuple[str, tuple[str, ...]], ...]
    releases: tuple[PublishedPluginRelease, ...]
    activation_namespace: tuple[tuple[str, str, str | None], ...]
    activation_candidates: tuple[PublishedActivationCandidate, ...]
    history: CoreHistoryAdmission | None = None
    native_stats_repository: NativeStatsRepository | None = field(default=None, compare=False)
    memory_native_vector_layouts: MemoryNativeVectorLayoutProvisioner | None = field(
        default=None, compare=False
    )

    def source_discovery(self) -> SourcePluginDiscovery:
        return SourcePluginDiscovery(
            records=tuple(
                SourcePluginRecord(
                    root, path, PluginManifest.from_source_mapping(json.loads(value))
                )
                for root, path, value in self.source_records
            ),
            errors=tuple(SourceManifestError(*values) for values in self.source_errors),
            conflicts=tuple(SourceManifestConflict(*values) for values in self.source_conflicts),
        )

    def materialize_activation_candidates(self) -> tuple[ActivationManifestCandidate, ...]:
        return tuple(
            ActivationManifestCandidate(
                plugin_id,
                path,
                None if value is None else PluginManifest.from_mapping(json.loads(value)),
                error,
                missing,
            )
            for plugin_id, path, value, error, missing in self.activation_candidates
        )


def capture_runtime_publication_metadata(
    cursor: ProfilePreparationChangeCursor,
    discovery: SourcePluginDiscovery,
    activated: tuple[ActivatedPluginManifest, ...],
    *,
    home: Path,
    storage_provider: PluginRuntimeStorageProvider,
    history: CoreHistoryAdmission,
    activation_namespace: tuple[ActivatedPluginManifest, ...],
    activation_candidates: tuple[ActivationManifestCandidate, ...],
    native_stats_repository: NativeStatsRepository | None = None,
    memory_native_vector_layouts: MemoryNativeVectorLayoutProvisioner | None = None,
) -> RuntimePublicationMetadata:
    """Called by the host loader before executing any registration callback."""
    if (
        type(cursor) is not ProfilePreparationChangeCursor
        or type(history) is not CoreHistoryAdmission
        or (cursor.store_id, cursor.history_id) != (history.identity.store_id, history.history_id)
        or type(discovery) is not SourcePluginDiscovery
        or type(activated) is not tuple
        or any(type(item) is not ActivatedPluginManifest for item in activated)
        or type(activation_namespace) is not tuple
        or any(type(item) is not ActivatedPluginManifest for item in activation_namespace)
        or type(activation_candidates) is not tuple
        or any(type(item) is not ActivationManifestCandidate for item in activation_candidates)
        or any(type(item) is not SourcePluginRecord for item in discovery.records)
    ):
        raise ValueError("runtime_publication_metadata_invalid")
    return RuntimePublicationMetadata(
        cursor=cursor,
        home=resolve_home(home),
        storage_provider=storage_provider,
        native_stats_repository=native_stats_repository,
        memory_native_vector_layouts=memory_native_vector_layouts,
        history=history,
        source_records=tuple(
            (
                item.source_root,
                item.manifest_path,
                json.dumps(
                    manifest_contract_payload(item.manifest), sort_keys=True, separators=(",", ":")
                ),
            )
            for item in discovery.records
        ),
        source_errors=tuple(
            (item.source_root, item.manifest_path, item.message) for item in discovery.errors
        ),
        source_conflicts=tuple(
            (item.canonical_id, item.manifest_paths) for item in discovery.conflicts
        ),
        releases=tuple(
            (
                item.plugin_id,
                item.manifest_digest,
                item.runtime_artifact_revision,
                tuple(sorted(item.manifest.capabilities.requires)),
                item.manifest.entrypoints.get("python") is not None,
                bool(item.manifest.runtime_artifacts),
            )
            for item in activated
        ),
        activation_namespace=tuple(
            (item.plugin_id, item.manifest_digest, item.runtime_artifact_revision)
            for item in activation_namespace
        ),
        activation_candidates=tuple(
            (
                item.plugin_id,
                item.manifest_path,
                None
                if item.manifest is None
                else json.dumps(
                    manifest_contract_payload(item.manifest),
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                item.validation_error,
                item.missing_migration_paths,
            )
            for item in activation_candidates
        ),
    )
