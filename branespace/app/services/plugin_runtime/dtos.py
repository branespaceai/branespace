from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class PluginRuntimeLoadState(StrEnum):
    LOADED = "loaded"
    SKIPPED_NOT_ACTIVATED = "skipped_not_activated"
    SKIPPED_NO_RUNTIME_ENTRYPOINT = "skipped_no_runtime_entrypoint"
    FAILED_IMPORT = "failed_import"
    FAILED_ENTRYPOINT = "failed_entrypoint"
    FAILED_PROVIDER_VALIDATION = "failed_provider_validation"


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
