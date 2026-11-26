from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING, NoReturn

from branespace.app.runtime.storage.selection import SelectedCoreStorage, close_selected_storage
from branespace.app.services.governance.authorizations.lifecycle.refresh_waiters import (
    OAuthRefreshCoordinator,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.ports.extensions.runtime_storage import PluginRuntimeStorageProvider
from branespace.kernel.ports.memory.native_vector_layouts import MemoryNativeVectorLayoutProvisioner
from branespace.kernel.ports.substrate.native_stats import NativeStatsRepository

from ..computer.computer_mounts import (
    MountedComputerResourceCatalog,
    mount_computer_resources,
)
from ..computer.computer_stop_evidence import _MountedComputerResourceCatalogStopOwner
from ..loading.dtos import (
    AppLifecycleHookDeliveryInspectionResult,
    AppLifecycleSignalDeliveryInspectionResult,
    PluginRuntimeInspectionResult,
)
from ..loading.queries import (
    PluginRuntimeLoadingResult,
    runtime_inspection_from_loading_result,
)
from ..loading.runtime_loading import load_plugin_runtime_providers
from .lifecycle import (
    AppLifecycleSignalDeliveryResult,
    PluginRuntimeObservationRecorder,
    deliver_app_lifecycle_ready,
)
from .scopes import (
    PluginRuntimeOperationScope,
    PluginRuntimeOperationScopeRegistry,
    _mint_plugin_runtime_stop_evidence,
    _PluginRuntimeStopEvidence,
    _require_plugin_runtime_stop_evidence,
)

_RUNTIME_STOP_BINDING_GUARD = object()
_RUNTIME_STOP_UNAVAILABLE = "mounted plugin runtime stop evidence is unavailable."

if TYPE_CHECKING:
    from branespace.app.services.agents.tools.preparation.index import (
        ProfilePreparationIndex,
    )


def _profile_generation_current(mounted, generation):
    return (
        mounted.loading_result_for_host(
            app_home=mounted._host_identity.app_home,
            source_roots=mounted._host_identity.source_roots,
        )
        is generation
    )


_PROFILE_GENERATION_CURRENT = _profile_generation_current


class _MountedPluginRuntimeStopBinding:
    """Exact runtime generation retained before selected cleanup can begin."""

    __slots__ = (
        "_catalog",
        "_catalog_stop_owner",
        "_operation_scope_registry",
        "_runtime",
        "_runtime_scope",
        "_runtime_seal",
    )
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        runtime: MountedPluginRuntime,
        runtime_seal: object,
        operation_scope_registry: PluginRuntimeOperationScopeRegistry,
        catalog: MountedComputerResourceCatalog,
        catalog_stop_owner: _MountedComputerResourceCatalogStopOwner,
        runtime_scope: PluginRuntimeOperationScope,
    ) -> None:
        if (
            _guard is not _RUNTIME_STOP_BINDING_GUARD
            or runtime_seal is not runtime._stop_token
            or type(operation_scope_registry) is not PluginRuntimeOperationScopeRegistry
            or type(catalog) is not MountedComputerResourceCatalog
            or type(catalog_stop_owner) is not _MountedComputerResourceCatalogStopOwner
            or type(runtime_scope) is not PluginRuntimeOperationScope
            or runtime_scope.active is not True
        ):
            del (
                _guard,
                runtime,
                runtime_seal,
                operation_scope_registry,
                catalog,
                catalog_stop_owner,
                runtime_scope,
            )
            raise TypeError(_RUNTIME_STOP_UNAVAILABLE) from None
        object.__setattr__(self, "_runtime", runtime)
        object.__setattr__(self, "_runtime_seal", runtime_seal)
        object.__setattr__(self, "_operation_scope_registry", operation_scope_registry)
        object.__setattr__(self, "_catalog", catalog)
        object.__setattr__(self, "_catalog_stop_owner", catalog_stop_owner)
        object.__setattr__(self, "_runtime_scope", runtime_scope)

    def __copy__(self) -> NoReturn:
        raise TypeError(_RUNTIME_STOP_UNAVAILABLE) from None

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError(_RUNTIME_STOP_UNAVAILABLE) from None

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError(_RUNTIME_STOP_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<mounted plugin runtime stop binding>"

    def __setattr__(self, name: str, value: object) -> NoReturn:
        del name, value
        raise AttributeError(_RUNTIME_STOP_UNAVAILABLE) from None


@dataclass(frozen=True, slots=True, repr=False)
class _MountedPluginRuntimeHostIdentity:
    app_home: Path
    source_roots: tuple[Path, ...]

    def __repr__(self) -> str:
        return "<mounted plugin runtime host identity>"


@dataclass
class MountedPluginRuntime:
    _loading_result: PluginRuntimeLoadingResult
    _runtime_inspection: PluginRuntimeInspectionResult
    _host_identity: _MountedPluginRuntimeHostIdentity = field(repr=False)
    _computer_resources: MountedComputerResourceCatalog = field(
        repr=False,
        compare=False,
    )
    _operation_scope_registry: PluginRuntimeOperationScopeRegistry = field(
        repr=False,
        compare=False,
    )
    _observation_recorder: PluginRuntimeObservationRecorder | None = None
    _profile_preparations: tuple[PluginRuntimeLoadingResult, ProfilePreparationIndex] | None = (
        field(default=None, init=False, repr=False, compare=False)
    )
    _published_currentness: object | None = field(
        default=None, init=False, repr=False, compare=False
    )
    _profile_preparations_closed: bool = field(default=False, init=False, repr=False, compare=False)
    _oauth_refresh_coordinator: OAuthRefreshCoordinator = field(
        default_factory=OAuthRefreshCoordinator,
        init=False,
        repr=False,
        compare=False,
    )
    _app_lifecycle_ready_delivery: AppLifecycleSignalDeliveryResult | None = field(
        default=None,
        init=False,
    )
    _start_lock: asyncio.Lock = field(
        default_factory=asyncio.Lock,
        init=False,
        repr=False,
        compare=False,
    )
    _stop_lock: RLock = field(
        default_factory=RLock,
        init=False,
        repr=False,
        compare=False,
    )
    _generation_lock: RLock = field(
        default_factory=RLock,
        init=False,
        repr=False,
        compare=False,
    )
    _stop_token: object = field(default_factory=object, init=False, repr=False, compare=False)
    _stop_evidence: _PluginRuntimeStopEvidence | None = field(
        default=None,
        init=False,
        repr=False,
        compare=False,
    )
    _stop_binding: _MountedPluginRuntimeStopBinding | None = field(
        default=None,
        init=False,
        repr=False,
        compare=False,
    )
    _stop_receipt: (
        tuple[
            _MountedPluginRuntimeStopBinding,
            _PluginRuntimeStopEvidence,
            _PluginRuntimeStopEvidence,
        ]
        | None
    ) = field(
        default=None,
        init=False,
        repr=False,
        compare=False,
    )

    _owned_storage: SelectedCoreStorage | None = field(default=None, init=False, repr=False)

    def __post_init__(self):
        # Generation expansion borrows the initial selected owner. Keep its
        # lifetime with the mount even after its loading result is replaced.
        self._owned_storage = self._loading_result._owned_storage

    def _close_owned_storage(self, *, error: BaseException | None = None) -> None:
        with self._stop_lock:
            if self._owned_storage is not None:
                try:
                    self._owned_storage.close()
                except BaseException:
                    if error is None:
                        raise
                    error.add_note("Selected storage cleanup could not be confirmed.")
                else:
                    self._owned_storage = None

    @property
    def runtime_inspection(self) -> PluginRuntimeInspectionResult:
        with self._generation_lock:
            inspection = self._runtime_inspection
        return replace(
            inspection,
            started=self.started,
            app_lifecycle_ready_delivery=lifecycle_signal_delivery_inspection_result(
                self._app_lifecycle_ready_delivery,
            ),
        )

    @property
    def loading_result(self) -> PluginRuntimeLoadingResult:
        with self._generation_lock:
            return self._loading_result

    @property
    def profile_preparations(self) -> ProfilePreparationIndex:
        """Share configuration across Save/review/Send, never operation custody."""
        from branespace.app.services.agents.tools.preparation.index import (
            ProfilePreparationIndex,
        )

        previous = None
        with self._generation_lock:
            if self._profile_preparations_closed:
                raise RuntimeError("profile_preparation_owner_closed")
            generation = self._loading_result
            retained = self._profile_preparations
            if retained is None or retained[0] is not generation:
                index = ProfilePreparationIndex(
                    self._host_identity.app_home,
                    storage_provider=(
                        None
                        if generation._publication_metadata is None
                        else generation._publication_metadata.storage_provider
                    ),
                    is_current=partial(_profile_generation_current, self, generation),
                )
                self._profile_preparations = (generation, index)
                previous = retained
            else:
                index = retained[1]
        # Keep generation/index lock ordering acyclic during publication.
        if previous is not None:
            previous[1].close()
        return index

    def _close_profile_preparations(self) -> None:
        from .mounted_currentness import _PublishedCurrentness

        with self._generation_lock:
            self._profile_preparations_closed = True
            retained = self._profile_preparations
            published = self._published_currentness
        try:
            if retained is not None:
                retained[1].close()
        finally:
            if type(published) is _PublishedCurrentness:
                published.close()

    @property
    def computer_resources(self) -> MountedComputerResourceCatalog:
        with self._generation_lock:
            return self._computer_resources

    def loading_result_for_host(
        self,
        *,
        app_home: Path,
        source_roots: tuple[Path, ...],
    ) -> PluginRuntimeLoadingResult | None:
        """Return this generation only for its exact resolved host composition."""
        if not self._matches_host_identity(
            app_home=app_home,
            source_roots=source_roots,
        ):
            return None
        with self._generation_lock:
            return self._loading_result

    def _publish_bounded_onboarding_expansion(
        self,
        *,
        expected_loading_result: PluginRuntimeLoadingResult,
        candidate_loading_result: PluginRuntimeLoadingResult,
    ) -> bool:
        """Publish one already-validated monotonic onboarding generation."""

        if (
            type(expected_loading_result) is not PluginRuntimeLoadingResult
            or type(candidate_loading_result) is not PluginRuntimeLoadingResult
        ):
            raise RuntimeError("bounded onboarding runtime expansion is unavailable.")
        scope = self.open_operation_scope()
        try:

            def publish() -> bool:
                with self._generation_lock:
                    if self._loading_result is not expected_loading_result:
                        return False
                    candidate_inspection = runtime_inspection_from_loading_result(
                        candidate_loading_result,
                        source_roots=self._runtime_inspection.source_roots,
                    )
                    self._runtime_inspection = candidate_inspection
                    self._loading_result = candidate_loading_result
                    return True

            published = scope._run_while_active(publish)
            if type(published) is not bool:
                raise RuntimeError("bounded onboarding runtime expansion is unavailable.")
            return published
        finally:
            scope.revoke()

    def _publish_standard_onboarding_foundation_expansion(
        self,
        *,
        expected_loading_result: PluginRuntimeLoadingResult,
        candidate_loading_result: PluginRuntimeLoadingResult,
    ) -> bool:
        """Publish one validated empty-computer-to-standard resource generation."""

        if (
            type(expected_loading_result) is not PluginRuntimeLoadingResult
            or type(candidate_loading_result) is not PluginRuntimeLoadingResult
            or expected_loading_result.computer_provider_runtime_facets
        ):
            raise RuntimeError("standard onboarding runtime expansion is unavailable.")
        scope = self.open_operation_scope()
        candidate_catalog: MountedComputerResourceCatalog | None = None
        published = False
        prior_catalog: MountedComputerResourceCatalog | None = None
        try:
            with self._generation_lock:
                prior_catalog = self._computer_resources
            if prior_catalog.inspection_records(durable_quarantined_physical_resource_lock_ids=()):
                raise RuntimeError("standard onboarding runtime expansion is unavailable.")
            candidate_catalog = mount_computer_resources(
                app_home=self._host_identity.app_home,
                facets=candidate_loading_result.computer_provider_runtime_facets,
                operation_scope_registry=self._operation_scope_registry,
            )
            if not candidate_catalog.inspection_records(
                durable_quarantined_physical_resource_lock_ids=()
            ):
                raise RuntimeError("standard onboarding runtime expansion is unavailable.")

            def publish() -> bool:
                nonlocal published
                with self._generation_lock:
                    if (
                        self._loading_result is not expected_loading_result
                        or self._computer_resources is not prior_catalog
                    ):
                        return False
                    candidate_inspection = runtime_inspection_from_loading_result(
                        candidate_loading_result,
                        source_roots=self._runtime_inspection.source_roots,
                    )
                    self._runtime_inspection = candidate_inspection
                    self._computer_resources = candidate_catalog
                    self._loading_result = candidate_loading_result
                    published = True
                    return True

            result = scope._run_while_active(publish)
            if type(result) is not bool:
                raise RuntimeError("standard onboarding runtime expansion is unavailable.")
            if published:
                prior_catalog.stop()
            return result
        finally:
            if candidate_catalog is not None and not published:
                candidate_catalog.stop()
            scope.revoke()

    @property
    def started(self) -> bool:
        return self._app_lifecycle_ready_delivery is not None

    @property
    def app_lifecycle_ready_delivery(self) -> AppLifecycleSignalDeliveryResult | None:
        return self._app_lifecycle_ready_delivery

    def _matches_host_identity(
        self,
        *,
        app_home: Path,
        source_roots: tuple[Path, ...],
    ) -> bool:
        try:
            candidate = _MountedPluginRuntimeHostIdentity(
                app_home=resolve_home(app_home),
                source_roots=_canonical_source_roots(source_roots),
            )
        except Exception:
            return False
        return candidate == self._host_identity

    async def start(self) -> AppLifecycleSignalDeliveryResult:
        if self._app_lifecycle_ready_delivery is not None:
            return self._app_lifecycle_ready_delivery
        async with self._start_lock:
            if self._app_lifecycle_ready_delivery is None:
                with self._generation_lock:
                    loading_result = self._loading_result
                self._app_lifecycle_ready_delivery = await deliver_app_lifecycle_ready(
                    loading_result,
                    home=self._host_identity.app_home,
                    observation_recorder=self._observation_recorder,
                    storage_provider=(
                        None
                        if loading_result._publication_metadata is None
                        else loading_result._publication_metadata.storage_provider
                    ),
                    expected_history=(
                        None
                        if loading_result._publication_metadata is None
                        else loading_result._publication_metadata.history
                    ),
                )
            return self._app_lifecycle_ready_delivery

    def open_operation_scope(self) -> PluginRuntimeOperationScope:
        return self._operation_scope_registry.open_scope()

    async def stop(self) -> None:
        scopes_stopped = False
        try:
            try:
                self._operation_scope_registry.stop()
                scopes_stopped = True
            finally:
                try:
                    self._close_profile_preparations()
                finally:
                    self._computer_resources.stop()
        except BaseException as error:
            if scopes_stopped:
                self._close_owned_storage(error=error)
            raise
        self._close_owned_storage()

    def _open_stop_binding(self) -> _MountedPluginRuntimeStopBinding:
        with self._stop_lock:
            binding = self._stop_binding
            if binding is not None:
                _require_mounted_plugin_runtime_stop_binding(
                    mounted_runtime=self,
                    binding=binding,
                )
                return binding
            operation_scope_registry = self._operation_scope_registry
            catalog = self._computer_resources
            catalog_stop_owner = catalog._open_stop_owner(
                operation_scope_registry=operation_scope_registry,
            )
            runtime_scope = operation_scope_registry.open_scope()
            binding = _MountedPluginRuntimeStopBinding(
                _guard=_RUNTIME_STOP_BINDING_GUARD,
                runtime=self,
                runtime_seal=self._stop_token,
                operation_scope_registry=operation_scope_registry,
                catalog=catalog,
                catalog_stop_owner=catalog_stop_owner,
                runtime_scope=runtime_scope,
            )
            self._stop_binding = binding
            return binding

    async def _stop_with_evidence(
        self,
        *,
        binding: _MountedPluginRuntimeStopBinding,
    ) -> _PluginRuntimeStopEvidence | None:
        _require_mounted_plugin_runtime_stop_binding(
            mounted_runtime=self,
            binding=binding,
        )
        with self._stop_lock:
            existing = self._stop_evidence
            if existing is not None:
                _require_mounted_plugin_runtime_stop_evidence(
                    mounted_runtime=self,
                    binding=binding,
                    evidence=existing,
                )
                return existing
            receipt = self._stop_receipt
        if receipt is None:
            scope_evidence = None
            catalog_evidence = None
            try:
                try:
                    scope_evidence = binding._operation_scope_registry._stop_with_evidence(
                        expected_inactive_scope=binding._runtime_scope,
                    )
                finally:
                    try:
                        self._close_profile_preparations()
                    finally:
                        catalog_evidence = binding._catalog._stop_with_evidence(
                            stop_owner=binding._catalog_stop_owner,
                        )
            except BaseException as error:
                if scope_evidence is not None and catalog_evidence is not None:
                    self._close_owned_storage(error=error)
                raise
            if catalog_evidence is None:
                return None
            receipt = (binding, scope_evidence, catalog_evidence)
            with self._stop_lock:
                retained_receipt = self._stop_receipt
                if retained_receipt is None:
                    self._stop_receipt = receipt
                elif any(
                    retained is not supplied
                    for retained, supplied in zip(retained_receipt, receipt, strict=True)
                ):
                    raise RuntimeError(_RUNTIME_STOP_UNAVAILABLE) from None
                else:
                    receipt = retained_receipt
        _require_mounted_plugin_runtime_stop_receipt(
            mounted_runtime=self,
            binding=binding,
            receipt=receipt,
        )
        self._close_owned_storage()
        with self._stop_lock:
            existing = self._stop_evidence
            if existing is None:
                evidence = _mint_plugin_runtime_stop_evidence(
                    owner_seal=self._stop_token,
                )
                self._stop_evidence = evidence
                return evidence
            _require_mounted_plugin_runtime_stop_evidence(
                mounted_runtime=self,
                binding=binding,
                evidence=existing,
            )
            return existing


_PROFILE_GENERATION_DISPATCH = tuple(
    (name, MountedPluginRuntime.__dict__[name])
    for name in ("loading_result_for_host", "_matches_host_identity", "open_operation_scope")
)


def _require_mounted_plugin_runtime_stop_binding(
    *,
    mounted_runtime: object,
    binding: object,
) -> None:
    if (
        type(mounted_runtime) is not MountedPluginRuntime
        or type(binding) is not _MountedPluginRuntimeStopBinding
        or binding is not mounted_runtime._stop_binding
        or binding._runtime is not mounted_runtime
        or binding._runtime_seal is not mounted_runtime._stop_token
    ):
        raise RuntimeError(_RUNTIME_STOP_UNAVAILABLE) from None


def _require_mounted_plugin_runtime_stop_scope(
    *,
    mounted_runtime: object,
    binding: object,
) -> PluginRuntimeOperationScope:
    _require_mounted_plugin_runtime_stop_binding(
        mounted_runtime=mounted_runtime,
        binding=binding,
    )
    scope = binding._runtime_scope
    if scope.active is not True:
        raise RuntimeError(_RUNTIME_STOP_UNAVAILABLE) from None
    return scope


def _require_mounted_plugin_runtime_stop_receipt(
    *,
    mounted_runtime: MountedPluginRuntime,
    binding: _MountedPluginRuntimeStopBinding,
    receipt: object,
) -> None:
    if (
        type(receipt) is not tuple
        or len(receipt) != 3
        or receipt is not mounted_runtime._stop_receipt
        or receipt[0] is not binding
    ):
        raise RuntimeError(_RUNTIME_STOP_UNAVAILABLE) from None
    binding._operation_scope_registry._require_stop_evidence(
        receipt[1],
        expected_inactive_scope=binding._runtime_scope,
    )
    binding._catalog._require_stop_evidence(
        stop_owner=binding._catalog_stop_owner,
        evidence=receipt[2],
    )


def _require_mounted_plugin_runtime_stop_evidence(
    *,
    mounted_runtime: object,
    binding: object,
    evidence: object,
) -> None:
    _require_mounted_plugin_runtime_stop_binding(
        mounted_runtime=mounted_runtime,
        binding=binding,
    )
    with mounted_runtime._stop_lock:
        if evidence is not mounted_runtime._stop_evidence:
            raise RuntimeError(_RUNTIME_STOP_UNAVAILABLE) from None
        _require_plugin_runtime_stop_evidence(
            evidence,
            owner_seal=mounted_runtime._stop_token,
        )
        receipt = mounted_runtime._stop_receipt
    _require_mounted_plugin_runtime_stop_receipt(
        mounted_runtime=mounted_runtime,
        binding=binding,
        receipt=receipt,
    )


def mount_plugin_runtime(
    *,
    home: Path | None,
    loading_result: PluginRuntimeLoadingResult,
    source_roots: Iterable[Path],
    observation_recorder: PluginRuntimeObservationRecorder | None = None,
) -> MountedPluginRuntime:
    app_home = resolve_home(home)
    source_root_snapshot = _snapshot_source_roots(source_roots)
    canonical_source_roots = _canonical_source_roots(source_root_snapshot)
    operation_scope_registry = PluginRuntimeOperationScopeRegistry()
    return MountedPluginRuntime(
        _loading_result=loading_result,
        _runtime_inspection=runtime_inspection_from_loading_result(
            loading_result,
            source_roots=source_root_snapshot,
        ),
        _host_identity=_MountedPluginRuntimeHostIdentity(
            app_home=app_home,
            source_roots=canonical_source_roots,
        ),
        _computer_resources=mount_computer_resources(
            app_home=app_home,
            facets=loading_result.computer_provider_runtime_facets,
            operation_scope_registry=operation_scope_registry,
        ),
        _observation_recorder=observation_recorder,
        _operation_scope_registry=operation_scope_registry,
    )


def load_and_mount_plugin_runtime(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    observation_recorder: PluginRuntimeObservationRecorder | None = None,
    storage_provider: PluginRuntimeStorageProvider | None = None,
    native_stats_repository: NativeStatsRepository | None = None,
    memory_native_vector_layouts: MemoryNativeVectorLayoutProvisioner | None = None,
) -> MountedPluginRuntime:
    app_home = resolve_home(home)
    source_roots = _snapshot_source_roots(plugin_source_roots)
    loaded = load_plugin_runtime_providers(
        storage_provider=storage_provider,
        native_stats_repository=native_stats_repository,
        memory_native_vector_layouts=memory_native_vector_layouts,
        home=app_home,
        plugin_source_roots=source_roots,
    )
    try:
        return mount_plugin_runtime(
            home=app_home,
            loading_result=loaded,
            source_roots=source_roots,
            observation_recorder=observation_recorder,
        )
    except BaseException as error:
        close_selected_storage(loaded, error=error)
        raise


def current_runtime_loading_result(
    source: PluginRuntimeLoadingResult | MountedPluginRuntime,
) -> PluginRuntimeLoadingResult:
    """Capture one immutable runtime snapshot from a static or mounted source."""

    if type(source) is PluginRuntimeLoadingResult:
        return source
    if type(source) is MountedPluginRuntime:
        return source.loading_result
    raise TypeError("plugin runtime snapshot is unavailable.")


def _snapshot_source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(source_roots, str | bytes | Path):
        raise ValueError("Plugin runtime mount unavailable.")
    try:
        return tuple(Path(root).expanduser() for root in source_roots)
    except Exception:
        raise ValueError("Plugin runtime mount unavailable.") from None


def _canonical_source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(source_roots, str | bytes | Path):
        raise ValueError("Plugin runtime mount unavailable.")
    try:
        return tuple(Path(root).expanduser().resolve() for root in source_roots)
    except Exception:
        raise ValueError("Plugin runtime mount unavailable.") from None


def lifecycle_signal_delivery_inspection_result(
    delivery: AppLifecycleSignalDeliveryResult | None,
) -> AppLifecycleSignalDeliveryInspectionResult | None:
    if delivery is None:
        return None
    return AppLifecycleSignalDeliveryInspectionResult(
        signal_name=delivery.signal_name,
        delivered_count=delivery.delivered_count,
        skipped_count=delivery.skipped_count,
        failed_count=delivery.failed_count,
        hook_results=tuple(
            AppLifecycleHookDeliveryInspectionResult(
                hook_id=result.hook_id,
                hook_plugin_id=result.hook_plugin_id,
                signal_name=result.signal_name,
                state=result.state.value,
                detail=result.detail,
            )
            for result in delivery.hook_results
        ),
    )
