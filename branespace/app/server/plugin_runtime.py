from __future__ import annotations

from branespace.app.services.plugin_runtime import PluginRuntimeInspectionResult
from branespace.surfaces.http.contracts.plugins import (
    ActiveProviderRuntimeProjection,
    AppLifecycleHookRuntimeProjection,
    PluginRuntimeInspectionProjection,
    PluginRuntimeLoadProjection,
)


class AppPluginRuntimeInspectionReader:
    def __init__(
        self,
        *,
        runtime_inspection: PluginRuntimeInspectionResult,
    ) -> None:
        self._runtime_inspection = runtime_inspection

    def inspect_runtime(self) -> PluginRuntimeInspectionProjection:
        return plugin_runtime_inspection_projection_from_result(self._runtime_inspection)


def plugin_runtime_inspection_projection_from_result(
    result: PluginRuntimeInspectionResult,
) -> PluginRuntimeInspectionProjection:
    return PluginRuntimeInspectionProjection(
        source_roots=tuple(str(root) for root in result.source_roots),
        source_error_count=result.source_error_count,
        source_conflict_count=result.source_conflict_count,
        lifecycle_error=result.lifecycle_error,
        activation_error=result.activation_error,
        loaded_plugin_count=result.loaded_plugin_count,
        skipped_not_activated_count=result.skipped_not_activated_count,
        skipped_no_runtime_entrypoint_count=result.skipped_no_runtime_entrypoint_count,
        failed_import_count=result.failed_import_count,
        failed_entrypoint_count=result.failed_entrypoint_count,
        failed_provider_validation_count=result.failed_provider_validation_count,
        active_provider_count=result.active_provider_count,
        app_lifecycle_hook_count=result.app_lifecycle_hook_count,
        plugin_results=tuple(
            PluginRuntimeLoadProjection(
                plugin_id=plugin_result.plugin_id,
                state=plugin_result.state.value,
                detail=plugin_result.detail,
                provider_ids=plugin_result.provider_ids,
            )
            for plugin_result in result.plugin_results
        ),
        active_providers=tuple(
            ActiveProviderRuntimeProjection(
                provider_id=provider.provider_id,
                provider_plugin_id=provider.provider_plugin_id,
                capability_name=provider.capability_name,
                risk_class=provider.risk_class,
            )
            for provider in result.active_providers
        ),
        app_lifecycle_hooks=tuple(
            AppLifecycleHookRuntimeProjection(
                hook_id=hook.hook_id,
                hook_plugin_id=hook.hook_plugin_id,
                signal_name=hook.signal_name,
            )
            for hook in result.app_lifecycle_hooks
        ),
    )
