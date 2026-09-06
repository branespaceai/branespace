from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class PluginRuntimeLoadProjection:
    plugin_id: str
    state: str
    detail: str
    provider_ids: tuple[str, ...]
    provider_handler_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class ActiveProviderRuntimeProjection:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str
    handler_registered: bool = False


@dataclass(frozen=True)
class ActivatedPluginRuntimeIdentityProjection:
    plugin_id: str
    manifest_digest: str
    runtime_artifact_revision: str | None


@dataclass(frozen=True)
class ProviderContractSidecarRuntimeProjection:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    activated_manifest_digest: str
    runtime_artifact_revision: str
    steward_plugin_id: str
    contract_id: str
    contract_digest: str


@dataclass(frozen=True)
class AppLifecycleHookRuntimeProjection:
    hook_id: str
    hook_plugin_id: str
    signal_name: str


@dataclass(frozen=True)
class AppLifecycleHookDeliveryRuntimeProjection:
    hook_id: str
    hook_plugin_id: str
    signal_name: str
    state: str
    detail: str


@dataclass(frozen=True)
class AppLifecycleSignalDeliveryRuntimeProjection:
    signal_name: str
    delivered_count: int
    skipped_count: int
    failed_count: int
    hook_results: tuple[AppLifecycleHookDeliveryRuntimeProjection, ...]


@dataclass(frozen=True)
class PluginRuntimeInspectionProjection:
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
    app_lifecycle_ready_delivery: AppLifecycleSignalDeliveryRuntimeProjection | None
    plugin_results: tuple[PluginRuntimeLoadProjection, ...]
    active_providers: tuple[ActiveProviderRuntimeProjection, ...]
    provider_contract_sidecars: tuple[ProviderContractSidecarRuntimeProjection, ...]
    activated_plugins: tuple[ActivatedPluginRuntimeIdentityProjection, ...]
    app_lifecycle_hooks: tuple[AppLifecycleHookRuntimeProjection, ...]


class PluginRuntimeInspectionReader(Protocol):
    def inspect_runtime(self) -> PluginRuntimeInspectionProjection: ...
