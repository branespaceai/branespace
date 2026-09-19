from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class CapabilityRouteProviderResult:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str


@dataclass(frozen=True)
class CapabilityRouteInspectionResult:
    app_home: Path
    database_error: str | None
    runtime_lifecycle_error: str | None
    runtime_activation_error: str | None
    runtime_failed_import_count: int
    runtime_failed_entrypoint_count: int
    runtime_failed_provider_validation_count: int
    source_error_count: int
    source_conflict_count: int
    capability_name: str
    requested_provider_id: str | None
    route_available: bool
    route_state: str | None
    reason: str | None
    provider_count: int
    provider_omitted_count: int
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_capability_name: str | None
    selected_risk_class: str | None
    providers: tuple[CapabilityRouteProviderResult, ...]
