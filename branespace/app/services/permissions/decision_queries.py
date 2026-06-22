from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from branespace.app.services.plugin_runtime import load_plugin_runtime_providers
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.permissions.store import (
    PermissionGrantReadError,
    read_permission_grants,
)
from branespace.kernel.domain.permissions import PermissionRequest, require_non_empty
from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry
from branespace.kernel.services.permissions.broker import PermissionBroker

from .dtos import PermissionDecisionInspectionResult


@dataclass(frozen=True)
class ProviderDiagnostics:
    status: str
    count: int
    provider_id: str | None
    provider_plugin_id: str | None
    risk_class: str | None

    @staticmethod
    def none() -> ProviderDiagnostics:
        return ProviderDiagnostics(
            status="none",
            count=0,
            provider_id=None,
            provider_plugin_id=None,
            risk_class=None,
        )


def inspect_permission_decision(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    plugin_source_roots: Iterable[Path] = (),
) -> PermissionDecisionInspectionResult:
    require_non_empty("caller_plugin_id", caller_plugin_id)
    require_non_empty("capability_name", capability_name)

    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return unavailable_result(
            app_home=app_home,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            database_error="database missing",
            runtime_lifecycle_error=None,
            runtime_activation_error=None,
            source_error_count=0,
            source_conflict_count=0,
            diagnostics=ProviderDiagnostics.none(),
            caller_active=False,
            caller_declares_capability=False,
        )

    runtime_result = load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=plugin_source_roots,
    )
    diagnostics = provider_diagnostics(
        runtime_result.active_capabilities,
        capability_name=capability_name,
    )
    caller_active = runtime_result.active_capabilities.has_plugin(caller_plugin_id)
    caller_declares_capability = runtime_result.active_capabilities.plugin_requires(
        caller_plugin_id,
        capability_name,
    )

    if runtime_result.lifecycle_error is not None or runtime_result.activation_error is not None:
        return unavailable_result(
            app_home=app_home,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            database_error=None,
            runtime_lifecycle_error=runtime_result.lifecycle_error,
            runtime_activation_error=runtime_result.activation_error,
            source_error_count=runtime_result.source_error_count,
            source_conflict_count=runtime_result.source_conflict_count,
            diagnostics=diagnostics,
            caller_active=caller_active,
            caller_declares_capability=caller_declares_capability,
        )

    try:
        grants = tuple(record.to_grant() for record in read_permission_grants(db_path))
    except PermissionGrantReadError as exc:
        return unavailable_result(
            app_home=app_home,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            database_error=str(exc),
            runtime_lifecycle_error=None,
            runtime_activation_error=None,
            source_error_count=runtime_result.source_error_count,
            source_conflict_count=runtime_result.source_conflict_count,
            diagnostics=diagnostics,
            caller_active=caller_active,
            caller_declares_capability=caller_declares_capability,
        )

    request = PermissionRequest(
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
    )
    decision = PermissionBroker(
        active_capabilities=runtime_result.active_capabilities,
        grants=grants,
    ).decide(request)

    return PermissionDecisionInspectionResult(
        app_home=app_home,
        database_error=None,
        runtime_lifecycle_error=None,
        runtime_activation_error=None,
        source_error_count=runtime_result.source_error_count,
        source_conflict_count=runtime_result.source_conflict_count,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        decision_available=True,
        allowed=decision.allowed,
        reason=decision.reason,
        provider_status=diagnostics.status,
        provider_count=diagnostics.count,
        provider_id=diagnostics.provider_id,
        provider_plugin_id=diagnostics.provider_plugin_id,
        risk_class=diagnostics.risk_class,
        caller_active=caller_active,
        caller_declares_capability=caller_declares_capability,
    )


def provider_diagnostics(
    active_capabilities: ActiveCapabilityRegistry,
    *,
    capability_name: str,
) -> ProviderDiagnostics:
    descriptors = active_capabilities.descriptors_for(capability_name)
    if not descriptors:
        return ProviderDiagnostics.none()
    if len(descriptors) > 1:
        return ProviderDiagnostics(
            status="ambiguous",
            count=len(descriptors),
            provider_id=None,
            provider_plugin_id=None,
            risk_class=None,
        )

    descriptor = descriptors[0]
    return ProviderDiagnostics(
        status="unambiguous",
        count=1,
        provider_id=descriptor.provider_id,
        provider_plugin_id=descriptor.provider_plugin_id,
        risk_class=descriptor.risk_class.value,
    )


def unavailable_result(
    *,
    app_home: Path,
    caller_plugin_id: str,
    capability_name: str,
    database_error: str | None,
    runtime_lifecycle_error: str | None,
    runtime_activation_error: str | None,
    source_error_count: int,
    source_conflict_count: int,
    diagnostics: ProviderDiagnostics,
    caller_active: bool,
    caller_declares_capability: bool,
) -> PermissionDecisionInspectionResult:
    return PermissionDecisionInspectionResult(
        app_home=app_home,
        database_error=database_error,
        runtime_lifecycle_error=runtime_lifecycle_error,
        runtime_activation_error=runtime_activation_error,
        source_error_count=source_error_count,
        source_conflict_count=source_conflict_count,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        decision_available=False,
        allowed=None,
        reason=None,
        provider_status=diagnostics.status,
        provider_count=diagnostics.count,
        provider_id=diagnostics.provider_id,
        provider_plugin_id=diagnostics.provider_plugin_id,
        risk_class=diagnostics.risk_class,
        caller_active=caller_active,
        caller_declares_capability=caller_declares_capability,
    )
