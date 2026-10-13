from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    current_runtime_loading_result,
)
from branespace.app.services.governance.capabilities.catalog import (
    CapabilityCatalogResult,
    list_capabilities,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
    CapabilityInvocationPreflightInspectionResult,
    CapabilityInvocationPreflightProviderResult,
    inspect_capability_invocation_preflight,
    inspect_local_http_capability_invocation_preflight,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    CapabilityInvocationTraceEntry,
    CapabilityInvocationTraceListResult,
    InvalidCapabilityInvocationTraceEntry,
    list_capability_invocation_traces,
)
from branespace.app.services.governance.local_access.http_capability_invocations import (
    CapabilityInvocationEnvelopeMetadata,
    CapabilityInvocationResponseData,
    LocalHttpCapabilityInvocationResult,
    invoke_capability_from_local_http,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.surfaces.http.features.governance.capabilities.contracts import (
    CapabilityCatalogProjection,
    CapabilityDeclarationProjection,
    CapabilityInvocationCommandProjection,
    CapabilityInvocationEnvelopeMetadataProjection,
    CapabilityInvocationPreflightProjection,
    CapabilityInvocationPreflightProviderProjection,
    CapabilityInvocationResponseDataProjection,
    CapabilityInvocationTraceListProjection,
    CapabilityInvocationTraceProjection,
    CapabilitySourceConflictProjection,
    CapabilitySourceErrorProjection,
    InvalidCapabilityInvocationTraceProjection,
)


class AppCapabilityCatalogReader:
    def __init__(
        self,
        *,
        plugin_source_roots: Iterable[str | Path],
    ) -> None:
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)

    def list_capabilities(self) -> CapabilityCatalogProjection:
        return capability_catalog_projection_from_result(
            list_capabilities(plugin_source_roots=self._plugin_source_roots)
        )


def capability_catalog_projection_from_result(
    result: CapabilityCatalogResult,
) -> CapabilityCatalogProjection:
    return CapabilityCatalogProjection(
        source_roots=tuple(str(root) for root in result.source_roots),
        source_discovered_count=result.source_discovered_count,
        source_error_count=result.source_error_count,
        source_conflict_count=result.source_conflict_count,
        source_errors=tuple(
            CapabilitySourceErrorProjection(
                manifest_path=error.manifest_path,
                message=error.message,
            )
            for error in result.source_errors
        ),
        source_conflicts=tuple(
            CapabilitySourceConflictProjection(
                canonical_id=conflict.canonical_id,
                manifest_paths=conflict.manifest_paths,
            )
            for conflict in result.source_conflicts
        ),
        declared_count=result.declared_count,
        provided_count=result.provided_count,
        required_count=result.required_count,
        active_provider_count=result.active_provider_count,
        declarations=tuple(
            CapabilityDeclarationProjection(
                capability_name=declaration.capability_name,
                plugin_id=declaration.plugin_id,
                direction=declaration.direction,
                risk_class=declaration.risk_class,
            )
            for declaration in result.declarations
        ),
    )


class AppCapabilityInvocationPreflightReader:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        runtime_loading_result: PluginRuntimeLoadingResult | MountedPluginRuntime | None = None,
        storage_provider: ConversationStorageProvider,
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_loading_result = runtime_loading_result
        self._storage_provider = storage_provider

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
                storage_provider=self._storage_provider,
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                provider_id=provider_id,
                plugin_source_roots=self._plugin_source_roots,
                runtime_loading_result=(
                    None
                    if self._runtime_loading_result is None
                    else current_runtime_loading_result(self._runtime_loading_result)
                ),
            )
        )


