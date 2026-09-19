from __future__ import annotations

from pydantic import BaseModel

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


class PluginRuntimeLoadResponse(BaseModel):
    plugin_id: str
    state: str
    detail: str
    provider_ids: tuple[str, ...]
    provider_handler_ids: tuple[str, ...]

    @classmethod
    def from_projection(
        cls,
        result: PluginRuntimeLoadProjection,
    ) -> PluginRuntimeLoadResponse:
        return cls(
            plugin_id=result.plugin_id,
            state=result.state,
            detail=result.detail,
            provider_ids=result.provider_ids,
            provider_handler_ids=result.provider_handler_ids,
        )


class ActiveProviderRuntimeResponse(BaseModel):
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str
    handler_registered: bool

    @classmethod
    def from_projection(
        cls,
        provider: ActiveProviderRuntimeProjection,
    ) -> ActiveProviderRuntimeResponse:
        return cls(
            provider_id=provider.provider_id,
            provider_plugin_id=provider.provider_plugin_id,
            capability_name=provider.capability_name,
            risk_class=provider.risk_class,
            handler_registered=provider.handler_registered,
        )


class ActivatedPluginRuntimeIdentityResponse(BaseModel):
    plugin_id: str
    manifest_digest: str
    runtime_artifact_revision: str | None

    @classmethod
    def from_projection(
        cls,
        identity: ActivatedPluginRuntimeIdentityProjection,
    ) -> ActivatedPluginRuntimeIdentityResponse:
        return cls(
            plugin_id=identity.plugin_id,
            manifest_digest=identity.manifest_digest,
            runtime_artifact_revision=identity.runtime_artifact_revision,
        )


class ProviderContractSidecarRuntimeResponse(BaseModel):
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    activated_manifest_digest: str
    runtime_artifact_revision: str
    steward_plugin_id: str
    contract_id: str
    contract_digest: str

    @classmethod
    def from_projection(
        cls,
        sidecar: ProviderContractSidecarRuntimeProjection,
    ) -> ProviderContractSidecarRuntimeResponse:
        return cls(
            provider_id=sidecar.provider_id,
            provider_plugin_id=sidecar.provider_plugin_id,
            capability_name=sidecar.capability_name,
            activated_manifest_digest=sidecar.activated_manifest_digest,
            runtime_artifact_revision=sidecar.runtime_artifact_revision,
            steward_plugin_id=sidecar.steward_plugin_id,
            contract_id=sidecar.contract_id,
            contract_digest=sidecar.contract_digest,
        )


class AppLifecycleHookRuntimeResponse(BaseModel):
    hook_id: str
    hook_plugin_id: str
    signal_name: str

    @classmethod
    def from_projection(
        cls,
        hook: AppLifecycleHookRuntimeProjection,
    ) -> AppLifecycleHookRuntimeResponse:
        return cls(
            hook_id=hook.hook_id,
            hook_plugin_id=hook.hook_plugin_id,
            signal_name=hook.signal_name,
        )


class AppLifecycleHookDeliveryRuntimeResponse(BaseModel):
    hook_id: str
    hook_plugin_id: str
    signal_name: str
    state: str
    detail: str

    @classmethod
    def from_projection(
        cls,
        result: AppLifecycleHookDeliveryRuntimeProjection,
    ) -> AppLifecycleHookDeliveryRuntimeResponse:
        return cls(
            hook_id=result.hook_id,
            hook_plugin_id=result.hook_plugin_id,
            signal_name=result.signal_name,
            state=result.state,
            detail=result.detail,
        )


class AppLifecycleSignalDeliveryRuntimeResponse(BaseModel):
    signal_name: str
    delivered_count: int
    skipped_count: int
    failed_count: int
    hook_results: tuple[AppLifecycleHookDeliveryRuntimeResponse, ...]

    @classmethod
    def from_projection(
        cls,
        delivery: AppLifecycleSignalDeliveryRuntimeProjection,
    ) -> AppLifecycleSignalDeliveryRuntimeResponse:
        return cls(
            signal_name=delivery.signal_name,
            delivered_count=delivery.delivered_count,
            skipped_count=delivery.skipped_count,
            failed_count=delivery.failed_count,
            hook_results=tuple(
                AppLifecycleHookDeliveryRuntimeResponse.from_projection(result)
                for result in delivery.hook_results
            ),
        )


