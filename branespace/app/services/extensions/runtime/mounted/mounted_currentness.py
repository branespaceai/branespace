"""Canonical eligibility checks for the actual published runtime generation.

ADR-016 makes the mounted contributions authoritative for preflight and
invocation. Re-running registration produces a different, unpublished registry;
it is not a currentness observation of that generation. Explicit lifecycle
publications invalidate loaded-release metadata; editing source files does not.
New loading and worker launch still verify executable bytes. This helper retains
no permission decision and invokes no plugin callback.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import RLock

from branespace.app.runtime.plugins.artifact_filesystem import PluginRuntimeArtifactError
from branespace.app.runtime.plugins.artifacts import verify_plugin_runtime_artifact_stage
from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.extensions.management.lifecycle.queries import (
    configuration_facts_for_home,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangeCursor,
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.extensions.runtime_artifacts import RuntimeArtifactValidationError
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.extensions.preparation_changes import ProfilePreparationChangeReader
from branespace.kernel.services.capabilities.provider_contracts import ProviderContractClaim
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
    currently_activated_plugin_manifests,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginDiscovery

from ..loading.contribution_publication import (
    provider_contract_sidecars_for,
    validate_providers_against_activated_contracts,
)
from ..loading.dtos import (
    ActivatedPluginManifestDigest,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
)
from ..loading.health import runtime_admission_unavailable_reason
from ..loading.queries import PluginRuntimeLoadingResult
from .mount import MountedPluginRuntime
from .observations import _borrow_published_runtime_sources as _borrow_published_runtime_sources
from .observations import _ObservedRuntimeSources
from .publication_metadata import RuntimePublicationMetadata


class _MountedRuntimeNamespaceChanged(ValueError):
    """The caller must retain its original full runtime observation."""


class _MountedRuntimeParticipantChanged(ValueError):
    """The selected mounted contribution no longer joins current inert evidence."""


def read_profile_preparation_changes(provider, **selectors):
    """One scoped observation through the selected provider; no retained result."""
    reader = provider.preparation_reader()
    try:
        return reader.read(**selectors)
    finally:
        reader.close()


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _PublishedRuntimeParticipant:
    """Prepared release facts, separate from route, permission and Run custody.

    A preparation owner captures this once, including before mounting when it
    already holds an exact runtime route seal. Its private source/evidence may
    then be reused only after this canonical publication check and that owner's
    existing live route/admission checks. There is no process-global registry.
    """

    _state: _PublishedCurrentness
    _home: Path
    _roots: tuple[Path, ...]
    _selected: tuple[str, ...]
    _mounted: MountedPluginRuntime | None = None
    _reader_owner: _PublishedCurrentness | None = None

    @contextmanager
    def _currentness_read_scope(self):
        # Acquire before the SQL snapshot, so a concurrent caller cannot advance
        # this frontier beyond the snapshot that will consume it.
        with self._state.lock:
            yield

    def _require_current(
        self,
        *,
        runtime_snapshot,
        home,
        plugin_source_roots,
        storage_session=None,
        runtime_observation=None,
        transaction_scope=None,
    ):
        if runtime_observation is not None:
            from .observations import RuntimePublicationObservation

            if (
                storage_session is not None
                or transaction_scope is not None
                or type(runtime_observation) is not RuntimePublicationObservation
            ):
                raise ValueError("mounted_runtime_currentness_unavailable")
            return runtime_observation.require_current(
                self,
                runtime_snapshot=runtime_snapshot,
                home=home,
                plugin_source_roots=plugin_source_roots,
            )
        if self._mounted is None:
            if (
                self._reader_owner is not None
                or self._state.reader is not None
                or not self._state.owns_reader
            ):
                raise ValueError("mounted_runtime_currentness_unavailable")
            return self._require_runtime_current(
                runtime_snapshot=runtime_snapshot,
                home=home,
                plugin_source_roots=plugin_source_roots,
                storage_session=storage_session,
                transaction_scope=transaction_scope,
            )
        if type(self._mounted) is not MountedPluginRuntime:
            raise ValueError("mounted_runtime_currentness_unavailable")
        with self._mounted.open_operation_scope() as scope:
            scope._run_while_active(
                lambda: self._require_borrowed_current(
                    runtime_snapshot, home, plugin_source_roots, storage_session, transaction_scope
                )
            )

    def _require_borrowed_current(
        self, runtime, home, roots, storage_session, transaction_scope=None
    ):
        self._require_reader_owner()
        self._require_runtime_current(
            runtime_snapshot=runtime,
            home=home,
            plugin_source_roots=roots,
            storage_session=storage_session,
            transaction_scope=transaction_scope,
        )
        self._require_reader_owner()

    def _require_reader_owner(self):
        owner = self._reader_owner
        with self._mounted._generation_lock:
            valid = (
                type(owner) is _PublishedCurrentness
                and self._mounted._published_currentness is owner
                and not self._mounted._profile_preparations_closed
                and self._mounted.loading_result_for_host(
                    app_home=self._home, source_roots=self._roots
                )
                is self._state.runtime
                and owner.runtime is self._state.runtime
                and owner.publication is self._state.publication
                and not owner.closed
                and isinstance(owner.reader, ProfilePreparationChangeReader)
                and self._state.reader is owner.reader
                and not self._state.owns_reader
            )
        if not valid:
            with self._state.lock:
                self._state.invalidate_all = True
            raise ValueError("mounted_runtime_currentness_unavailable")

    def _require_runtime_current(
        self,
        *,
        runtime_snapshot,
        home,
        plugin_source_roots,
        storage_session=None,
        transaction_scope=None,
    ):
        self._require_runtime_identity(
            runtime_snapshot=runtime_snapshot, home=home, plugin_source_roots=plugin_source_roots
        )
        self._state.require_current(
            self._selected,
            strict=False,
            storage_session=storage_session,
            transaction_scope=transaction_scope,
        )

    def _require_local_identity(self, *, runtime_snapshot, home, plugin_source_roots):
        """Check host lifetime only; the caller still owes a fresh canonical read.

        This bracket never acquires storage or advances the publication cursor.
        It is sufficient only around a read checking all runtime changes since
        this exact original publication, with its native cleanup completed.
        """
        if self._mounted is None:
            if (
                self._reader_owner is not None
                or self._state.reader is not None
                or not self._state.owns_reader
            ):
                raise ValueError("mounted_runtime_currentness_unavailable")
        else:
            if type(self._mounted) is not MountedPluginRuntime:
                raise ValueError("mounted_runtime_currentness_unavailable")
            self._require_reader_owner()
        self._require_runtime_identity(
            runtime_snapshot=runtime_snapshot, home=home, plugin_source_roots=plugin_source_roots
        )
        with self._state.lock:
            if self._state.closed or self._state.invalidate_all:
                raise ValueError("mounted_runtime_currentness_unavailable")
            for plugin_id in self._selected:
                dependencies = self._state.dependencies.get(plugin_id)
                if dependencies is None or not self._state.invalidated.isdisjoint(dependencies):
                    raise _MountedRuntimeParticipantChanged("mounted_runtime_participant_changed")

    def _require_runtime_identity(self, *, runtime_snapshot, home, plugin_source_roots):
        if self._state.runtime._publication_metadata is not self._state.publication:
            # Losing the retained generation's publication cannot be undone by
            # restoring its former object later. A foreign caller alone does
            # not invalidate this preparation's original generation.
            with self._state.lock:
                self._state.invalidate_all = True
            raise ValueError("mounted_runtime_currentness_unavailable")
        if (
            runtime_snapshot is not self._state.runtime
            or resolve_home(Path(home)) != self._home
            or tuple(Path(root).expanduser().resolve() for root in plugin_source_roots)
            != self._roots
            or not runtime_snapshot.active_capabilities.sealed
            or runtime_admission_unavailable_reason(runtime_snapshot, caller_plugin_id=None)
            is not None
        ):
            raise ValueError("mounted_runtime_currentness_unavailable")

    def _source_discovery(self, *, plugin_ids=None):
        # Cold preparation receives a detached graph. Never expose a retained
        # caller-mutable graph as the shared generation's canonical evidence.
        return self._state.publication.source_discovery(plugin_ids=plugin_ids)

    def _connection_inputs(self, connection_type_id):
        """Copy every declarer of the bound type, including ambiguous ownership."""
        candidates = self._state.publication.materialize_activation_candidates(
            connection_type_id=connection_type_id,
            plugin_ids=() if connection_type_id is None else None,
        )
        discovery = self._source_discovery(plugin_ids=tuple(item.plugin_id for item in candidates))
        return discovery, candidates

    def _read_runtime_history(self, **selectors):
        """Borrow the exact mount's transport, never a historical result."""
        if type(self._mounted) is not MountedPluginRuntime:
            raise ValueError("mounted_runtime_currentness_unavailable")

        def require_owner():
            self._require_reader_owner()
            if self._state.runtime._publication_metadata is not self._state.publication:
                with self._state.lock:
                    self._state.invalidate_all = True
            if (
                selectors.get("plugin_id") not in self._selected
                or self._state.closed
                or self._state.invalidate_all
            ):
                raise ValueError("mounted_runtime_currentness_unavailable")

        def read():
            require_owner()
            result = self._state.reader.read_runtime_history(cursor=self._state.cursor, **selectors)
            require_owner()
            return result

        with self._mounted.open_operation_scope() as scope:
            return scope._run_while_active(read)


