from __future__ import annotations

from collections.abc import Iterable
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from branespace.app.runtime.status import local_status_service
from branespace.app.server.activated_plugin_contracts import AppActivatedPluginContractReader
from branespace.app.server.branes import AppBraneRegistryReader
from branespace.app.server.capabilities import AppCapabilityCatalogReader
from branespace.app.server.capability_invocation_preflights import (
    AppCapabilityInvocationPreflightReader,
)
from branespace.app.server.capability_invocation_traces import (
    AppCapabilityInvocationTraceReader,
)
from branespace.app.server.capability_invocations import AppCapabilityInvocationCommand
from branespace.app.server.events import AppEventLedgerReader
from branespace.app.server.objects import AppObjectStoreReader
from branespace.app.server.permissions import AppPermissionGrantReader
from branespace.app.server.plugin_contracts import AppPluginContractCatalogReader
from branespace.app.server.plugin_list import AppPluginListReader
from branespace.app.server.plugin_preflight import AppPluginPreflightReader
from branespace.app.server.plugin_runtime import (
    AppPluginRuntimeInspectionReader,
    AppPluginRuntimeObservationRecorder,
)
from branespace.app.server.plugin_settings_schemas import (
    AppPluginSettingsSchemaCatalogReader,
)
from branespace.app.server.relations import AppRelationRegistryReader
from branespace.app.server.runtime import AppRuntimeReader
from branespace.app.server.settings import AppSettingRegistryReader
from branespace.app.services.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
    generate_local_http_command_authority_token,
)
from branespace.app.services.plugin_runtime import (
    PluginRuntimeInspectionResult,
    PluginRuntimeLoadState,
    load_and_mount_plugin_runtime,
)

DEFAULT_SERVER_HOST = "127.0.0.1"
DEFAULT_SERVER_PORT = 8765
SERVER_EXTRA_INSTALL_HINT = 'Install with: python -m pip install -e ".[server]"'


class ServerDependencyError(RuntimeError):
    pass


def create_server_app(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[str | Path] = (),
    local_http_command_authority_token: str | None = None,
) -> Any:
    require_server_dependency("fastapi")
    source_roots = tuple(plugin_source_roots)
    mounted_runtime = load_and_mount_plugin_runtime(
        home=app_home,
        plugin_source_roots=source_roots,
        observation_recorder=AppPluginRuntimeObservationRecorder(app_home=app_home),
    )
    runtime_inspection = mounted_runtime.runtime_inspection

    from branespace.surfaces.http.application.asgi import create_asgi_app
    from branespace.surfaces.http.contracts.services import HttpServices

    runtime_reader = AppRuntimeReader(app_home=app_home)
    authority_token = (
        generate_local_http_command_authority_token()
        if local_http_command_authority_token is None
        else local_http_command_authority_token
    )
    local_http_command_authority_verifier = LocalHttpCommandAuthorityVerifier(
        expected_token=authority_token,
        authority_scope=f"app_home:{app_home}",
    )
    services = HttpServices(
        status_service=local_status_service(
            app_home,
            plugin_source_roots=source_roots,
            runtime_inspection=runtime_inspection,
        ),
        lifespan_startup_service=mounted_runtime,
        local_http_command_authority_verifier=local_http_command_authority_verifier,
        activated_plugin_contract_reader=AppActivatedPluginContractReader(
            app_home=app_home,
            plugin_source_roots=source_roots,
        ),
        brane_registry_reader=AppBraneRegistryReader(app_home=app_home),
        capability_catalog_reader=AppCapabilityCatalogReader(
            plugin_source_roots=source_roots,
        ),
        capability_invocation_command=AppCapabilityInvocationCommand(
            app_home=app_home,
            plugin_source_roots=source_roots,
        ),
        capability_invocation_preflight_reader=AppCapabilityInvocationPreflightReader(
            app_home=app_home,
            plugin_source_roots=source_roots,
        ),
        capability_invocation_trace_reader=AppCapabilityInvocationTraceReader(
            app_home=app_home,
        ),
        event_ledger_reader=AppEventLedgerReader(app_home=app_home),
        object_store_reader=AppObjectStoreReader(app_home=app_home),
        permission_grant_reader=AppPermissionGrantReader(app_home=app_home),
        plugin_contract_catalog_reader=AppPluginContractCatalogReader(
            plugin_source_roots=source_roots,
        ),
        plugin_settings_schema_catalog_reader=AppPluginSettingsSchemaCatalogReader(
            plugin_source_roots=source_roots,
        ),
        plugin_list_reader=AppPluginListReader(
            app_home=app_home,
            plugin_source_roots=source_roots,
            runtime_loaded_plugin_ids=runtime_loaded_plugin_ids(runtime_inspection),
        ),
        plugin_preflight_reader=AppPluginPreflightReader(
            app_home=app_home,
            plugin_source_roots=source_roots,
        ),
        plugin_runtime_inspection_reader=AppPluginRuntimeInspectionReader(
            mounted_runtime=mounted_runtime,
        ),
        relation_registry_reader=AppRelationRegistryReader(app_home=app_home),
        runtime_job_reader=runtime_reader,
        runtime_move_reader=runtime_reader,
        runtime_run_reader=runtime_reader,
        setting_registry_reader=AppSettingRegistryReader(app_home=app_home),
    )
    app = create_asgi_app(services=services)
    app.state.plugin_runtime = mounted_runtime
    return app


def run_server(
    *,
    app_home: Path,
    host: str = DEFAULT_SERVER_HOST,
    port: int = DEFAULT_SERVER_PORT,
    plugin_source_roots: Iterable[str | Path] = (),
) -> int:
    require_server_dependency("uvicorn")

    import uvicorn

    app = create_server_app(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
    )
    uvicorn.run(app, host=host, port=port)
    return 0


def runtime_loaded_plugin_ids(
    runtime_inspection: PluginRuntimeInspectionResult,
) -> tuple[str, ...]:
    return tuple(
        result.plugin_id
        for result in runtime_inspection.plugin_results
        if result.state is PluginRuntimeLoadState.LOADED
    )


def require_server_dependency(module_name: str) -> None:
    if find_spec(module_name) is None:
        raise ServerDependencyError(
            f"HTTP server dependencies are not installed. {SERVER_EXTRA_INSTALL_HINT}"
        )
