from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from branespace.app.runtime.storage.selection import close_selected_storage
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    load_plugin_runtime_providers,
    runtime_admission_unavailable_reason,
    runtime_inspection_from_loading_result,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.capabilities.capability_routing import (
    CapabilityRouteDecision,
    CapabilityRouteProvider,
    CapabilityRouteRequest,
    CapabilityRouteState,
)
from branespace.kernel.domain.governance.permissions import (
    PermissionGrantStatus,
    PermissionRequest,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.governance.permissions import PermissionGrantReadError
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from branespace.kernel.services.capabilities.routing import CapabilityRoutePolicy
from branespace.kernel.services.permissions.broker import PermissionBroker

from .dtos import (
    CapabilityAdmissionInspectionResult,
    CapabilityAdmissionProviderResult,
)
from .observations import PermissionAdmissionObservation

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


def inspect_capability_admission(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
    storage_provider: ConversationStorageProvider | None = None,
    _permission_observation: PermissionAdmissionObservation | None = None,
    _permission_reader=None,
) -> CapabilityAdmissionInspectionResult:
    from branespace.app.services.governance.permissions.storage import (
        read_permission_grants,
    )

    permission_request = PermissionRequest(
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
    )
    route_request = CapabilityRouteRequest(
        capability_name=capability_name,
        provider_id=provider_id,
    )

    app_home = resolve_home(home)
    runtime_source_roots = tuple(plugin_source_roots)
    try:
        provider = storage_provider
        runtime_result = runtime_loading_result
        if _permission_observation is not None and (
            type(_permission_observation) is not PermissionAdmissionObservation
            or provider is None
            or runtime_result is None
            or _permission_reader is not None
        ):
            raise PermissionGrantReadError("Current permission facts are unavailable.")
        if runtime_result is None:
            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=runtime_source_roots,
                storage_provider=provider,
            )
        if provider is None and runtime_result._publication_metadata is not None:
            provider = runtime_result._publication_metadata.storage_provider
    except (
        CoreStorageUnavailable,
        PermissionGrantReadError,
        PluginConfigurationStorageError,
    ) as exc:
        return unavailable_result(
            app_home=app_home,
            permission_request=permission_request,
            requested_provider_id=route_request.provider_id,
            database_error=(
                "Permission persistence is unavailable."
                if isinstance(exc, CoreStorageUnavailable)
                else str(exc)
            ),
            grant_read_error=None,
            runtime_lifecycle_error=None,
            runtime_activation_error=None,
            runtime_failures=RuntimeFailureDiagnostics.none(),
            source_error_count=0,
            source_conflict_count=0,
            caller_active=False,
            caller_declares_capability=False,
        )

    try:
        runtime_inspection = runtime_inspection_from_loading_result(
            runtime_result,
            source_roots=runtime_source_roots,
        )
        handler_accepts_context_by_provider_id = {
            provider.provider_id: provider.handler_accepts_context
            for provider in runtime_inspection.active_providers
            if provider.handler_registered
        }
        handler_provider_ids = set(handler_accepts_context_by_provider_id)
        provider_handler_count = runtime_inspection.provider_handler_count
        runtime_failures = runtime_failure_diagnostics(runtime_result.plugin_results)
        runtime_unavailable_reason = runtime_admission_unavailable_reason(
            runtime_result,
            caller_plugin_id=permission_request.caller_plugin_id,
        )
        caller_active = runtime_result.active_capabilities.has_plugin(
            permission_request.caller_plugin_id
        )
        caller_declares_capability = runtime_result.active_capabilities.plugin_requires(
            permission_request.caller_plugin_id,
            permission_request.capability_name,
        )

        if runtime_unavailable_reason is not None:
            return result_with_runtime_loading_result(
                unavailable_result(
                    app_home=app_home,
                    permission_request=permission_request,
                    requested_provider_id=route_request.provider_id,
                    database_error=None,
                    grant_read_error=None,
                    runtime_lifecycle_error=runtime_result.lifecycle_error,
                    runtime_activation_error=runtime_result.activation_error,
                    runtime_failures=runtime_failures,
                    source_error_count=runtime_result.source_error_count,
                    source_conflict_count=runtime_result.source_conflict_count,
                    caller_active=caller_active,
                    caller_declares_capability=caller_declares_capability,
                    provider_handler_count=provider_handler_count,
                ),
                runtime_result,
            )

        try:
            records = (
                (read_permission_grants if _permission_reader is None else _permission_reader)(
                    app_home,
                    storage_provider=provider,
                    runtime_loading_result=runtime_result,
                    caller_plugin_id=permission_request.caller_plugin_id,
                    capability_name=permission_request.capability_name,
                    status=PermissionGrantStatus.ACTIVE,
                )
                if _permission_observation is None
                else _permission_observation.require_grants(
                    home=app_home,
                    provider=provider,
                    runtime=runtime_result,
                    caller_plugin_id=permission_request.caller_plugin_id,
                    capability_name=permission_request.capability_name,
                )
            )
            grants = tuple(record.to_grant() for record in records)
        except PermissionGrantReadError as exc:
            return result_with_runtime_loading_result(
                unavailable_result(
                    app_home=app_home,
                    permission_request=permission_request,
                    requested_provider_id=route_request.provider_id,
                    database_error=None,
                    grant_read_error=str(exc),
                    runtime_lifecycle_error=None,
                    runtime_activation_error=None,
                    runtime_failures=runtime_failures,
                    source_error_count=runtime_result.source_error_count,
                    source_conflict_count=runtime_result.source_conflict_count,
                    caller_active=caller_active,
                    caller_declares_capability=caller_declares_capability,
                    provider_handler_count=provider_handler_count,
                ),
                runtime_result,
            )

        route_decision = CapabilityRoutePolicy(runtime_result.active_capabilities).decide(
            route_request
        )

        if route_decision.state is not CapabilityRouteState.SELECTED:
            if runtime_failures.has_failures:
                return result_with_runtime_loading_result(
                    unavailable_result(
                        app_home=app_home,
                        permission_request=permission_request,
                        requested_provider_id=route_request.provider_id,
                        database_error=None,
                        grant_read_error=None,
                        runtime_lifecycle_error=runtime_result.lifecycle_error,
                        runtime_activation_error=runtime_result.activation_error,
                        runtime_failures=runtime_failures,
                        source_error_count=runtime_result.source_error_count,
                        source_conflict_count=runtime_result.source_conflict_count,
                        caller_active=caller_active,
                        caller_declares_capability=caller_declares_capability,
                        provider_handler_count=provider_handler_count,
                    ),
                    runtime_result,
                )
            return result_with_runtime_loading_result(
                not_routed_result(
                    app_home=app_home,
                    permission_request=permission_request,
                    decision=route_decision,
                    runtime_failures=runtime_failures,
                    source_error_count=runtime_result.source_error_count,
                    source_conflict_count=runtime_result.source_conflict_count,
                    caller_active=caller_active,
                    caller_declares_capability=caller_declares_capability,
                    provider_handler_count=provider_handler_count,
                    handler_provider_ids=handler_provider_ids,
                    handler_accepts_context_by_provider_id=handler_accepts_context_by_provider_id,
                ),
                runtime_result,
            )

        selected_provider = route_decision.selected_provider
        if selected_provider is None:
            return result_with_runtime_loading_result(
                not_routed_result(
                    app_home=app_home,
                    permission_request=permission_request,
                    decision=route_decision,
                    runtime_failures=runtime_failures,
                    source_error_count=runtime_result.source_error_count,
                    source_conflict_count=runtime_result.source_conflict_count,
                    caller_active=caller_active,
                    caller_declares_capability=caller_declares_capability,
                    provider_handler_count=provider_handler_count,
                    handler_provider_ids=handler_provider_ids,
                    handler_accepts_context_by_provider_id=handler_accepts_context_by_provider_id,
                ),
                runtime_result,
            )

        permission_decision = PermissionBroker(
            active_capabilities=runtime_result.active_capabilities,
            grants=grants,
        ).decide_for_provider(
            permission_request,
            active_descriptor_from_route_provider(selected_provider),
        )

        return result_with_runtime_loading_result(
            selected_result(
                app_home=app_home,
                permission_request=permission_request,
                route_decision=route_decision,
                permission_allowed=permission_decision.allowed,
                permission_reason=permission_decision.reason,
                runtime_failures=runtime_failures,
                source_error_count=runtime_result.source_error_count,
                source_conflict_count=runtime_result.source_conflict_count,
                caller_active=caller_active,
                caller_declares_capability=caller_declares_capability,
                provider_handler_count=provider_handler_count,
                handler_provider_ids=handler_provider_ids,
                handler_accepts_context_by_provider_id=handler_accepts_context_by_provider_id,
            ),
            runtime_result,
        )
    except BaseException as error:
        if runtime_loading_result is None:
            close_selected_storage(runtime_result, error=error)
        raise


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