def _capture_published_runtime_participant(
    *,
    home,
    plugin_source_roots,
    runtime_snapshot,
    selected_plugin_ids,
    mounted_runtime=None,
    storage_session=None,
    transaction_scope=None,
):
    proof = _retain_published_runtime_participant(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        selected_plugin_ids=selected_plugin_ids,
        mounted_runtime=mounted_runtime,
    )
    if proof is not None:
        proof._require_current(
            runtime_snapshot=runtime_snapshot,
            home=home,
            plugin_source_roots=plugin_source_roots,
            storage_session=storage_session,
            transaction_scope=transaction_scope,
        )
    return proof


def _retain_published_runtime_participant(
    *,
    home,
    plugin_source_roots,
    runtime_snapshot,
    selected_plugin_ids,
    mounted_runtime=None,
):
    """Bind loaded metadata locally; actual use still requires current facts."""
    if type(runtime_snapshot) is not PluginRuntimeLoadingResult:
        raise ValueError("mounted_runtime_currentness_unavailable")
    publication = runtime_snapshot._publication_metadata
    if publication is None:
        return None
    if (
        type(publication) is not RuntimePublicationMetadata
        or type(selected_plugin_ids) is not tuple
        or not selected_plugin_ids
        or any(type(value) is not str or not value for value in selected_plugin_ids)
        or publication.home != resolve_home(Path(home))
    ):
        raise ValueError("mounted_runtime_currentness_unavailable")
    reader_owner = None
    if mounted_runtime is not None:
        if type(mounted_runtime) is not MountedPluginRuntime:
            raise ValueError("mounted_runtime_currentness_unavailable")

        def retain_reader_owner():
            if (
                mounted_runtime.loading_result_for_host(
                    app_home=home, source_roots=plugin_source_roots
                )
                is not runtime_snapshot
            ):
                raise ValueError("mounted_runtime_currentness_unavailable")
            return _mounted_publication_state(home, mounted_runtime, runtime_snapshot)

        with mounted_runtime.open_operation_scope() as scope:
            reader_owner = scope._run_while_active(retain_reader_owner)
    proof = _PublishedRuntimeParticipant(
        _PublishedCurrentness(
            runtime_snapshot,
            home,
            selected=selected_plugin_ids,
            reader=None if reader_owner is None else reader_owner.reader,
            owns_reader=reader_owner is None,
        ),
        resolve_home(Path(home)),
        tuple(Path(root).expanduser().resolve() for root in plugin_source_roots),
        tuple(dict.fromkeys(selected_plugin_ids)),
        mounted_runtime,
        reader_owner,
    )
    proof._require_local_identity(
        runtime_snapshot=runtime_snapshot,
        home=home,
        plugin_source_roots=plugin_source_roots,
    )
    return proof


