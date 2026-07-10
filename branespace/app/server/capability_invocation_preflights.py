from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.capability_invocation_preflights import (
    CapabilityInvocationPreflightInspectionResult,
    CapabilityInvocationPreflightProviderResult,
    inspect_capability_invocation_preflight,
)
from branespace.app.services.plugin_runtime import PluginRuntimeLoadingResult
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN
from branespace.surfaces.http.contracts.capability_invocation_preflights import (
    CapabilityInvocationPreflightProjection,
    CapabilityInvocationPreflightProviderProjection,
)


class AppCapabilityInvocationPreflightReader:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        runtime_loading_result: PluginRuntimeLoadingResult | None = None,
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_loading_result = runtime_loading_result

    def inspect_preflight(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        provider_id: str | None = None,
    ) -> CapabilityInvocationPreflightProjection:
        return capability_invocation_preflight_projection_from_result(
            inspect_capability_invocation_preflight(
                home=self._app_home,
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                provider_id=provider_id,
                plugin_source_roots=self._plugin_source_roots,
                runtime_loading_result=self._runtime_loading_result,
            )
        )


class AppLocalHttpCapabilityInvocationPreflightReader:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        runtime_loading_result: PluginRuntimeLoadingResult | None = None,
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_loading_result = runtime_loading_result

    def inspect_preflight(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        provider_id: str | None = None,
    ) -> CapabilityInvocationPreflightProjection:
        return capability_invocation_preflight_projection_from_result(
            inspect_capability_invocation_preflight(
                home=self._app_home,
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                provider_id=provider_id,
                plugin_source_roots=self._plugin_source_roots,
                runtime_loading_result=self._runtime_loading_result,
            )
        )


def capability_invocation_preflight_projection_from_result(
    result: CapabilityInvocationPreflightInspectionResult,
) -> CapabilityInvocationPreflightProjection:
    return CapabilityInvocationPreflightProjection(
        app_home=str(result.app_home) if result.app_home is not None else None,
        command_name=result.command_name,
        command_origin=result.command_origin,
        command_allowed=result.command_allowed,
        command_reason=result.command_reason,
        caller_plugin_id=result.caller_plugin_id,
        capability_name=result.capability_name,
        requested_provider_id=result.requested_provider_id,
        preflight_state=result.preflight_state,
        preflight_reason=result.preflight_reason,
        admission_state=result.admission_state,
        admission_reason=result.admission_reason,
        database_error=result.database_error,
        grant_read_error=result.grant_read_error,
        runtime_lifecycle_error=result.runtime_lifecycle_error,
        runtime_activation_error=result.runtime_activation_error,
        runtime_failed_import_count=result.runtime_failed_import_count,
        runtime_failed_entrypoint_count=result.runtime_failed_entrypoint_count,
        runtime_failed_provider_validation_count=(result.runtime_failed_provider_validation_count),
        source_error_count=result.source_error_count,
        source_conflict_count=result.source_conflict_count,
        route_state=result.route_state,
        route_reason=result.route_reason,
        provider_count=result.provider_count,
        provider_omitted_count=result.provider_omitted_count,
        selected_provider_id=result.selected_provider_id,
        selected_provider_plugin_id=result.selected_provider_plugin_id,
        selected_capability_name=result.selected_capability_name,
        selected_risk_class=result.selected_risk_class,
        permission_allowed=result.permission_allowed,
        permission_reason=result.permission_reason,
        caller_active=result.caller_active,
        caller_declares_capability=result.caller_declares_capability,
        provider_handler_count=result.provider_handler_count,
        selected_provider_handler_registered=result.selected_provider_handler_registered,
        handler_ready=result.handler_ready,
        providers=tuple(
            capability_invocation_preflight_provider_projection(provider)
            for provider in result.providers
        ),
    )


def capability_invocation_preflight_provider_projection(
    provider: CapabilityInvocationPreflightProviderResult,
) -> CapabilityInvocationPreflightProviderProjection:
    return CapabilityInvocationPreflightProviderProjection(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        risk_class=provider.risk_class,
        handler_registered=provider.handler_registered,
    )
