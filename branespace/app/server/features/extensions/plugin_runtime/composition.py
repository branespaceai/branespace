from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from branespace.app.services.extensions.runtime import (
    AppLifecycleSignalDeliveryInspectionResult,
    MountedPluginRuntime,
    PluginRuntimeInspectionResult,
    PluginRuntimeLoadState,
    PluginRuntimeObservationResult,
    record_plugin_runtime_observation,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.surfaces.http.features.extensions.plugin_runtime.contracts import (
    ActivatedPluginRuntimeIdentityProjection,
    ActiveProviderRuntimeProjection,
    AppLifecycleHookDeliveryRuntimeProjection,
    AppLifecycleHookRuntimeProjection,
    AppLifecycleSignalDeliveryRuntimeProjection,
    PluginRuntimeInspectionProjection,
    PluginRuntimeLoadProjection,
    ProviderContractSidecarRuntimeProjection,
)


def runtime_loaded_plugin_ids(
    runtime_inspection: PluginRuntimeInspectionResult,
) -> tuple[str, ...]:
    return tuple(
        result.plugin_id
        for result in runtime_inspection.plugin_results
        if result.state is PluginRuntimeLoadState.LOADED
    )


class AppPluginRuntimeInspectionReader:
    def __init__(
        self,
        *,
        mounted_runtime: MountedPluginRuntime,
    ) -> None:
        self._mounted_runtime = mounted_runtime

    def inspect_runtime(self) -> PluginRuntimeInspectionProjection:
        return plugin_runtime_inspection_projection_from_result(
            self._mounted_runtime.runtime_inspection,
            runtime_generation_id=self._mounted_runtime.computer_resources.host_generation_id,
        )


class AppPluginRuntimeObservationRecorder:
    def __init__(self, *, storage_provider: ConversationStorageProvider) -> None:
        if storage_provider is None:
            raise TypeError("Runtime observation requires supplied storage.")
        self._storage_provider = storage_provider
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            session.require_coherent_read()
            self._history = session.history.require_current(session.admitted_history)

    def record_observation(
        self,
        *,
        plugin_id: str,
        hook_id: str,
        signal_name: str,
        kind: str,
        data: Mapping[str, Any],
    ) -> PluginRuntimeObservationResult:
        return record_plugin_runtime_observation(
            storage_provider=self._storage_provider,
            expected_history=self._history,
            plugin_id=plugin_id,
            hook_id=hook_id,
            signal_name=signal_name,
            kind=kind,
            data=data,
        )


def plugin_runtime_inspection_projection_from_result(
    result: PluginRuntimeInspectionResult,
    *,
    runtime_generation_id: str,
) -> PluginRuntimeInspectionProjection:
    return PluginRuntimeInspectionProjection(
        runtime_generation_id=runtime_generation_id,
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
        provider_handler_count=result.provider_handler_count,
        provider_contract_sidecar_count=result.provider_contract_sidecar_count,
        provider_contract_sidecar_omitted_count=(result.provider_contract_sidecar_omitted_count),
        activated_plugin_count=result.activated_plugin_count,
        activated_plugin_omitted_count=result.activated_plugin_omitted_count,
        app_lifecycle_hook_count=result.app_lifecycle_hook_count,
        started=result.started,
        app_lifecycle_ready_delivery=(
            app_lifecycle_signal_delivery_projection_from_result(
                result.app_lifecycle_ready_delivery
            )
        ),
        plugin_results=tuple(
            PluginRuntimeLoadProjection(
                plugin_id=plugin_result.plugin_id,
                state=plugin_result.state.value,
                detail=plugin_result.detail,
                provider_ids=plugin_result.provider_ids,
                provider_handler_ids=plugin_result.provider_handler_ids,
            )
            for plugin_result in result.plugin_results
        ),
        active_providers=tuple(
            ActiveProviderRuntimeProjection(
                provider_id=provider.provider_id,
                provider_plugin_id=provider.provider_plugin_id,
                capability_name=provider.capability_name,
                risk_class=provider.risk_class,
                handler_registered=provider.handler_registered,
            )
            for provider in result.active_providers
        ),
        provider_contract_sidecars=tuple(
            ProviderContractSidecarRuntimeProjection(
                provider_id=sidecar.provider_id,
                provider_plugin_id=sidecar.provider_plugin_id,
                capability_name=sidecar.capability_name,
                activated_manifest_digest=sidecar.activated_manifest_digest,
                runtime_artifact_revision=sidecar.runtime_artifact_revision,
                steward_plugin_id=sidecar.steward_plugin_id,
                contract_id=sidecar.contract_id,
                contract_digest=sidecar.contract_digest,
            )
            for sidecar in result.provider_contract_sidecars
        ),
        activated_plugins=tuple(
            ActivatedPluginRuntimeIdentityProjection(
                plugin_id=activated.plugin_id,
                manifest_digest=activated.manifest_digest,
                runtime_artifact_revision=activated.runtime_artifact_revision,
            )
            for activated in result.activated_plugins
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


def app_lifecycle_signal_delivery_projection_from_result(
    delivery: AppLifecycleSignalDeliveryInspectionResult | None,
) -> AppLifecycleSignalDeliveryRuntimeProjection | None:
    if delivery is None:
        return None
    return AppLifecycleSignalDeliveryRuntimeProjection(
        signal_name=delivery.signal_name,
        delivered_count=delivery.delivered_count,
        skipped_count=delivery.skipped_count,
        failed_count=delivery.failed_count,
        hook_results=tuple(
            AppLifecycleHookDeliveryRuntimeProjection(
                hook_id=result.hook_id,
                hook_plugin_id=result.hook_plugin_id,
                signal_name=result.signal_name,
                state=result.state,
                detail=result.detail,
            )
            for result in delivery.hook_results
        ),
    )