def _require_mounted_runtime_current(
    *,
    home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    selected_plugin_ids: tuple[str, ...],
    require_unchanged_activation_namespace: bool = False,
    _source_discovery: SourcePluginDiscovery | None = None,
    runtime_observation=None,
    storage_session=None,
    transaction_scope=None,
) -> PluginRuntimeLoadingResult:
    """Validate selected executable participants at this caller's boundary.

    Inert contract stewards are resolved from published source packages; callers
    include a steward here only when its runtime contribution participates.
    Unrelated failed contributions remain isolated as required by ADR-118.
    Strict namespace callers fall back to their original full observation when
    activation or recoverable/unpinned code could contribute another provider.
    Legacy loading results without publication evidence retain the original
    full observation. A supplied discovery is used only by that fallback.
    """
    if (
        type(mounted_runtime) is not MountedPluginRuntime
        or type(selected_plugin_ids) is not tuple
        or not selected_plugin_ids
        or any(type(plugin_id) is not str or not plugin_id for plugin_id in selected_plugin_ids)
        or type(require_unchanged_activation_namespace) is not bool
        or (_source_discovery is not None and type(_source_discovery) is not SourcePluginDiscovery)
    ):
        raise ValueError("mounted_runtime_currentness_unavailable")
    with mounted_runtime.open_operation_scope() as scope:
        try:
            if runtime_observation is not None:
                from .observations import _RuntimeNamespaceObservation

                if (
                    type(runtime_observation) is not _RuntimeNamespaceObservation
                    or _source_discovery is not None
                    or storage_session is not None
                ):
                    raise ValueError("mounted_runtime_currentness_unavailable")
                return scope._run_while_active(
                    lambda: runtime_observation.consume(
                        home=home,
                        roots=plugin_source_roots,
                        mounted=mounted_runtime,
                        selected=selected_plugin_ids,
                        strict=require_unchanged_activation_namespace,
                    )
                )
            return scope._run_while_active(
                lambda: _inspect(
                    home,
                    plugin_source_roots,
                    mounted_runtime,
                    selected_plugin_ids,
                    require_unchanged_activation_namespace=require_unchanged_activation_namespace,
                    source_discovery=_source_discovery,
                    storage_session=storage_session,
                    transaction_scope=transaction_scope,
                )
            )
        except (
            _MountedRuntimeParticipantChanged,
            PluginRuntimeArtifactError,
            RuntimeArtifactValidationError,
        ):
            if not require_unchanged_activation_namespace:
                raise
            # Full loading owns the caller's existing failure classification;
            # an inert mismatch must not turn unavailable into a denial.
            raise _MountedRuntimeNamespaceChanged(
                "mounted_runtime_namespace_requires_reload"
            ) from None


