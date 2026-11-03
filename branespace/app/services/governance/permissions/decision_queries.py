from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    load_plugin_runtime_providers,
)
from branespace.app.services.governance.permissions.storage import (
    permission_storage_scope,
    read_permission_grants,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.permissions import (
    PermissionGrantStatus,
    PermissionRequest,
    require_non_empty,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.governance.permissions import PermissionGrantReadError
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


@dataclass(frozen=True)
class RuntimeFailureDiagnostics:
    failed_import_count: int
    failed_entrypoint_count: int
    failed_provider_validation_count: int

    @staticmethod
    def none() -> RuntimeFailureDiagnostics:
        return RuntimeFailureDiagnostics(
            failed_import_count=0,
            failed_entrypoint_count=0,
            failed_provider_validation_count=0,
        )

    @property
    def has_failures(self) -> bool:
        return (
            self.failed_import_count
            + self.failed_entrypoint_count
            + self.failed_provider_validation_count
        ) > 0


def inspect_permission_decision(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    plugin_source_roots: Iterable[Path] = (),
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
    storage_provider: ConversationStorageProvider | None = None,
) -> PermissionDecisionInspectionResult:
    require_non_empty("caller_plugin_id", caller_plugin_id)
    require_non_empty("capability_name", capability_name)
    try:
        with permission_storage_scope(
            home, storage_provider, runtime_loading_result=runtime_loading_result
        ) as provider:
            return _inspect_permission_decision(
                home=home,
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                plugin_source_roots=plugin_source_roots,
                runtime_loading_result=runtime_loading_result,
                storage_provider=provider,
            )
    except PermissionGrantReadError as error:
        return unavailable_result(
            app_home=resolve_home(home),
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            database_error=str(error),
            runtime_lifecycle_error=None,
            runtime_activation_error=None,
            runtime_failures=RuntimeFailureDiagnostics.none(),
            source_error_count=0,
            source_conflict_count=0,
            diagnostics=ProviderDiagnostics.none(),
            caller_active=False,
            caller_declares_capability=False,
        )


def _inspect_permission_decision(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    plugin_source_roots: Iterable[Path] = (),
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
    storage_provider: ConversationStorageProvider | None = None,
) -> PermissionDecisionInspectionResult:
    app_home = resolve_home(home)
    runtime_source_roots = tuple(plugin_source_roots)
    try:
        provider = storage_provider
        runtime_result = runtime_loading_result
        if runtime_result is None:
            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=runtime_source_roots,
                storage_provider=provider,
            )
    except (PermissionGrantReadError, PluginConfigurationStorageError) as exc:
        return unavailable_result(
            app_home=app_home,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            database_error=str(exc),
            runtime_lifecycle_error=None,
            runtime_activation_error=None,
            runtime_failures=RuntimeFailureDiagnostics.none(),
            source_error_count=0,
            source_conflict_count=0,
            diagnostics=ProviderDiagnostics.none(),
            caller_active=False,
            caller_declares_capability=False,
        )

    diagnostics = provider_diagnostics(
        runtime_result.active_capabilities,
        capability_name=capability_name,
    )
    runtime_failures = runtime_failure_diagnostics(runtime_result.plugin_results)
    caller_active = runtime_result.active_capabilities.has_plugin(caller_plugin_id)
    caller_declares_capability = runtime_result.active_capabilities.plugin_requires(
        caller_plugin_id,
        capability_name,
    )

    if (
        runtime_result.lifecycle_error is not None
        or runtime_result.activation_error is not None
        or runtime_failures.has_failures
    ):
        return unavailable_result(
            app_home=app_home,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            database_error=None,
            runtime_lifecycle_error=runtime_result.lifecycle_error,
            runtime_activation_error=runtime_result.activation_error,
            runtime_failures=runtime_failures,
            source_error_count=runtime_result.source_error_count,
            source_conflict_count=runtime_result.source_conflict_count,
            diagnostics=diagnostics,
            caller_active=caller_active,
            caller_declares_capability=caller_declares_capability,
        )

    try:
        grants = tuple(
            record.to_grant()
            for record in read_permission_grants(
                app_home,
                storage_provider=provider,
                runtime_loading_result=runtime_result,
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                status=PermissionGrantStatus.ACTIVE,
            )
        )
    except PermissionGrantReadError as exc:
        return unavailable_result(
            app_home=app_home,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            database_error=str(exc),
            runtime_lifecycle_error=None,
            runtime_activation_error=None,
            runtime_failures=runtime_failures,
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
    decision = decide_registered_permission(
        active_capabilities=runtime_result.active_capabilities,
        grants=grants,
        request=request,
    )

    return PermissionDecisionInspectionResult(
        app_home=app_home,
        database_error=None,
        runtime_lifecycle_error=None,
        runtime_activation_error=None,
        runtime_failed_import_count=runtime_failures.failed_import_count,
        runtime_failed_entrypoint_count=runtime_failures.failed_entrypoint_count,
        runtime_failed_provider_validation_count=runtime_failures.failed_provider_validation_count,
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


def decide_registered_permission(*, active_capabilities, request, grants=()):
    """Evaluate already composed contracts and grants without discovery or effects."""
    return PermissionBroker(active_capabilities=active_capabilities, grants=grants).decide(request)


def runtime_failure_diagnostics(
    plugin_results: Iterable[PluginRuntimeLoadResult],
) -> RuntimeFailureDiagnostics:
    results = tuple(plugin_results)
    return RuntimeFailureDiagnostics(
        failed_import_count=count_runtime_results(
            results,
            PluginRuntimeLoadState.FAILED_IMPORT,
        ),
        failed_entrypoint_count=count_runtime_results(
            results,
            PluginRuntimeLoadState.FAILED_ENTRYPOINT,
        ),
        failed_provider_validation_count=count_runtime_results(
            results,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        ),
    )


def count_runtime_results(
    plugin_results: Iterable[PluginRuntimeLoadResult],
    state: PluginRuntimeLoadState,
) -> int:
    return sum(1 for result in plugin_results if result.state is state)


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
    runtime_failures: RuntimeFailureDiagnostics,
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
        runtime_failed_import_count=runtime_failures.failed_import_count,
        runtime_failed_entrypoint_count=runtime_failures.failed_entrypoint_count,
        runtime_failed_provider_validation_count=runtime_failures.failed_provider_validation_count,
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
