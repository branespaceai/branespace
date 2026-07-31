from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home

from .computer_mounts import (
    MountedComputerResourceCatalog,
    mount_computer_resources,
)
from .dtos import (
    AppLifecycleHookDeliveryInspectionResult,
    AppLifecycleSignalDeliveryInspectionResult,
    PluginRuntimeInspectionResult,
)
from .lifecycle import (
    AppLifecycleSignalDeliveryResult,
    PluginRuntimeObservationRecorder,
    deliver_app_lifecycle_ready,
)
from .queries import (
    PluginRuntimeLoadingResult,
    runtime_inspection_from_loading_result,
)
from .runtime_loading import load_plugin_runtime_providers
from .scopes import PluginRuntimeOperationScope, PluginRuntimeOperationScopeRegistry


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

    @property
    def runtime_inspection(self) -> PluginRuntimeInspectionResult:
        return replace(
            self._runtime_inspection,
            started=self.started,
            app_lifecycle_ready_delivery=lifecycle_signal_delivery_inspection_result(
                self._app_lifecycle_ready_delivery,
            ),
        )

    @property
    def loading_result(self) -> PluginRuntimeLoadingResult:
        return self._loading_result

    @property
    def computer_resources(self) -> MountedComputerResourceCatalog:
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
        return self._loading_result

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
                self._app_lifecycle_ready_delivery = await deliver_app_lifecycle_ready(
                    self._loading_result,
                    observation_recorder=self._observation_recorder,
                )
            return self._app_lifecycle_ready_delivery

    def open_operation_scope(self) -> PluginRuntimeOperationScope:
        return self._operation_scope_registry.open_scope()

    async def stop(self) -> None:
        try:
            self._computer_resources.stop()
        finally:
            self._operation_scope_registry.stop()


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
) -> MountedPluginRuntime:
    app_home = resolve_home(home)
    source_roots = _snapshot_source_roots(plugin_source_roots)
    return mount_plugin_runtime(
        home=app_home,
        loading_result=load_plugin_runtime_providers(
            home=app_home,
            plugin_source_roots=source_roots,
        ),
        source_roots=source_roots,
        observation_recorder=observation_recorder,
    )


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