def _inspect(
    home,
    roots,
    mounted,
    selected_plugin_ids,
    *,
    require_unchanged_activation_namespace,
    source_discovery=None,
    storage_session=None,
    transaction_scope=None,
):
    runtime = mounted.loading_result_for_host(app_home=home, source_roots=roots)
    if type(runtime) is not PluginRuntimeLoadingResult or not runtime.active_capabilities.sealed:
        raise ValueError("mounted_runtime_currentness_unavailable")
    if runtime_admission_unavailable_reason(runtime, caller_plugin_id=None) is not None:
        if require_unchanged_activation_namespace:
            # Historical loading errors may have recovered since this mount.
            raise _MountedRuntimeNamespaceChanged("mounted_runtime_namespace_requires_reload")
        raise ValueError("mounted_runtime_currentness_unavailable")

    if runtime._publication_metadata is not None:
        _require_published_currentness(
            home,
            mounted,
            runtime,
            selected_plugin_ids,
            require_unchanged_activation_namespace=require_unchanged_activation_namespace,
            storage_session=storage_session,
            transaction_scope=transaction_scope,
        )
        if mounted.loading_result_for_host(app_home=home, source_roots=roots) is not runtime:
            raise ValueError("mounted_runtime_generation_changed")
        return runtime

    # Keep global discovery and canonical read failures visible even when the
    # selected contribution itself is unchanged. No registration runs here.
    discovery = discover_source_plugins(roots) if source_discovery is None else source_discovery
    (lifecycle, lifecycle_error), (statuses, activation_error) = configuration_facts_for_home(home)
    candidates = discover_activation_manifest_candidates(discovery)
    if (
        discovery.errors
        or discovery.conflicts
        or lifecycle_error is not None
        or activation_error is not None
    ):
        raise ValueError("mounted_runtime_currentness_unavailable")
    activated = currently_activated_plugin_manifests(
        lifecycle_records=lifecycle,
        activation_candidates=candidates,
        activation_statuses=statuses,
    )
    activated_by_id = {item.plugin_id: item for item in activated}
    # Group once per observation. Lists preserve duplicates and declaration
    # order so the exact-one and sidecar equality checks below stay unchanged.
    activations_by_id = {}
    results_by_id = {}
    providers_by_id = {}
    sidecars_by_id = {}
    for item in runtime.activated_manifest_digests:
        activations_by_id.setdefault(item.plugin_id, []).append(item)
    for item in runtime.plugin_results:
        results_by_id.setdefault(item.plugin_id, []).append(item)
    for item in runtime.active_capabilities.descriptors():
        providers_by_id.setdefault(item.provider_plugin_id, []).append(item)
    for item in runtime.provider_contract_sidecars:
        sidecars_by_id.setdefault(item.provider_plugin_id, []).append(item)
    if require_unchanged_activation_namespace:
        current_identities = tuple(
            ActivatedPluginManifestDigest(
                item.plugin_id, item.manifest_digest, item.runtime_artifact_revision
            )
            for item in sorted(activated, key=lambda item: item.plugin_id)
        )
        mounted_identities = tuple(
            sorted(runtime.activated_manifest_digests, key=lambda item: item.plugin_id)
        )
        if current_identities != mounted_identities:
            raise _MountedRuntimeNamespaceChanged("mounted_runtime_namespace_requires_reload")
        for item in activated:
            if item.manifest.entrypoints.get("python") is None:
                continue
            results = results_by_id.get(item.plugin_id, ())
            if (
                not item.manifest.runtime_artifacts
                or item.runtime_artifact_revision is None
                or len(results) != 1
                or results[0].state is not PluginRuntimeLoadState.LOADED
            ):
                raise _MountedRuntimeNamespaceChanged("mounted_runtime_namespace_requires_reload")
    for plugin_id in dict.fromkeys(selected_plugin_ids):
        current = activated_by_id.get(plugin_id)
        activations = activations_by_id.get(plugin_id, ())
        results = results_by_id.get(plugin_id, ())
        if (
            current is None
            or len(activations) != 1
            or activations[0]
            != ActivatedPluginManifestDigest(
                current.plugin_id, current.manifest_digest, current.runtime_artifact_revision
            )
            or len(results) != 1
            or results[0].state is not PluginRuntimeLoadState.LOADED
            or not runtime.active_capabilities.has_plugin(plugin_id)
            or runtime.active_capabilities.required_by_plugin(plugin_id)
            != tuple(sorted(current.manifest.capabilities.requires))
        ):
            raise _MountedRuntimeParticipantChanged("mounted_runtime_participant_changed")
        if current.manifest.runtime_artifacts:
            if current.runtime_artifact_revision is None:
                raise _MountedRuntimeParticipantChanged("mounted_runtime_participant_changed")
            stage = verify_plugin_runtime_artifact_stage(
                app_home=home,
                plugin_id=plugin_id,
                runtime_artifact_revision=current.runtime_artifact_revision,
            )
            if tuple(item.path for item in stage.artifacts) != current.manifest.runtime_artifacts:
                raise _MountedRuntimeParticipantChanged("mounted_runtime_participant_changed")

        selected_providers = tuple(providers_by_id.get(plugin_id, ()))
        if (
            tuple(sorted(item.provider_id for item in selected_providers))
            != tuple(sorted(results[0].provider_ids))
            or any(item.provider_id in activated_by_id for item in selected_providers)
            or validate_providers_against_activated_contracts(current, selected_providers)
            is not None
        ):
            raise _MountedRuntimeParticipantChanged("mounted_runtime_participant_changed")
        sidecars = tuple(sidecars_by_id.get(plugin_id, ()))
        renewed, error = provider_contract_sidecars_for(
            current,
            claims=tuple(
                ProviderContractClaim(
                    item.provider_id, item.steward_plugin_id, item.contract_id, item.contract_digest
                )
                for item in sidecars
            ),
            providers=selected_providers,
            source_records=discovery.records,
        )
        if (
            error is not None
            or renewed != sidecars
            or sidecars != results[0].provider_contract_sidecars
        ):
            raise _MountedRuntimeParticipantChanged("mounted_runtime_participant_changed")

    if mounted.loading_result_for_host(app_home=home, source_roots=roots) is not runtime:
        raise ValueError("mounted_runtime_generation_changed")
    return runtime


