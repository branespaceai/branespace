from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class CapabilityInvocationPreflightProviderResult:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str
    handler_registered: bool = False
    handler_accepts_context: bool = False


@dataclass(frozen=True)
class CapabilityInvocationPreflightInspectionResult:
    app_home: Path | None
    command_name: str
    command_origin: str
    command_allowed: bool
    command_reason: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    preflight_state: str
    preflight_reason: str
    admission_state: str | None
    admission_reason: str | None
    database_error: str | None
    grant_read_error: str | None
    runtime_lifecycle_error: str | None
    runtime_activation_error: str | None
    runtime_failed_import_count: int
    runtime_failed_entrypoint_count: int
    runtime_failed_provider_validation_count: int
    source_error_count: int
    source_conflict_count: int
    route_state: str | None
    route_reason: str | None
    provider_count: int
    provider_omitted_count: int
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_capability_name: str | None
    selected_risk_class: str | None
    permission_allowed: bool | None
    permission_reason: str | None
    caller_active: bool
    caller_declares_capability: bool
    providers: tuple[CapabilityInvocationPreflightProviderResult, ...]
    provider_handler_count: int = 0
    selected_provider_handler_registered: bool | None = None
    selected_provider_handler_accepts_context: bool | None = None
    handler_ready: bool | None = None
    runtime_loading_result: Any | None = field(default=None, repr=False, compare=False)
