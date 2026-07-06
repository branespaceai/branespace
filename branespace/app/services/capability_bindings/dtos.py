from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class CapabilityBindingProviderResult:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str


@dataclass(frozen=True)
class CapabilityRoleBindingInspectionResult:
    capability_name: str
    required: bool
    requested_provider_id: str | None
    binding_state: str
    reason: str
    provider_count: int
    provider_omitted_count: int
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_capability_name: str | None
    selected_risk_class: str | None
    providers: tuple[CapabilityBindingProviderResult, ...]


@dataclass(frozen=True)
class CapabilityBindingInspectionResult:
    app_home: Path
    database_error: str | None
    runtime_lifecycle_error: str | None
    runtime_activation_error: str | None
    runtime_failed_import_count: int
    runtime_failed_entrypoint_count: int
    runtime_failed_provider_validation_count: int
    source_error_count: int
    source_conflict_count: int
    binding_available: bool
    plan_state: str | None
    reason: str | None
    binding_count: int
    bindings: tuple[CapabilityRoleBindingInspectionResult, ...]