class _PublishedCurrentness:
    """One generation's sticky invalidation frontier, never an authority cache."""

    def __init__(self, runtime, home, *, selected=None, reader=None, owns_reader=True):
        self.runtime = runtime
        self.publication = runtime._publication_metadata
        self.home = home
        self.cursor = self.publication.cursor
        self.lock = RLock()
        self.reader = reader
        # Selected proofs borrow transport; only the mount owns its close.
        self.owns_reader = owns_reader
        self.closed = False
        self.invalidated = set()
        self.invalidate_all = False
        self.namespace_changed = False
        # A selected borrower needs transport, not unrelated global declarations.
        # Global consumers materialize their complete inputs before their read.
        self._namespace_pending = selected is None
        self.source_inputs = None
        self.dependencies = (
            {} if selected is None else _prepared_publication_dependencies(runtime, selected)
        )
        self.namespace_ready = False

    def close(self):
        with self.lock:
            self.closed = True
            self.source_inputs = None
            if self.reader is not None and self.owns_reader:
                self.reader.close()

    def require_current(self, selected, *, strict, storage_session=None, transaction_scope=None):
        from .observations import _require_publication_changes, require_observed_namespace_changes

        with self.lock:
            self._require_namespace_inputs()
            # A supplied snapshot may predate another reader's shared frontier.
            # Start from the immutable publication it was admitted to inspect;
            # this borrowed observation must neither rewind nor publish state.
            before = self.publication.cursor if storage_session is not None else self.cursor
        # A caller can already own storage. Do not hold the shared frontier
        # lock while an independent read waits for that caller's pool capacity.
        try:
            if storage_session is not None:
                storage_session.require_observed_history(self.publication.history)
                changes = storage_session.preparation_changes.read(
                    cursor=before,
                    runtime_only=True,
                    scope=transaction_scope,
                )
            else:
                changes = (
                    read_profile_preparation_changes(
                        self.publication.storage_provider, cursor=before, runtime_only=True
                    )
                    if self.reader is None
                    else self.reader.read(cursor=before, runtime_only=True)
                )
        except ProfilePreparationChangesUnavailable:
            raise ValueError("mounted_runtime_currentness_unavailable") from None
        with self.lock:
            self._require_namespace_inputs()
            if storage_session is not None:
                require_observed_namespace_changes(
                    self, selected, strict=strict, before=before, changes=changes
                )
                return
            # A broken/departed canonical prefix is itself sticky invalidation;
            # its cursor need not extend the last successfully observed prefix.
            if not changes.invalidate_all:
                _require_publication_changes(before, changes)
            self._apply_changes(changes)
            self._require_participant_state(selected, strict=strict)

    def _apply_changes(self, changes):
        """Consume a raw observation while the caller holds this state's lock."""
        # Overlapping fresh reads may complete in reverse order. Invalidation
        # remains sticky, and an older complete observation cannot rewind us.
        if changes.cursor.sequence >= self.cursor.sequence:
            self.cursor = changes.cursor
        self.invalidate_all |= changes.invalidate_all
        changed = {value for kind, value in changes.changed_keys if kind == "plugin_runtime"}
        self.invalidated.update(changed)
        self.namespace_changed |= bool(changed) or changes.invalidate_all

    def _require_namespace_inputs(self):
        if self.closed:
            raise ValueError("mounted_runtime_currentness_unavailable")
        if self._namespace_pending:
            inputs = self.publication.host_source_inputs()
            dependencies, ready = _published_participants(self.runtime, inputs)
            if self.publication is not self.runtime._publication_metadata:
                raise ValueError("mounted_runtime_currentness_unavailable")
            self.source_inputs = inputs
            self.dependencies, self.namespace_ready = dependencies, ready
            self._namespace_pending = False

    def _require_participant_state(self, selected, *, strict):
        if strict and (self.namespace_changed or not self.namespace_ready):
            raise _MountedRuntimeNamespaceChanged("mounted_runtime_namespace_requires_reload")
        for plugin_id in selected:
            dependencies = self.dependencies.get(plugin_id)
            if (
                self.invalidate_all
                or dependencies is None
                or not self.invalidated.isdisjoint(dependencies)
            ):
                raise _MountedRuntimeParticipantChanged("mounted_runtime_participant_changed")

    def require_observed_current(self, selected, *, strict, before, changes):
        from .observations import require_observed_namespace_changes

        with self.lock:
            self._require_namespace_inputs()
            if before != self.publication.cursor:
                raise ValueError("runtime_observation_owner_changed")
            # Keep sticky invalidations and any newer concurrent frontier.
            # This immediate consumer does not advance the shared reader.
            require_observed_namespace_changes(
                self, selected, strict=strict, before=before, changes=changes
            )


