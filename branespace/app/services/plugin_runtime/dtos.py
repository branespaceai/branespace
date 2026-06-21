from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

APP_LIFECYCLE_READY_SIGNAL = "app.lifecycle.ready"
PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE = "kernel.plugin.runtime.observation.recorded"
PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE = "kernel.plugins.runtime"


class PluginRuntimeLoadState(StrEnum):
    LOADED = "loaded"
    SKIPPED_NOT_ACTIVATED = "skipped_not_activated"
    SKIPPED_NO_RUNTIME_ENTRYPOINT = "skipped_no_runtime_entrypoint"
    FAILED_IMPORT = "failed_import"
    FAILED_ENTRYPOINT = "failed_entrypoint"
    FAILED_PROVIDER_VALIDATION = "failed_provider_validation"


@dataclass(frozen=True)
class AppLifecycleHookDescriptor:
    hook_id: str
    hook_plugin_id: str
    signal_name: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "hook_id", require_non_empty("hook_id", self.hook_id))
        object.__setattr__(
            self,
            "hook_plugin_id",
            require_non_empty("hook_plugin_id", self.hook_plugin_id),
        )
        object.__setattr__(
            self,
            "signal_name",
            validate_app_lifecycle_signal(self.signal_name),
        )


@dataclass(frozen=True)
class AppLifecycleHookInspectionResult:
    hook_id: str
    hook_plugin_id: str
    signal_name: str


@dataclass(frozen=True)
class AppLifecycleHookDeliveryInspectionResult:
    hook_id: str
    hook_plugin_id: str
    signal_name: str
    state: str
    detail: str


@dataclass(frozen=True)
class AppLifecycleSignalDeliveryInspectionResult:
    signal_name: str
    delivered_count: int
    skipped_count: int
    failed_count: int
    hook_results: tuple[AppLifecycleHookDeliveryInspectionResult, ...]


@dataclass(frozen=True)
class PluginRuntimeObservationResult:
    event_id: str
    sequence: int


@dataclass(frozen=True)
class PluginRuntimeLoadResult:
    plugin_id: str
    state: PluginRuntimeLoadState
    detail: str
    provider_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class ActiveProviderInspectionResult:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str


@dataclass(frozen=True)
class PluginRuntimeInspectionResult:
    source_roots: tuple[Path, ...]
    source_error_count: int
    source_conflict_count: int
    lifecycle_error: str | None
    activation_error: str | None
    plugin_results: tuple[PluginRuntimeLoadResult, ...]
    loaded_plugin_count: int
    skipped_not_activated_count: int
    skipped_no_runtime_entrypoint_count: int
    failed_import_count: int
    failed_entrypoint_count: int
    failed_provider_validation_count: int
    active_provider_count: int
    active_providers: tuple[ActiveProviderInspectionResult, ...]
    app_lifecycle_hook_count: int
    app_lifecycle_hooks: tuple[AppLifecycleHookInspectionResult, ...]
    started: bool = False
    app_lifecycle_ready_delivery: AppLifecycleSignalDeliveryInspectionResult | None = None


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise ValueError(f"{field_name} must not be empty or padded.")
    return value


def validate_app_lifecycle_signal(signal_name: str) -> str:
    signal_name = require_non_empty("signal_name", signal_name)
    if signal_name != APP_LIFECYCLE_READY_SIGNAL:
        raise ValueError("app lifecycle signal is not supported.")
    return signal_name