class PluginRuntimeInspectionResponse(BaseModel):
    runtime_generation_id: str
    source_roots: tuple[str, ...]
    source_error_count: int
    source_conflict_count: int
    lifecycle_error: str | None
    activation_error: str | None
    loaded_plugin_count: int
    skipped_not_activated_count: int
    skipped_no_runtime_entrypoint_count: int
    failed_import_count: int
    failed_entrypoint_count: int
    failed_provider_validation_count: int
    active_provider_count: int
    provider_handler_count: int
    provider_contract_sidecar_count: int
    provider_contract_sidecar_omitted_count: int
    activated_plugin_count: int
    activated_plugin_omitted_count: int
    app_lifecycle_hook_count: int
    started: bool
    app_lifecycle_ready_delivery: AppLifecycleSignalDeliveryRuntimeResponse | None
    plugin_results: tuple[PluginRuntimeLoadResponse, ...]
    active_providers: tuple[ActiveProviderRuntimeResponse, ...]
    provider_contract_sidecars: tuple[ProviderContractSidecarRuntimeResponse, ...]
    activated_plugins: tuple[ActivatedPluginRuntimeIdentityResponse, ...]
    app_lifecycle_hooks: tuple[AppLifecycleHookRuntimeResponse, ...]

    @classmethod
    def from_projection(
        cls,
        projection: PluginRuntimeInspectionProjection,
    ) -> PluginRuntimeInspectionResponse:
        return cls(
            runtime_generation_id=projection.runtime_generation_id,
            source_roots=projection.source_roots,
            source_error_count=projection.source_error_count,
            source_conflict_count=projection.source_conflict_count,
            lifecycle_error=projection.lifecycle_error,
            activation_error=projection.activation_error,
            loaded_plugin_count=projection.loaded_plugin_count,
            skipped_not_activated_count=projection.skipped_not_activated_count,
            skipped_no_runtime_entrypoint_count=(projection.skipped_no_runtime_entrypoint_count),
            failed_import_count=projection.failed_import_count,
            failed_entrypoint_count=projection.failed_entrypoint_count,
            failed_provider_validation_count=projection.failed_provider_validation_count,
            active_provider_count=projection.active_provider_count,
            provider_handler_count=projection.provider_handler_count,
            provider_contract_sidecar_count=projection.provider_contract_sidecar_count,
            provider_contract_sidecar_omitted_count=(
                projection.provider_contract_sidecar_omitted_count
            ),
            activated_plugin_count=projection.activated_plugin_count,
            activated_plugin_omitted_count=projection.activated_plugin_omitted_count,
            app_lifecycle_hook_count=projection.app_lifecycle_hook_count,
            started=projection.started,
            app_lifecycle_ready_delivery=(
                AppLifecycleSignalDeliveryRuntimeResponse.from_projection(
                    projection.app_lifecycle_ready_delivery,
                )
                if projection.app_lifecycle_ready_delivery is not None
                else None
            ),
            plugin_results=tuple(
                PluginRuntimeLoadResponse.from_projection(result)
                for result in projection.plugin_results
            ),
            active_providers=tuple(
                ActiveProviderRuntimeResponse.from_projection(provider)
                for provider in projection.active_providers
            ),
            provider_contract_sidecars=tuple(
                ProviderContractSidecarRuntimeResponse.from_projection(sidecar)
                for sidecar in projection.provider_contract_sidecars
            ),
            activated_plugins=tuple(
                ActivatedPluginRuntimeIdentityResponse.from_projection(identity)
                for identity in projection.activated_plugins
            ),
            app_lifecycle_hooks=tuple(
                AppLifecycleHookRuntimeResponse.from_projection(hook)
                for hook in projection.app_lifecycle_hooks
            ),
        )