def _require_published_currentness(
    home,
    mounted,
    runtime,
    selected,
    *,
    require_unchanged_activation_namespace,
    storage_session=None,
    transaction_scope=None,
):
    state = _mounted_publication_state(home, mounted, runtime)
    state.require_current(
        selected,
        strict=require_unchanged_activation_namespace,
        storage_session=storage_session,
        transaction_scope=transaction_scope,
    )


def _mounted_publication_state(home, mounted, runtime):
    if type(runtime._publication_metadata) is not RuntimePublicationMetadata:
        raise ValueError("mounted_runtime_currentness_unavailable")
    previous = None
    with mounted._generation_lock:
        if mounted._profile_preparations_closed:
            raise ValueError("mounted_runtime_currentness_unavailable")
        state = mounted._published_currentness
        if type(state) is not _PublishedCurrentness or state.runtime is not runtime:
            previous = state if type(state) is _PublishedCurrentness else None
            state = _PublishedCurrentness(
                runtime,
                home,
                reader=runtime._publication_metadata.storage_provider.preparation_reader(),
            )
            mounted._published_currentness = state
    # Close outside the generation lock; an old caller may own its state lock.
    if previous is not None:
        previous.close()
    if state.publication is not runtime._publication_metadata:
        raise ValueError("mounted_runtime_currentness_unavailable")
    return state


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


