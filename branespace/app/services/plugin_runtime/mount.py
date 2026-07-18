from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

from .commands import (
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
    runtime_inspection_from_loading_result,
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
from .scopes import PluginRuntimeOperationScope, PluginRuntimeOperationScopeRegistry


@dataclass
class MountedPluginRuntime:
    _loading_result: PluginRuntimeLoadingResult
    _runtime_inspection: PluginRuntimeInspectionResult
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
    _operation_scope_registry: PluginRuntimeOperationScopeRegistry = field(
        default_factory=PluginRuntimeOperationScopeRegistry,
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
    def started(self) -> bool:
        return self._app_lifecycle_ready_delivery is not None

    @property
    def app_lifecycle_ready_delivery(self) -> AppLifecycleSignalDeliveryResult | None:
        return self._app_lifecycle_ready_delivery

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
        self._operation_scope_registry.stop()


def mount_plugin_runtime(
    *,
    loading_result: PluginRuntimeLoadingResult,
    source_roots: Iterable[Path],
    observation_recorder: PluginRuntimeObservationRecorder | None = None,
) -> MountedPluginRuntime:
    return MountedPluginRuntime(
        _loading_result=loading_result,
        _runtime_inspection=runtime_inspection_from_loading_result(
            loading_result,
            source_roots=source_roots,
        ),
        _observation_recorder=observation_recorder,
    )


def load_and_mount_plugin_runtime(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    observation_recorder: PluginRuntimeObservationRecorder | None = None,
) -> MountedPluginRuntime:
    source_roots = tuple(plugin_source_roots)
    return mount_plugin_runtime(
        loading_result=load_plugin_runtime_providers(
            home=home,
            plugin_source_roots=source_roots,
        ),
        source_roots=source_roots,
        observation_recorder=observation_recorder,
    )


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