def result_with_runtime_loading_result(
    result: CapabilityAdmissionInspectionResult,
    runtime_loading_result: PluginRuntimeLoadingResult,
) -> CapabilityAdmissionInspectionResult:
    return replace(result, runtime_loading_result=runtime_loading_result)


def count_runtime_results(
    plugin_results: Iterable[PluginRuntimeLoadResult],
    state: PluginRuntimeLoadState,
) -> int:
    return sum(1 for result in plugin_results if result.state is state)


def selected_result(
    *,
    app_home: Path,
    permission_request: PermissionRequest,
    route_decision: CapabilityRouteDecision,
    permission_allowed: bool,
    permission_reason: str,
    runtime_failures: RuntimeFailureDiagnostics,
    source_error_count: int,
    source_conflict_count: int,
    caller_active: bool,
    caller_declares_capability: bool,
    provider_handler_count: int,
    handler_provider_ids: set[str],
    handler_accepts_context_by_provider_id: dict[str, bool],
) -> CapabilityAdmissionInspectionResult:
    selected_provider = route_decision.selected_provider
    selected_provider_handler_registered = (
        selected_provider.provider_id in handler_provider_ids if selected_provider else None
    )
    selected_provider_handler_accepts_context = (
        handler_accepts_context_by_provider_id.get(selected_provider.provider_id, False)
        if selected_provider
        else None
    )
    providers = provider_results(
        route_decision.providers,
        handler_provider_ids,
        handler_accepts_context_by_provider_id,
    )
    return CapabilityAdmissionInspectionResult(
        app_home=app_home,
        caller_plugin_id=permission_request.caller_plugin_id,
        capability_name=permission_request.capability_name,
        requested_provider_id=route_decision.requested_provider_id,
        database_error=None,
        grant_read_error=None,
        runtime_lifecycle_error=None,
        runtime_activation_error=None,
        runtime_failed_import_count=runtime_failures.failed_import_count,
        runtime_failed_entrypoint_count=runtime_failures.failed_entrypoint_count,
        runtime_failed_provider_validation_count=runtime_failures.failed_provider_validation_count,
        source_error_count=source_error_count,
        source_conflict_count=source_conflict_count,
        admission_available=True,
        admission_state="admitted" if permission_allowed else "denied",
        admission_reason=permission_reason,
        route_state=route_decision.state.value,
        route_reason=route_decision.reason,
        provider_count=route_decision.provider_count,
        provider_omitted_count=max(route_decision.provider_count - len(providers), 0),
        selected_provider_id=selected_provider.provider_id if selected_provider else None,
        selected_provider_plugin_id=(
            selected_provider.provider_plugin_id if selected_provider else None
        ),
        selected_capability_name=selected_provider.capability_name if selected_provider else None,
        selected_risk_class=selected_provider.risk_class if selected_provider else None,
        permission_allowed=permission_allowed,
        permission_reason=permission_reason,
        caller_active=caller_active,
        caller_declares_capability=caller_declares_capability,
        providers=providers,
        provider_handler_count=provider_handler_count,
        selected_provider_handler_registered=selected_provider_handler_registered,
        selected_provider_handler_accepts_context=selected_provider_handler_accepts_context,
    )


