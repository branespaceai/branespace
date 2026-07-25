from __future__ import annotations

from collections.abc import Iterable
from importlib.util import find_spec
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from branespace.app.runtime.status import local_status_service
from branespace.app.server.activated_plugin_contracts import AppActivatedPluginContractReader
from branespace.app.server.agent_runs import AppAgentRunCommand
from branespace.app.server.branes import AppBraneRegistryReader
from branespace.app.server.capabilities import AppCapabilityCatalogReader
from branespace.app.server.capability_invocation_preflights import (
    AppCapabilityInvocationPreflightReader,
    AppLocalHttpCapabilityInvocationPreflightReader,
)
from branespace.app.server.capability_invocation_traces import (
    AppCapabilityInvocationTraceReader,
)
from branespace.app.server.capability_invocations import AppCapabilityInvocationCommand
from branespace.app.server.computer_executions import AppComputerExecutionEndpoint
from branespace.app.server.connections import AppConnectionCommand
from branespace.app.server.events import AppEventLedgerReader
from branespace.app.server.lifespan import AppServerLifespan
from branespace.app.server.memory_aware_agent_runs import AppMemoryAwareAgentRunCommand
from branespace.app.server.memory_revectorizations import (
    AppMemoryRevectorizationEndpoint,
)
from branespace.app.server.model_provider_options import AppModelProviderOptionsReader
from branespace.app.server.objects import AppObjectStoreReader
from branespace.app.server.permissions import (
    AppPermissionDecisionReader,
    AppPermissionGrantAuditReader,
    AppPermissionGrantReader,
    AppPermissionPromptabilityReader,
    AppPermissionRecoveryCommand,
)
from branespace.app.server.plugin_contracts import AppPluginContractCatalogReader
from branespace.app.server.plugin_list import AppPluginListReader
from branespace.app.server.plugin_preflight import AppPluginPreflightReader
from branespace.app.server.plugin_runtime import (
    AppPluginRuntimeInspectionReader,
    AppPluginRuntimeObservationRecorder,
)
from branespace.app.server.plugin_settings import AppPluginSettingsService
from branespace.app.server.plugin_settings_schemas import (
    AppPluginSettingsSchemaCatalogReader,
)
from branespace.app.server.relations import AppRelationRegistryReader
from branespace.app.server.runtime import AppRuntimeReader
from branespace.app.server.secrets import AppSecretCommand
from branespace.app.server.settings import AppSettingRegistryReader
from branespace.app.server.shell_authority_handoff import AppShellAuthorityHandoffCommand
from branespace.app.services.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
    generate_local_http_command_authority_token,
)
from branespace.app.services.memory_revectorizations.wake_worker import (
    MemoryRevectorizationWakeWorker,
)
from branespace.app.services.plugin_runtime import (
    PluginRuntimeInspectionResult,
    PluginRuntimeLoadState,
    load_and_mount_plugin_runtime,
)
from branespace.app.services.shell_authority_handoff import (
    DEFAULT_SHELL_AUTHORITY_HANDOFF_TTL_SECONDS,
    InMemoryShellAuthorityHandoffCommand,
    ShellAuthorityHandoffValidationError,
    generate_shell_authority_handoff_code,
    require_url_safe_handoff_code,
)
from branespace.data_layer.sqlite.database.manager import database_path, inspect_database

DEFAULT_SERVER_HOST = "127.0.0.1"
DEFAULT_SERVER_PORT = 8765
SERVER_EXTRA_INSTALL_HINT = 'Install with: python -m pip install -e ".[server]"'
SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR = (
    "shell_url must be an http or https URL with a network location."
)
SHELL_AUTHORITY_HANDOFF_CODE_ERROR = "handoff_code must be a non-empty URL-safe unpadded string."
SHELL_AUTHORITY_HANDOFF_LOOPBACK_HOSTNAMES = frozenset({"127.0.0.1", "localhost", "::1"})


class ServerDependencyError(RuntimeError):
    pass


class ShellAuthorityHandoffLaunchUrlError(ValueError):
    pass


class ShellAuthorityHandoffCodeError(ValueError):
    pass


