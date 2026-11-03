from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    load_plugin_runtime_providers,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.capabilities.capability_routing import (
    CapabilityRouteDecision,
    CapabilityRouteProvider,
    CapabilityRouteRequest,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.services.capabilities.routing import CapabilityRoutePolicy

from .dtos import CapabilityRouteInspectionResult, CapabilityRouteProviderResult

PROVIDER_DIAGNOSTIC_LIMIT = 50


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


def inspect_capability_route(
    *,
    home: Path | None,
    capability_name: str,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
    storage_provider: ConversationStorageProvider | None = None,
) -> CapabilityRouteInspectionResult:
    request = CapabilityRouteRequest(
        capability_name=capability_name,
        provider_id=provider_id,
    )

    app_home = resolve_home(home)
    try:
        with load_plugin_runtime_providers(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            storage_provider=storage_provider,
        ) as runtime_result:
            pass
    except CoreStorageUnavailable, PluginConfigurationStorageError:
        return unavailable_result(
            app_home=app_home,
            request=request,
            database_error="Selected runtime storage facts are unavailable.",
            runtime_lifecycle_error=None,
            runtime_activation_error=None,
            runtime_failures=RuntimeFailureDiagnostics.none(),
            source_error_count=0,
            source_conflict_count=0,
        )

    runtime_failures = runtime_failure_diagnostics(runtime_result.plugin_results)

    if runtime_result.source_error_count > 0 or runtime_result.source_conflict_count > 0:
        return unavailable_result(
            app_home=app_home,
            request=request,
            database_error=None,
            runtime_lifecycle_error=runtime_result.lifecycle_error,
            runtime_activation_error=runtime_result.activation_error,
            runtime_failures=runtime_failures,
            source_error_count=runtime_result.source_error_count,
            source_conflict_count=runtime_result.source_conflict_count,
        )

    if (
        runtime_result.lifecycle_error is not None
        or runtime_result.activation_error is not None
        or runtime_failures.has_failures
    ):
        return unavailable_result(
            app_home=app_home,
            request=request,
            database_error=None,
            runtime_lifecycle_error=runtime_result.lifecycle_error,
            runtime_activation_error=runtime_result.activation_error,
            runtime_failures=runtime_failures,
            source_error_count=runtime_result.source_error_count,
            source_conflict_count=runtime_result.source_conflict_count,
        )

    decision = CapabilityRoutePolicy(runtime_result.active_capabilities).decide(request)
    return inspection_result_from_decision(
        app_home=app_home,
        decision=decision,
        runtime_failures=runtime_failures,
        source_error_count=runtime_result.source_error_count,
        source_conflict_count=runtime_result.source_conflict_count,
    )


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


def inspection_result_from_decision(
    *,
    app_home: Path,
    decision: CapabilityRouteDecision,
    runtime_failures: RuntimeFailureDiagnostics,
    source_error_count: int,
    source_conflict_count: int,
) -> CapabilityRouteInspectionResult:
    selected_provider = decision.selected_provider
    providers = tuple(
        provider_result(provider) for provider in decision.providers[:PROVIDER_DIAGNOSTIC_LIMIT]
    )
    return CapabilityRouteInspectionResult(
        app_home=app_home,
        database_error=None,
        runtime_lifecycle_error=None,
        runtime_activation_error=None,
        runtime_failed_import_count=runtime_failures.failed_import_count,
        runtime_failed_entrypoint_count=runtime_failures.failed_entrypoint_count,
        runtime_failed_provider_validation_count=runtime_failures.failed_provider_validation_count,
        source_error_count=source_error_count,
        source_conflict_count=source_conflict_count,
        capability_name=decision.capability_name,
        requested_provider_id=decision.requested_provider_id,
        route_available=True,
        route_state=decision.state.value,
        reason=decision.reason,
        provider_count=decision.provider_count,
        provider_omitted_count=max(decision.provider_count - len(providers), 0),
        selected_provider_id=selected_provider.provider_id if selected_provider else None,
        selected_provider_plugin_id=(
            selected_provider.provider_plugin_id if selected_provider else None
        ),
        selected_capability_name=selected_provider.capability_name if selected_provider else None,
        selected_risk_class=selected_provider.risk_class if selected_provider else None,
        providers=providers,
    )


def provider_result(provider: CapabilityRouteProvider) -> CapabilityRouteProviderResult:
    return CapabilityRouteProviderResult(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        risk_class=provider.risk_class,
    )


def unavailable_result(
    *,
    app_home: Path,
    request: CapabilityRouteRequest,
    database_error: str | None,
    runtime_lifecycle_error: str | None,
    runtime_activation_error: str | None,
    runtime_failures: RuntimeFailureDiagnostics,
    source_error_count: int,
    source_conflict_count: int,
) -> CapabilityRouteInspectionResult:
    return CapabilityRouteInspectionResult(
        app_home=app_home,
        database_error=database_error,
        runtime_lifecycle_error=runtime_lifecycle_error,
        runtime_activation_error=runtime_activation_error,
        runtime_failed_import_count=runtime_failures.failed_import_count,
        runtime_failed_entrypoint_count=runtime_failures.failed_entrypoint_count,
        runtime_failed_provider_validation_count=runtime_failures.failed_provider_validation_count,
        source_error_count=source_error_count,
        source_conflict_count=source_conflict_count,
        capability_name=request.capability_name,
        requested_provider_id=request.provider_id,
        route_available=False,
        route_state=None,
        reason=None,
        provider_count=0,
        provider_omitted_count=0,
        selected_provider_id=None,
        selected_provider_plugin_id=None,
        selected_capability_name=None,
        selected_risk_class=None,
        providers=(),
    )