def not_routed_result(
    *,
    app_home: Path,
    permission_request: PermissionRequest,
    decision: CapabilityRouteDecision,
    runtime_failures: RuntimeFailureDiagnostics,
    source_error_count: int,
    source_conflict_count: int,
    caller_active: bool,
    caller_declares_capability: bool,
    provider_handler_count: int,
    handler_provider_ids: set[str],
    handler_accepts_context_by_provider_id: dict[str, bool],
) -> CapabilityAdmissionInspectionResult:
    providers = provider_results(
        decision.providers,
        handler_provider_ids,
        handler_accepts_context_by_provider_id,
    )
    route_state = decision.state.value
    route_reason = decision.reason
    return CapabilityAdmissionInspectionResult(
        app_home=app_home,
        caller_plugin_id=permission_request.caller_plugin_id,
        capability_name=permission_request.capability_name,
        requested_provider_id=decision.requested_provider_id,
        database_error=None,
        grant_read_error=None,
        runtime_lifecycle_error=None,
        runtime_activation_error=None,
        runtime_failed_import_count=runtime_failures.failed_import_count,
        runtime_failed_entrypoint_count=runtime_failures.failed_entrypoint_count,
        runtime_failed_provider_validation_count=runtime_failures.failed_provider_validation_count,
        source_error_count=source_error_count,
        source_conflict_count=source_conflict_count,
        admission_available=True,
        admission_state="not_routed",
        admission_reason=f"route {route_state} ({route_reason})",
        route_state=route_state,
        route_reason=route_reason,
        provider_count=decision.provider_count,
        provider_omitted_count=max(decision.provider_count - len(providers), 0),
        selected_provider_id=None,
        selected_provider_plugin_id=None,
        selected_capability_name=None,
        selected_risk_class=None,
        permission_allowed=None,
        permission_reason=None,
        caller_active=caller_active,
        caller_declares_capability=caller_declares_capability,
        providers=providers,
        provider_handler_count=provider_handler_count,
        selected_provider_handler_registered=None,
        selected_provider_handler_accepts_context=None,
    )


