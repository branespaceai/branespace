from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from .commands import (
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
    runtime_inspection_from_loading_result,
)
from .dtos import PluginRuntimeInspectionResult
from .lifecycle import AppLifecycleSignalDeliveryResult, deliver_app_lifecycle_ready


@dataclass
class MountedPluginRuntime:
    _loading_result: PluginRuntimeLoadingResult
    _runtime_inspection: PluginRuntimeInspectionResult
    _app_lifecycle_ready_delivery: AppLifecycleSignalDeliveryResult | None = field(
        default=None,
        init=False,
    )

    @property
    def runtime_inspection(self) -> PluginRuntimeInspectionResult:
        return self._runtime_inspection

    @property
    def started(self) -> bool:
        return self._app_lifecycle_ready_delivery is not None

    @property
    def app_lifecycle_ready_delivery(self) -> AppLifecycleSignalDeliveryResult | None:
        return self._app_lifecycle_ready_delivery

    def start(self) -> AppLifecycleSignalDeliveryResult:
        if self._app_lifecycle_ready_delivery is None:
            self._app_lifecycle_ready_delivery = deliver_app_lifecycle_ready(
                self._loading_result,
            )
        return self._app_lifecycle_ready_delivery


def mount_plugin_runtime(
    *,
    loading_result: PluginRuntimeLoadingResult,
    source_roots: Iterable[Path],
) -> MountedPluginRuntime:
    return MountedPluginRuntime(
        _loading_result=loading_result,
        _runtime_inspection=runtime_inspection_from_loading_result(
            loading_result,
            source_roots=source_roots,
        ),
    )


def load_and_mount_plugin_runtime(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
) -> MountedPluginRuntime:
    source_roots = tuple(plugin_source_roots)
    return mount_plugin_runtime(
        loading_result=load_plugin_runtime_providers(
            home=home,
            plugin_source_roots=source_roots,
        ),
        source_roots=source_roots,
    )