@contextmanager
def _borrow_independent_runtime_sources(*, home, plugin_source_roots, mounted_runtime, runtime):
    """Lend private parsed release inputs to closed host metadata joins only.

    No caller/plugin payload, binding, current record or authority result is
    retained. The shared frontier always reads committed changes independently
    of the borrower's possibly older database snapshot.
    """
    if (
        type(mounted_runtime) is not MountedPluginRuntime
        or type(runtime) is not PluginRuntimeLoadingResult
    ):
        raise ValueError("mounted_runtime_currentness_unavailable")
    publication = runtime._publication_metadata

    def current():
        if (
            mounted_runtime.loading_result_for_host(app_home=home, source_roots=plugin_source_roots)
            is not runtime
            or runtime._publication_metadata is not publication
            or not runtime.active_capabilities.sealed
            or runtime_admission_unavailable_reason(runtime, caller_plugin_id=None) is not None
        ):
            raise ValueError("mounted_runtime_currentness_unavailable")
        if runtime._publication_metadata is None:
            return None
        try:
            _require_published_currentness(
                home, mounted_runtime, runtime, (), require_unchanged_activation_namespace=True
            )
        except _MountedRuntimeNamespaceChanged:
            # An initially incomplete namespace cannot lend reusable inputs.
            # Its selected OAuth join retains the original full observation;
            # a formerly eligible generation never falls back after drift.
            state = mounted_runtime._published_currentness
            if (
                type(state) is not _PublishedCurrentness
                or state.namespace_ready
                or state.namespace_changed
                or state.invalidate_all
            ):
                raise
        with mounted_runtime._generation_lock:
            state = mounted_runtime._published_currentness
            if type(state) is not _PublishedCurrentness or state.runtime is not runtime:
                raise ValueError("mounted_runtime_currentness_unavailable")
            with state.lock:
                if (
                    state.closed
                    or state.source_inputs is None
                    or state.namespace_changed
                    or state.invalidate_all
                ):
                    raise ValueError("mounted_runtime_currentness_unavailable")
                return state, state.source_inputs if state.namespace_ready else None

    with mounted_runtime.open_operation_scope() as scope:
        retained = scope._run_while_active(current)
        yield None if retained is None else retained[1]
        final = scope._run_while_active(current)
        if (retained is None) != (final is None) or (
            retained is not None and (retained[0] is not final[0] or retained[1] is not final[1])
        ):
            raise ValueError("mounted_runtime_currentness_unavailable")