def unavailable_result(
    *,
    app_home: Path,
    permission_request: PermissionRequest,
    requested_provider_id: str | None,
    database_error: str | None,
    grant_read_error: str | None,
    runtime_lifecycle_error: str | None,
    runtime_activation_error: str | None,
    runtime_failures: RuntimeFailureDiagnostics,
    source_error_count: int,
    source_conflict_count: int,
    caller_active: bool,
    caller_declares_capability: bool,
    provider_handler_count: int = 0,
) -> CapabilityAdmissionInspectionResult:
    return CapabilityAdmissionInspectionResult(
        app_home=app_home,
        caller_plugin_id=permission_request.caller_plugin_id,
        capability_name=permission_request.capability_name,
        requested_provider_id=requested_provider_id,
        database_error=database_error,
        grant_read_error=grant_read_error,
        runtime_lifecycle_error=runtime_lifecycle_error,
        runtime_activation_error=runtime_activation_error,
        runtime_failed_import_count=runtime_failures.failed_import_count,
        runtime_failed_entrypoint_count=runtime_failures.failed_entrypoint_count,
        runtime_failed_provider_validation_count=runtime_failures.failed_provider_validation_count,
        source_error_count=source_error_count,
        source_conflict_count=source_conflict_count,
        admission_available=False,
        admission_state="unavailable",
        admission_reason=None,
        route_state=None,
        route_reason=None,
        provider_count=0,
        provider_omitted_count=0,
        selected_provider_id=None,
        selected_provider_plugin_id=None,
        selected_capability_name=None,
        selected_risk_class=None,
        permission_allowed=None,
        permission_reason=None,
        caller_active=caller_active,
        caller_declares_capability=caller_declares_capability,
        providers=(),
        provider_handler_count=provider_handler_count,
        selected_provider_handler_registered=None,
        selected_provider_handler_accepts_context=None,
    )


def provider_results(
    providers: Iterable[CapabilityRouteProvider],
    handler_provider_ids: set[str],
    handler_accepts_context_by_provider_id: dict[str, bool],
) -> tuple[CapabilityAdmissionProviderResult, ...]:
    return tuple(
        provider_result(
            provider,
            handler_provider_ids,
            handler_accepts_context_by_provider_id,
        )
        for provider in tuple(providers)[:PROVIDER_DIAGNOSTIC_LIMIT]
    )


def provider_result(
    provider: CapabilityRouteProvider,
    handler_provider_ids: set[str],
    handler_accepts_context_by_provider_id: dict[str, bool],
) -> CapabilityAdmissionProviderResult:
    return CapabilityAdmissionProviderResult(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        risk_class=provider.risk_class,
        handler_registered=provider.provider_id in handler_provider_ids,
        handler_accepts_context=handler_accepts_context_by_provider_id.get(
            provider.provider_id,
            False,
        ),
    )


def active_descriptor_from_route_provider(
    provider: CapabilityRouteProvider,
) -> ActiveCapabilityProviderDescriptor:
    return ActiveCapabilityProviderDescriptor(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        risk_class=provider.risk_class,
    )
