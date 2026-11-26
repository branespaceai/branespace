"""Immutable inert metadata captured when one executable generation is loaded.

The canonical event cursor detects later explicit lifecycle publications. Each
publication parses its captured manifests once and lends detached DTOs. Release
identity and current authority remain separate from these inert declarations.
"""

from __future__ import annotations

import gc
import json
from dataclasses import dataclass, field, fields, is_dataclass
from enum import Enum
from pathlib import Path
from threading import RLock
from types import MappingProxyType

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangeCursor,
)
from branespace.kernel.domain.substrate.json_values import (
    FrozenJsonArray,
    owned_json_unchanged,
    owned_json_witness,
    owned_mapping_bindings_unchanged,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.extensions.runtime_storage import PluginRuntimeStorageProvider
from branespace.kernel.ports.memory.native_vector_layouts import MemoryNativeVectorLayoutProvisioner
from branespace.kernel.ports.substrate.native_stats import NativeStatsRepository
from branespace.kernel.services.capabilities.provider_contracts import ProviderContractClaim
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import (
    manifest_contract_digest,
    manifest_contract_payload,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ActivationManifestCandidate,
)
from branespace.kernel.services.extensions.plugins.source_catalog import (
    SourceManifestConflict,
    SourceManifestError,
    SourcePluginDiscovery,
    SourcePluginRecord,
)

from ..loading.contribution_publication import (
    provider_contract_sidecars_for,
    validate_providers_against_activated_contracts,
)
from ..loading.dtos import (
    ActivatedPluginManifestDigest,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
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
        return (
            len(value) == len(expected)
            and all(type(key) is str for key in value)
            and all(
                key in value and matches_validated_metadata(item, value[key])
                for key, item in expected
            )
        )
    if kind in (tuple, FrozenJsonArray):
        values = object.__getattribute__(value, "_values") if kind is FrozenJsonArray else value
        return (
            type(values) is tuple
            and len(values) == len(expected)
            and all(
                matches_validated_metadata(item, actual)
                for item, actual in zip(expected, values, strict=True)
            )
        )
    if kind is frozenset:
        return len(value) == len(expected) and all(
            any(matches_validated_metadata(item, actual) for item in expected) for actual in value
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
            object.__setattr__(
                copied, item.name, _copy_validated_metadata(getattr(value, item.name))
            )
        if type(value) is PluginManifest:
            # The immutable witness is independent of either detached DTO graph.
            manifest_contract_digest(value)
            object.__setattr__(copied, "_contract_digest_memo", value._contract_digest_memo)
        return copied
    raise ValueError("runtime_publication_metadata_value_unavailable")


def _private_metadata_guard(value):
    """Index mutable fields only in this owner's newly detached graph.

    Immutable tuples/scalars need no later walk. Mapping bindings, DTO fields
    and frozen-array backing remain guarded: a proxy's operator callbacks can
    expose its dictionary, and object.__setattr__ can replace frozen fields.
    Arbitrary caller graphs or mutable containers do not qualify for this path.
    """
    pending, checked, records, mappings, json_roots = [value], set(), [], [], []
    while pending:
        item = pending.pop()
        if id(item) in checked:
            continue
        checked.add(id(item))
        kind = type(item)
        if item is None or kind in (str, int, bool, float):
            continue
        if kind is MappingProxyType:
            backing = gc.get_referents(item)
            if len(backing) != 1 or type(backing[0]) is not dict:
                return None
            mappings.append((item, tuple(item.items())))
            pending.extend(item.values())
            continue
        if kind is FrozenJsonArray:
            json_roots.append(item)
            continue
        if kind in (tuple, frozenset):
            pending.extend(item)
            continue
        if isinstance(item, Enum):
            attributes = (("value", item.value),)
            if item.value is not None and type(item.value) not in (str, int, bool, float):
                return None
        elif is_dataclass(item) and not isinstance(item, type):
            attributes = tuple(
                (field.name, object.__getattribute__(item, field.name)) for field in fields(item)
            )
        else:
            return None
        records.append((item, kind, attributes))
        pending.extend(actual for _, actual in attributes)
    # One frozen wrapper shares the JSON helper's protocol/backing check across
    # all private JSON branches, instead of rebuilding it for every schema.
    roots = FrozenJsonArray(json_roots)
    witness = owned_json_witness(roots)
    return None if witness is None else (tuple(records), tuple(mappings), roots, witness)


def _private_metadata_unchanged(guard):
    if guard is None:
        return False
    records, mappings, roots, witness = guard
    return (
        owned_mapping_bindings_unchanged(mappings)
        and owned_json_unchanged(witness, roots)
        and all(
            type(item) is kind
            and all(
                object.__getattribute__(item, name) is original for name, original in attributes
            )
            for item, kind, attributes in records
        )
    )


class PreparedMetadataWitness:
    """One checked host graph, retaining every mutable binding check.

    This only avoids a second recursive typed walk of the original graph. A
    replacement is compared by the original matcher and never becomes owned
    backing. It holds no runtime, storage or permission authority.
    """

    def __init__(self, witness, value, *, matcher=matches_validated_metadata):
        self._witness, self._value, self._matcher = witness, value, matcher
        guard = _private_metadata_guard(value)
        # Capture bindings before comparing: a mutation between comparison and
        # capture must not become the accepted baseline for subsequent reads.
        self._guard = (
            guard
            if (
                guard is not None and matcher(witness, value) and _private_metadata_unchanged(guard)
            )
            else None
        )

    def matches(self, witness, value, *, matcher):
        same = value is self._value or (
            type(value) is tuple
            and type(self._value) is tuple
            and len(value) == len(self._value)
            and all(left is right for left, right in zip(value, self._value, strict=True))
        )
        if (
            witness is not self._witness
            or matcher is not self._matcher
            or not same
            or matches_validated_metadata is not self._matcher
        ):
            return matcher(witness, value)
        if _private_metadata_unchanged(self._guard):
            return True
        # An equal caller replacement may carry externally aliased backing.
        # Keep full comparisons thereafter rather than rebasing its ownership.
        self._guard = None
        return matcher(witness, value)


class _PublicationManifests:
    """Two parsed snapshots owned by one loaded publication, never authority."""

    def __init__(self):
        self._lock = RLock()
        self._source = self._activation = None
        self._model_facts = None
        self._host_inputs = None

    def host_inputs(self, publication):
        """Private host graphs: guard mutable fields, fully compare replacements."""
        with self._lock:
            key = (
                publication.source_records,
                publication.source_errors,
                publication.source_conflicts,
                publication.activation_candidates,
            )
            if self._host_inputs is None or self._host_inputs[0] != key:
                private = _private_materializers_original(self, publication)
                value = (
                    publication.source_discovery(),
                    publication.materialize_activation_candidates(),
                )
                guard = (
                    _private_metadata_guard(value)
                    if private and _private_materializers_original(self, publication)
                    else None
                )
                self._host_inputs = key, value, capture_validated_metadata(value), guard
            _, value, witness, guard = self._host_inputs
            if not _private_metadata_unchanged(guard):
                if not matches_validated_metadata(witness, value):
                    raise ValueError("runtime_publication_metadata_changed")
                # Equal replacement is accepted exactly as before, but may
                # bring externally aliased mapping backing. Keep full checks
                # thereafter; only a newly detached graph qualifies again.
                self._host_inputs = key, value, witness, None
            return value

    def model_facts(self):
        from branespace.app.services.models.context.measurement import ModelFactDiscovery

        with self._lock:
            if self._model_facts is None:
                self._model_facts = ModelFactDiscovery()
            return self._model_facts

    def sources(self, records, plugin_ids=None):
        with self._lock:
            if self._source is None or self._source[0] != records:
                parsed = tuple(
                    SourcePluginRecord(
                        root, path, PluginManifest.from_source_mapping(json.loads(value))
                    )
                    for root, path, value in records
                )
                self._source = records, parsed
            parsed = self._source[1]
        selected = (
            parsed
            if plugin_ids is None
            else tuple(item for item in parsed if item.manifest.id in plugin_ids)
        )
        return _copy_validated_metadata(selected)

    def activations(self, candidates, plugin_ids=None, connection_type_id=None):
        with self._lock:
            if self._activation is None or self._activation[0] != candidates:
                parsed = tuple(
                    ActivationManifestCandidate(
                        plugin_id,
                        path,
                        None if value is None else PluginManifest.from_mapping(json.loads(value)),
                        error,
                        missing,
                    )
                    for plugin_id, path, value, error, missing in candidates
                )
                self._activation = candidates, parsed
            parsed = self._activation[1]
        selected = tuple(
            item
            for item in parsed
            if (plugin_ids is None or item.plugin_id in plugin_ids)
            and (
                connection_type_id is None
                or item.manifest is not None
                and any(
                    declaration.id == connection_type_id
                    for declaration in item.manifest.connection_types
                )
            )
        )
        return _copy_validated_metadata(selected)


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
        default_factory=_PublicationManifests,
        init=False,
        repr=False,
        compare=False,
    )

    def model_fact_discovery(self):
        return self._manifests.model_facts()

    def host_source_inputs(self):
        """Lend inert data to closed host joins only, never a plugin callback."""
        return self._manifests.host_inputs(self)

    def source_discovery(self, *, plugin_ids=None) -> SourcePluginDiscovery:
        """Lend only requested graphs; preserve catalogue errors and conflicts."""
        return SourcePluginDiscovery(
            records=self._manifests.sources(self.source_records, plugin_ids),
            errors=tuple(SourceManifestError(*values) for values in self.source_errors),
            conflicts=tuple(SourceManifestConflict(*values) for values in self.source_conflicts),
        )

    def materialize_activation_candidates(
        self,
        *,
        plugin_ids=None,
        connection_type_id=None,
    ) -> tuple[ActivationManifestCandidate, ...]:
        """Select before copying, including every declarer of an exact connection type.

        These are inert declarations, not current eligibility or permission.
        Duplicate declarations remain visible to the contract owner.
        """
        return self._manifests.activations(
            self.activation_candidates,
            plugin_ids,
            connection_type_id,
        )


_PRIVATE_INPUT_MATERIALIZERS = (
    (_PublicationManifests, "sources", _PublicationManifests.sources),
    (_PublicationManifests, "activations", _PublicationManifests.activations),
    (RuntimePublicationMetadata, "source_discovery", RuntimePublicationMetadata.source_discovery),
    (
        RuntimePublicationMetadata,
        "materialize_activation_candidates",
        RuntimePublicationMetadata.materialize_activation_candidates,
    ),
)
_PRIVATE_INPUT_COPIER = _copy_validated_metadata


def _private_materializers_original(owner, publication):
    return (
        type(owner) is _PublicationManifests
        and type(publication) is RuntimePublicationMetadata
        and _copy_validated_metadata is _PRIVATE_INPUT_COPIER
        and all(
            vars(kind).get(name) is original
            for kind, name, original in _PRIVATE_INPUT_MATERIALIZERS
        )
        and all(
            getattr(getattr(instance, name), "__func__", None) is original
            for kind, name, original in _PRIVATE_INPUT_MATERIALIZERS
            for instance in (owner if kind is _PublicationManifests else publication,)
        )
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


def _prepared_publication_dependencies(runtime, selected):
    """Observe releases only; each preparation owner seals its exact route.

    Unlike a whole-generation mount check, a selected route may coexist with
    unrelated malformed or extra runtime entries. Never read their attributes
    or call their equality methods while constructing this publication proof.
    """
    publication = runtime._publication_metadata
    candidates = {item.plugin_id: item for item in publication.materialize_activation_candidates()}
    dependencies = {}
    for plugin_id in dict.fromkeys(selected):
        releases = tuple(item for item in publication.releases if item[0] == plugin_id)
        activations = tuple(
            item
            for item in runtime.activated_manifest_digests
            if type(item) is ActivatedPluginManifestDigest
            and type(item.plugin_id) is str
            and item.plugin_id == plugin_id
        )
        results = tuple(
            item
            for item in runtime.plugin_results
            if type(item) is PluginRuntimeLoadResult
            and type(item.plugin_id) is str
            and item.plugin_id == plugin_id
        )
        candidate = candidates.get(plugin_id)
        if len(releases) != 1 or candidate is None or candidate.manifest is None:
            raise ValueError("mounted_runtime_currentness_unavailable")
        _, digest, revision, required, _, _ = releases[0]
        if (
            activations != (ActivatedPluginManifestDigest(plugin_id, digest, revision),)
            or len(results) != 1
            or results[0].state is not PluginRuntimeLoadState.LOADED
            or not runtime.active_capabilities.has_plugin(plugin_id)
            or runtime.active_capabilities.required_by_plugin(plugin_id) != required
        ):
            raise ValueError("mounted_runtime_currentness_unavailable")
        capabilities = candidate.manifest.capabilities
        dependencies[plugin_id] = frozenset(
            (
                plugin_id,
                *(
                    reference.steward_plugin_id
                    for provided in capabilities.provides
                    for reference in provided.contract_references
                ),
                *(
                    reference.steward_plugin_id
                    for requirement in capabilities.contract_requirements
                    for reference in requirement.accepts
                ),
            )
        )
    return dependencies


def _published_participants(runtime, source_inputs):
    """Validate/index published inert relationships once, without source I/O."""
    publication = runtime._publication_metadata
    discovery, retained_candidates = source_inputs
    candidates = {item.plugin_id: item for item in retained_candidates}
    releases = {item[0]: item for item in publication.releases}
    if len(releases) != len(publication.releases) or tuple(
        sorted(
            (
                ActivatedPluginManifestDigest(item[0], item[1], item[2])
                for item in publication.releases
            ),
            key=lambda value: value.plugin_id,
        )
    ) != tuple(sorted(runtime.activated_manifest_digests, key=lambda value: value.plugin_id)):
        raise ValueError("mounted_runtime_currentness_unavailable")
    results = {}
    providers = {}
    sidecars = {}
    for item in runtime.plugin_results:
        results.setdefault(item.plugin_id, []).append(item)
    for item in runtime.active_capabilities.descriptors():
        providers.setdefault(item.provider_plugin_id, []).append(item)
    for item in runtime.provider_contract_sidecars:
        sidecars.setdefault(item.provider_plugin_id, []).append(item)
    dependencies = {}
    namespace_ready = publication.activation_namespace == tuple(
        item[:3] for item in publication.releases
    )
    for plugin_id, release in releases.items():
        _, manifest_digest, artifact_revision, required, executable, pinned = release
        selected_results = results.get(plugin_id, ())
        loaded = (
            len(selected_results) == 1
            and selected_results[0].state is PluginRuntimeLoadState.LOADED
        )
        if executable and (not pinned or artifact_revision is None or not loaded):
            namespace_ready = False
        if not loaded or not runtime.active_capabilities.has_plugin(plugin_id):
            continue
        candidate = candidates.get(plugin_id)
        if (
            candidate is None
            or candidate.manifest is None
            or runtime.active_capabilities.required_by_plugin(plugin_id) != required
        ):
            continue
        current = ActivatedPluginManifest(
            plugin_id,
            candidate.manifest.name,
            candidate.manifest.version,
            candidate.manifest_path,
            manifest_digest,
            candidate.manifest,
            artifact_revision,
        )
        selected_providers = tuple(providers.get(plugin_id, ()))
        selected_sidecars = tuple(sidecars.get(plugin_id, ()))
        if (
            tuple(sorted(item.provider_id for item in selected_providers))
            != tuple(sorted(selected_results[0].provider_ids))
            or any(item.provider_id in releases for item in selected_providers)
            or validate_providers_against_activated_contracts(current, selected_providers)
            is not None
        ):
            continue
        renewed, error = provider_contract_sidecars_for(
            current,
            claims=tuple(
                ProviderContractClaim(
                    item.provider_id,
                    item.steward_plugin_id,
                    item.contract_id,
                    item.contract_digest,
                )
                for item in selected_sidecars
            ),
            providers=selected_providers,
            source_records=discovery.records,
        )
        if (
            error is not None
            or renewed != selected_sidecars
            or selected_sidecars != selected_results[0].provider_contract_sidecars
        ):
            continue
        dependencies[plugin_id] = frozenset(
            (
                plugin_id,
                *(item.steward_plugin_id for item in selected_sidecars),
                *(
                    reference.steward_plugin_id
                    for requirement in candidate.manifest.capabilities.contract_requirements
                    for reference in requirement.accepts
                ),
            )
        )
    return dependencies, namespace_ready