@contextmanager
def _borrow_observed_runtime_sources(
    *,
    home,
    plugin_source_roots,
    mounted_runtime,
    runtime,
    include_source_inputs=True,
):
    """Lend publication inputs while a host phase independently observes storage.

    The caller must check runtime changes since the yielded publication cursor
    in fresh combined acquisition and independent phase confirmation. It must
    call require_current during confirmation, before its writer can commit.
    This context performs no SQL and its local checks cannot replace that fence.
    Consumers of only the publication frontier need no copied source graph.
    No source, grant, choice or permission result is retained between borrows.
    """
    if (
        type(mounted_runtime) is not MountedPluginRuntime
        or type(runtime) is not PluginRuntimeLoadingResult
        or type(include_source_inputs) is not bool
    ):
        raise ValueError("mounted_runtime_currentness_unavailable")
    publication = runtime._publication_metadata
    if (
        type(publication) is not RuntimePublicationMetadata
        or type(publication.cursor) is not ProfilePreparationChangeCursor
        or type(publication.history) is not CoreHistoryAdmission
        or publication.home != resolve_home(Path(home))
        or (publication.cursor.store_id, publication.cursor.history_id)
        != (publication.history.identity.store_id, publication.history.history_id)
        or type(publication.activation_namespace) is not tuple
        or any(
            type(item) is not tuple or len(item) != 3 or type(item[0]) is not str or not item[0]
            for item in publication.activation_namespace
        )
    ):
        raise ValueError("mounted_runtime_currentness_unavailable")
    plugin_ids = tuple(item[0] for item in publication.activation_namespace)
    if len(set(plugin_ids)) != len(plugin_ids):
        raise ValueError("mounted_runtime_currentness_unavailable")

    def current():
        with mounted_runtime._generation_lock:
            if (
                mounted_runtime._profile_preparations_closed
                or mounted_runtime.loading_result_for_host(
                    app_home=home, source_roots=plugin_source_roots
                )
                is not runtime
                or runtime._publication_metadata is not publication
                or not runtime.active_capabilities.sealed
                or runtime_admission_unavailable_reason(runtime, caller_plugin_id=None) is not None
            ):
                raise ValueError("mounted_runtime_currentness_unavailable")

    with mounted_runtime.open_operation_scope() as scope:
        scope._run_while_active(current)
        borrowed = _ObservedRuntimeSources(
            publication.host_source_inputs() if include_source_inputs else None,
            plugin_ids,
            publication.cursor,
            publication.history,
            lambda: scope._run_while_active(current),
            home,
            plugin_source_roots,
            mounted_runtime,
            runtime,
        )
        borrowed.require_current()
        try:
            yield borrowed
        finally:
            borrowed.require_current()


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