def create_server_app(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[str | Path] = (),
    enable_local_shell_authority_handoff: bool = False,
    local_shell_authority_handoff_shell_url: str | None = None,
    local_shell_authority_handoff_ttl_seconds: int = (DEFAULT_SHELL_AUTHORITY_HANDOFF_TTL_SECONDS),
) -> Any:
    require_server_dependency("fastapi")
    source_roots = tuple(plugin_source_roots)
    if local_shell_authority_handoff_shell_url is not None:
        _require_valid_shell_authority_handoff_shell_url(local_shell_authority_handoff_shell_url)
    should_create_shell_authority_handoff = (
        enable_local_shell_authority_handoff or local_shell_authority_handoff_shell_url is not None
    )
    mounted_runtime = load_and_mount_plugin_runtime(
        home=app_home,
        plugin_source_roots=source_roots,
        observation_recorder=AppPluginRuntimeObservationRecorder(app_home=app_home),
    )
    runtime_inspection = mounted_runtime.runtime_inspection
    memory_revectorization_wake_worker = MemoryRevectorizationWakeWorker(
        app_home=app_home,
        plugin_source_roots=source_roots,
        mounted_runtime=mounted_runtime,
    )
    computer_execution_endpoint = AppComputerExecutionEndpoint(
        app_home=app_home,
        mounted_runtime=mounted_runtime,
    )
    database_inspection = inspect_database(database_path(app_home))
    if (
        database_inspection.exists
        and database_inspection.reachable
        and database_inspection.migration_problem is None
    ):
        memory_wake_worker = memory_revectorization_wake_worker
    else:
        # Keep diagnostics available for an uninitialized, unreachable, or
        # migration-incompatible node without pretending that the optional
        # operation-specific wake lane is running.
        memory_wake_worker = None
    lifespan_service = AppServerLifespan(
        mounted_runtime=mounted_runtime,
        computer_executions=computer_execution_endpoint,
        memory_wake_worker=memory_wake_worker,
    )

    from branespace.surfaces.http.application.asgi import create_asgi_app
    from branespace.surfaces.http.contracts.services import HttpServices

    runtime_reader = AppRuntimeReader(app_home=app_home)
    authority_token = _generate_http_command_authority_secret()
    local_http_command_authority_verifier = LocalHttpCommandAuthorityVerifier(
        expected_token=authority_token,
        authority_scope=f"app_home:{app_home}",
    )
    shell_authority_handoff_command = None
    shell_authority_handoff_url = None
    if should_create_shell_authority_handoff:
        handoff_code = _require_valid_shell_authority_handoff_code(_generate_shell_handoff_secret())
        shell_authority_handoff_command = AppShellAuthorityHandoffCommand(
            command=InMemoryShellAuthorityHandoffCommand(
                authority_token=authority_token,
                handoff_code=handoff_code,
                ttl_seconds=local_shell_authority_handoff_ttl_seconds,
            )
        )
        if local_shell_authority_handoff_shell_url is not None:
            shell_authority_handoff_url = shell_authority_handoff_launch_url(
                shell_url=local_shell_authority_handoff_shell_url,
                handoff_code=handoff_code,
            )
    services = HttpServices(
        status_service=local_status_service(
            app_home,
            plugin_source_roots=source_roots,
            runtime_inspection=runtime_inspection,
        ),
        lifespan_startup_service=lifespan_service,
        local_http_command_authority_verifier=local_http_command_authority_verifier,
        shell_authority_handoff_command=shell_authority_handoff_command,
        activated_plugin_contract_reader=AppActivatedPluginContractReader(
            app_home=app_home,
            plugin_source_roots=source_roots,
        ),
        agent_run_command=AppAgentRunCommand(
            app_home=app_home,
            plugin_source_roots=source_roots,
            runtime_loading_result=mounted_runtime.loading_result,
        ),
        brane_registry_reader=AppBraneRegistryReader(app_home=app_home),
        capability_catalog_reader=AppCapabilityCatalogReader(
            plugin_source_roots=source_roots,
        ),
        capability_invocation_command=AppCapabilityInvocationCommand(
            app_home=app_home,
            plugin_source_roots=source_roots,
            runtime_loading_result=mounted_runtime.loading_result,
        ),
        capability_invocation_preflight_reader=AppCapabilityInvocationPreflightReader(
            app_home=app_home,
            plugin_source_roots=source_roots,
            runtime_loading_result=mounted_runtime.loading_result,
        ),
        local_http_capability_invocation_preflight_reader=(
            AppLocalHttpCapabilityInvocationPreflightReader(
                app_home=app_home,
                plugin_source_roots=source_roots,
                runtime_loading_result=mounted_runtime.loading_result,
            )
        ),
        capability_invocation_trace_reader=AppCapabilityInvocationTraceReader(
            app_home=app_home,
        ),
        connection_command=AppConnectionCommand(
            app_home=app_home,
            plugin_source_roots=source_roots,
        ),
        computer_execution_endpoint=computer_execution_endpoint,
        event_ledger_reader=AppEventLedgerReader(app_home=app_home),
        memory_aware_agent_run_command=AppMemoryAwareAgentRunCommand(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
        ),
        memory_revectorization_endpoint=AppMemoryRevectorizationEndpoint(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            wake_worker=memory_revectorization_wake_worker,
        ),
        model_provider_options_reader=AppModelProviderOptionsReader(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
        ),
        object_store_reader=AppObjectStoreReader(app_home=app_home),
        permission_decision_reader=AppPermissionDecisionReader(
            app_home=app_home,
            plugin_source_roots=source_roots,
            runtime_loading_result=mounted_runtime.loading_result,
        ),
        permission_promptability_reader=AppPermissionPromptabilityReader(
            app_home=app_home,
            plugin_source_roots=source_roots,
            runtime_loading_result=mounted_runtime.loading_result,
        ),
        permission_recovery_command=AppPermissionRecoveryCommand(
            app_home=app_home,
            plugin_source_roots=source_roots,
        ),
        permission_grant_audit_reader=AppPermissionGrantAuditReader(app_home=app_home),
        permission_grant_reader=AppPermissionGrantReader(app_home=app_home),
        plugin_contract_catalog_reader=AppPluginContractCatalogReader(
            plugin_source_roots=source_roots,
        ),
        plugin_settings_service=AppPluginSettingsService(
            app_home=app_home,
            plugin_source_roots=source_roots,
            runtime_snapshot=mounted_runtime.loading_result,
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
        secret_command=AppSecretCommand(
            app_home=app_home,
            plugin_source_roots=source_roots,
        ),
        setting_registry_reader=AppSettingRegistryReader(app_home=app_home),
    )
    app = create_asgi_app(services=services)
    app.state.plugin_runtime = mounted_runtime
    if shell_authority_handoff_url is not None:
        app.state.shell_authority_handoff_launch_url = shell_authority_handoff_url
    return app


def run_server(
    *,
    app_home: Path,
    host: str = DEFAULT_SERVER_HOST,
    port: int = DEFAULT_SERVER_PORT,
    plugin_source_roots: Iterable[str | Path] = (),
    shell_launch_url: str | None = None,
) -> int:
    if shell_launch_url is not None:
        _require_valid_shell_authority_handoff_shell_url(shell_launch_url)

    require_server_dependency("uvicorn")

    import uvicorn

    app = create_server_app(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        local_shell_authority_handoff_shell_url=shell_launch_url,
    )
    launch_url = getattr(app.state, "shell_authority_handoff_launch_url", None)
    if launch_url is not None:
        print(f"Trusted Web Shell launch URL: {launch_url}")
        delattr(app.state, "shell_authority_handoff_launch_url")
    uvicorn.run(app, host=host, port=port)
    return 0


def _generate_http_command_authority_secret() -> str:
    return generate_local_http_command_authority_token()


def _generate_shell_handoff_secret() -> str:
    return generate_shell_authority_handoff_code()


def shell_authority_handoff_launch_url(*, shell_url: str, handoff_code: str) -> str:
    _require_valid_shell_authority_handoff_shell_url(shell_url)
    validated_handoff_code = _require_valid_shell_authority_handoff_code(handoff_code)
    base_without_fragment = shell_url.partition("#")[0]
    return f"{base_without_fragment}#branespace_handoff={validated_handoff_code}"


def _require_valid_shell_authority_handoff_code(handoff_code: str) -> str:
    if (
        not isinstance(handoff_code, str)
        or not handoff_code
        or handoff_code != handoff_code.strip()
        or any(character.isspace() for character in handoff_code)
        or _contains_c0_or_del_control_character(handoff_code)
        or "\\" in handoff_code
    ):
        raise ShellAuthorityHandoffCodeError(SHELL_AUTHORITY_HANDOFF_CODE_ERROR)
    try:
        validated_handoff_code = require_url_safe_handoff_code("handoff_code", handoff_code)
    except ShellAuthorityHandoffValidationError:
        raise ShellAuthorityHandoffCodeError(SHELL_AUTHORITY_HANDOFF_CODE_ERROR) from None
    return validated_handoff_code


def _require_valid_shell_authority_handoff_shell_url(shell_url: str) -> None:
    if (
        not isinstance(shell_url, str)
        or not shell_url
        or shell_url != shell_url.strip()
        or any(character.isspace() for character in shell_url)
        or _contains_c0_or_del_control_character(shell_url)
        or "\\" in shell_url
    ):
        raise ShellAuthorityHandoffLaunchUrlError(SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR)
    try:
        parts = urlsplit(shell_url)
        hostname = parts.hostname
        _port = parts.port
    except ValueError:
        raise ShellAuthorityHandoffLaunchUrlError(
            SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR
        ) from None
    if parts.username is not None or parts.password is not None:
        raise ShellAuthorityHandoffLaunchUrlError(SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR)
    if parts.scheme.lower() not in {"http", "https"}:
        raise ShellAuthorityHandoffLaunchUrlError(SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR)
    if not parts.netloc or not hostname:
        raise ShellAuthorityHandoffLaunchUrlError(SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR)
    if _has_explicit_empty_port(parts.netloc):
        raise ShellAuthorityHandoffLaunchUrlError(SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR)
    if _port is None or _port <= 0:
        raise ShellAuthorityHandoffLaunchUrlError(SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR)
    if hostname.lower() not in SHELL_AUTHORITY_HANDOFF_LOOPBACK_HOSTNAMES:
        raise ShellAuthorityHandoffLaunchUrlError(SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR)


def _has_explicit_empty_port(netloc: str) -> bool:
    return netloc.rsplit("@", maxsplit=1)[-1].endswith(":")


def _contains_c0_or_del_control_character(value: str) -> bool:
    return any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)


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
