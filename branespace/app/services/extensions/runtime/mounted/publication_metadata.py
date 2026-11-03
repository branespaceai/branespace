"""Immutable inert metadata captured when one executable generation is loaded.

The canonical event cursor detects later explicit lifecycle publications. Each
publication parses its captured manifests once and lends detached DTOs. Release
identity and current authority remain separate from these inert declarations.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, fields, is_dataclass
from enum import Enum
from pathlib import Path
from threading import Lock
from types import MappingProxyType

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangeCursor,
)
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray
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


def capture_validated_metadata(value):
    """Capture an immutable witness of already validated inert declarations.

    A witness has no reference to a mutable input container or DTO. Comparing
    it does not rerun schema validation, encoding, hashing or plugin code.
    """
    kind = type(value)
    if value is None or kind in (str, int, bool):
        return kind, value
    if kind is float:
        return kind, value.hex()
    if isinstance(value, Enum):
        return kind, capture_validated_metadata(value.value)
    if kind in (dict, MappingProxyType):
        if any(type(key) is not str for key in value):
            raise ValueError("runtime_publication_metadata_value_unavailable")
        return kind, tuple((key, capture_validated_metadata(item)) for key, item in value.items())
    if kind in (tuple, FrozenJsonArray):
        return kind, tuple(capture_validated_metadata(item) for item in value)
    if kind is frozenset:
        return kind, frozenset(capture_validated_metadata(item) for item in value)
    if is_dataclass(value) and not isinstance(value, type):
        return kind, tuple(
            (item.name, capture_validated_metadata(object.__getattribute__(value, item.name)))
            for item in fields(value)
        )
    raise ValueError("runtime_publication_metadata_value_unavailable")


def matches_validated_metadata(witness, value):
    """Exact typed equality with the captured graph, including mutable backing arrays."""
    kind, expected = witness
    if type(value) is not kind:
        return False
    if value is None or kind in (str, int, bool):
        return value == expected
    if kind is float:
        return value.hex() == expected
    if isinstance(value, Enum):
        return matches_validated_metadata(expected, value.value)
    if kind in (dict, MappingProxyType):
        return len(value) == len(expected) and all(type(key) is str for key in value) and all(
            key in value and matches_validated_metadata(item, value[key])
            for key, item in expected
        )
    if kind in (tuple, FrozenJsonArray):
        values = object.__getattribute__(value, "_values") if kind is FrozenJsonArray else value
        return type(values) is tuple and len(values) == len(expected) and all(
            matches_validated_metadata(item, actual)
            for item, actual in zip(expected, values, strict=True)
        )
    if kind is frozenset:
        return len(value) == len(expected) and all(
            any(matches_validated_metadata(item, actual) for item in expected)
            for actual in value
        )
    return all(
        matches_validated_metadata(item, object.__getattribute__(value, name))
        for name, item in expected
    )


def _copy_validated_metadata(value):
    """Copy a private parsed manifest graph without re-running its validators.

    Only the publication's JSON parsers populate this graph. Caller-visible
    copies, including frozen JSON backing arrays, never become retained inputs.
    """
    if value is None or type(value) in (str, int, bool, float) or isinstance(value, Enum):
        return value
    if type(value) in (dict, MappingProxyType):
        copied = {key: _copy_validated_metadata(item) for key, item in value.items()}
        return MappingProxyType(copied) if type(value) is MappingProxyType else copied
    if type(value) in (tuple, frozenset):
        return type(value)(_copy_validated_metadata(item) for item in value)
    if type(value) is FrozenJsonArray:
        return FrozenJsonArray(_copy_validated_metadata(item) for item in value)
    if is_dataclass(value) and not isinstance(value, type):
        copied = object.__new__(type(value))
        for item in fields(value):
            object.__setattr__(copied, item.name, _copy_validated_metadata(getattr(value, item.name)))
        return copied
    raise ValueError("runtime_publication_metadata_value_unavailable")


class _PublicationManifests:
    """Two parsed snapshots owned by one loaded publication, never authority."""

    def __init__(self):
        self._lock = Lock()
        self._source = self._activation = None

    def sources(self, records):
        with self._lock:
            if self._source is None or self._source[0] != records:
                parsed = tuple(
                    SourcePluginRecord(root, path, PluginManifest.from_source_mapping(json.loads(value)))
                    for root, path, value in records
                )
                self._source = records, parsed
            return _copy_validated_metadata(self._source[1])

    def activations(self, candidates):
        with self._lock:
            if self._activation is None or self._activation[0] != candidates:
                parsed = tuple(
                    ActivationManifestCandidate(
                        plugin_id, path,
                        None if value is None else PluginManifest.from_mapping(json.loads(value)),
                        error, missing,
                    )
                    for plugin_id, path, value, error, missing in candidates
                )
                self._activation = candidates, parsed
            return _copy_validated_metadata(self._activation[1])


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
    activation_event_ids: tuple[tuple[str, str], ...] = ()
    _manifests: _PublicationManifests = field(
        default_factory=_PublicationManifests, init=False, repr=False, compare=False,
    )

    def source_discovery(self) -> SourcePluginDiscovery:
        return SourcePluginDiscovery(
            records=self._manifests.sources(self.source_records),
            errors=tuple(SourceManifestError(*values) for values in self.source_errors),
            conflicts=tuple(SourceManifestConflict(*values) for values in self.source_conflicts),
        )

    def materialize_activation_candidates(self) -> tuple[ActivationManifestCandidate, ...]:
        return self._manifests.activations(self.activation_candidates)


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
    activation_statuses,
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
        activation_event_ids=tuple(
            (item.plugin_id, activation_statuses[item.plugin_id].event_id)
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