class AppLocalHttpCapabilityInvocationPreflightReader:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        runtime_loading_result: PluginRuntimeLoadingResult | MountedPluginRuntime | None = None,
        storage_provider: ConversationStorageProvider,
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_loading_result = runtime_loading_result
        self._storage_provider = storage_provider

    def inspect_preflight(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        provider_id: str | None = None,
    ) -> CapabilityInvocationPreflightProjection:
        return capability_invocation_preflight_projection_from_result(
            inspect_local_http_capability_invocation_preflight(
                home=self._app_home,
                storage_provider=self._storage_provider,
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                provider_id=provider_id,
                plugin_source_roots=self._plugin_source_roots,
                runtime_loading_result=(
                    None
                    if self._runtime_loading_result is None
                    else current_runtime_loading_result(self._runtime_loading_result)
                ),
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


class AppCapabilityInvocationTraceReader:
    def __init__(self, *, app_home: Path, storage_provider: ConversationStorageProvider) -> None:
        self._app_home = app_home
        self._storage_provider = storage_provider

    def list_traces(
        self,
        *,
        after_sequence: int,
        limit: int,
    ) -> CapabilityInvocationTraceListProjection:
        return capability_invocation_trace_list_projection_from_result(
            list_capability_invocation_traces(
                home=self._app_home,
                storage_provider=self._storage_provider,
                after_sequence=after_sequence,
                limit=limit,
            )
        )


def capability_invocation_trace_list_projection_from_result(
    result: CapabilityInvocationTraceListResult,
) -> CapabilityInvocationTraceListProjection:
    return CapabilityInvocationTraceListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        after_sequence=result.after_sequence,
        limit=result.limit,
        returned_count=result.returned_count,
        invalid_trace_count=result.invalid_trace_count,
        traces=tuple(
            capability_invocation_trace_projection_from_entry(trace) for trace in result.traces
        ),
        invalid_traces=tuple(
            invalid_capability_invocation_trace_projection_from_entry(invalid_trace)
            for invalid_trace in result.invalid_traces
        ),
    )


def capability_invocation_trace_projection_from_entry(
    entry: CapabilityInvocationTraceEntry,
) -> CapabilityInvocationTraceProjection:
    return CapabilityInvocationTraceProjection(
        sequence=entry.sequence,
        event_id=entry.event_id,
        actor_id=entry.actor_id,
        source=entry.source,
        created_at=entry.created_at,
        schema_version=entry.schema_version,
        invocation_id=entry.invocation_id,
        command_name=entry.command_name,
        command_origin=entry.command_origin,
        caller_plugin_id=entry.caller_plugin_id,
        initiator=entry.initiator,
        capability_name=entry.capability_name,
        requested_provider_id=entry.requested_provider_id,
        selected_provider_id=entry.selected_provider_id,
        selected_provider_plugin_id=entry.selected_provider_plugin_id,
        selected_capability_name=entry.selected_capability_name,
        selected_risk_class=entry.selected_risk_class,
        invocation_state=entry.invocation_state,
        invocation_reason=entry.invocation_reason,
        provider_error_type=entry.provider_error_type,
        provider_error_reason=entry.provider_error_reason,
        response_error=entry.response_error,
        payload_persisted=entry.payload_persisted,
        response_data_persisted=entry.response_data_persisted,
        protected_resource_invocation=entry.protected_resource_invocation,
    )


def invalid_capability_invocation_trace_projection_from_entry(
    entry: InvalidCapabilityInvocationTraceEntry,
) -> InvalidCapabilityInvocationTraceProjection:
    return InvalidCapabilityInvocationTraceProjection(
        sequence=entry.sequence,
        event_id=entry.event_id,
        created_at=entry.created_at,
        error=entry.error,
    )


class AppCapabilityInvocationCommand:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        runtime_loading_result: PluginRuntimeLoadingResult | MountedPluginRuntime,
        storage_provider: ConversationStorageProvider,
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_loading_result = runtime_loading_result
        self._storage_provider = storage_provider

    def invoke(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        caller_plugin_id: str,
        capability_name: str,
        provider_id: str | None,
        payload: Mapping[str, Any],
    ) -> CapabilityInvocationCommandProjection:
        return capability_invocation_command_projection_from_result(
            invoke_capability_from_local_http(
                home=self._app_home,
                storage_provider=self._storage_provider,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                provider_id=provider_id,
                payload=payload,
                plugin_source_roots=self._plugin_source_roots,
                runtime_loading_result=current_runtime_loading_result(self._runtime_loading_result),
            )
        )


def capability_invocation_command_projection_from_result(
    result: LocalHttpCapabilityInvocationResult,
) -> CapabilityInvocationCommandProjection:
    return CapabilityInvocationCommandProjection(
        command_name=result.command_name,
        command_origin=result.command_origin,
        caller_plugin_id=result.caller_plugin_id,
        capability_name=result.capability_name,
        requested_provider_id=result.requested_provider_id,
        result_state=result.result_state,
        result_reason=result.result_reason,
        idempotency_state=result.idempotency_state,
        idempotency_reason=result.idempotency_reason,
        idempotency_record_state=result.idempotency_record_state,
        idempotency_failure_category=result.idempotency_failure_category,
        idempotency_failure_reason=result.idempotency_failure_reason,
        invocation_state=result.invocation_state,
        invocation_reason=result.invocation_reason,
        request_envelope=capability_invocation_envelope_metadata_projection(
            result.request_envelope
        ),
        response_envelope=capability_invocation_response_data_projection(result.response_envelope),
        trace_state=result.trace_state,
        trace_reason=result.trace_reason,
        trace_event_id=result.trace_event_id,
        trace_event_sequence=result.trace_event_sequence,
    )


def capability_invocation_envelope_metadata_projection(
    metadata: CapabilityInvocationEnvelopeMetadata | None,
) -> CapabilityInvocationEnvelopeMetadataProjection | None:
    if metadata is None:
        return None
    return CapabilityInvocationEnvelopeMetadataProjection(
        invocation_id=metadata.invocation_id,
        selected_provider_id=metadata.selected_provider_id,
        selected_provider_plugin_id=metadata.selected_provider_plugin_id,
        selected_capability_name=metadata.selected_capability_name,
        selected_risk_class=metadata.selected_risk_class,
    )


def capability_invocation_response_data_projection(
    response: CapabilityInvocationResponseData | None,
) -> CapabilityInvocationResponseDataProjection | None:
    if response is None:
        return None
    return CapabilityInvocationResponseDataProjection(
        invocation_id=response.invocation_id,
        provider_id=response.provider_id,
        provider_plugin_id=response.provider_plugin_id,
        capability_name=response.capability_name,
        data=response.data,
    )


def compose_capability_endpoints(
    *, app_home, plugin_source_roots, mounted_runtime, storage_provider
):
    """Compose all local capability HTTP consumers over the server's selected store."""
    roots = tuple(plugin_source_roots)
    arguments = dict(
        app_home=app_home,
        plugin_source_roots=roots,
        runtime_loading_result=mounted_runtime,
        storage_provider=storage_provider,
    )
    return dict(
        capability_catalog_reader=AppCapabilityCatalogReader(plugin_source_roots=roots),
        capability_invocation_command=AppCapabilityInvocationCommand(**arguments),
        capability_invocation_preflight_reader=AppCapabilityInvocationPreflightReader(**arguments),
        local_http_capability_invocation_preflight_reader=(
            AppLocalHttpCapabilityInvocationPreflightReader(**arguments)
        ),
        capability_invocation_trace_reader=AppCapabilityInvocationTraceReader(
            app_home=app_home, storage_provider=storage_provider
        ),
    )
