from __future__ import annotations

import asyncio
import hmac
import os
from collections.abc import Callable, Iterable
from contextlib import suppress
from importlib.util import find_spec
from pathlib import Path
from types import FrameType
from typing import Any
from urllib.parse import urlsplit
from uuid import RFC_4122, UUID, uuid4

import branespace.app.services.agent_sessions as agent_sessions
from branespace.app.runtime.inspection.status import local_status_service
from branespace.app.runtime.web_shell.development_binding import prepare_development_shell_binding
from branespace.app.server.application.lifespan import AppServerLifespan
from branespace.app.server.features.agent_runs.composition import (
    AppAgentRunCommand,
    AppMemoryAwareAgentRunCommand,
    compose_agent_run_metadata_endpoints,
)
from branespace.app.server.features.agent_runs.defaults import AppAgentRunDefaultsEndpoint
from branespace.app.server.features.agent_runs.sequential_composition import (
    AppSequentialAgentRunsHttpEndpoint,
)
from branespace.app.server.features.agent_runs.sequential_execution_lanes import (
    SequentialHttpServerExecutionLanes,
)
from branespace.app.server.features.agent_sessions import (
    AgentSessionWorker,
    AppAgentSessionEndpoint,
)
from branespace.app.server.features.artifacts.composition import AppArtifactImportEndpoint
from branespace.app.server.features.capabilities.composition import (
    AppCapabilityCatalogReader,
    AppCapabilityInvocationCommand,
    AppCapabilityInvocationPreflightReader,
    AppCapabilityInvocationTraceReader,
    AppLocalHttpCapabilityInvocationPreflightReader,
)
from branespace.app.server.features.computer_executions.composition import (
    AppComputerExecutionEndpoint,
)
from branespace.app.server.features.connections.composition import (
    AppConnectionCommand,
    AppConnectionReader,
)
from branespace.app.server.features.connections.oauth import compose_oauth_endpoint
from branespace.app.server.features.domain_record_authorities import (
    AppDomainRecordAuthorityEndpoint,
)
from branespace.app.server.features.domain_records.composition import AppDomainRecordEndpoint
from branespace.app.server.features.local_access.composition import (
    AppBrowserBindingEndpoint,
    AppShellAuthorityHandoffCommand,
    AppShellSessionReattachmentCommand,
    AppWebShellPresenterBootstrapCommand,
)
from branespace.app.server.features.memory.composition import AppMemoryRevectorizationEndpoint
from branespace.app.server.features.memory.manager_composition import AppMemoryManagerEndpoint
from branespace.app.server.features.model_embedding_target_presets.composition import (
    AppModelEmbeddingTargetPresetEndpoint,
)
from branespace.app.server.features.models.composition import (
    AppModelProviderAccountCatalogReader,
    AppModelProviderOptionsReader,
)
from branespace.app.server.features.onboarding.composition import (
    AppOnboardingCommand,
    AppOnboardingReader,
)
from branespace.app.server.features.operational_status import AppOperationalEndpoint
from branespace.app.server.features.permissions.composition import (
    AppPermissionDecisionReader,
    AppPermissionGrantAuditReader,
    AppPermissionGrantReader,
    AppPermissionPromptabilityReader,
    AppPermissionRecoveryCommand,
)
from branespace.app.server.features.plugin_management.composition import (
    AppActivatedPluginContractReader,
    AppPluginContractCatalogReader,
    AppPluginLifecycleCommand,
    AppPluginListReader,
    AppPluginPreflightReader,
    AppPluginSettingsService,
)
from branespace.app.server.features.plugin_management.settings_schemas import (
    AppPluginSettingsSchemaCatalogReader,
)
from branespace.app.server.features.plugin_management.skills import AppSkillManagementEndpoint
from branespace.app.server.features.plugin_registry_sources.composition import (
    AppPluginRegistrySourceEndpoint,
)
from branespace.app.server.features.plugin_runtime.composition import (
    AppPluginRuntimeInspectionReader,
    AppPluginRuntimeObservationRecorder,
)
from branespace.app.server.features.plugin_runtime.composition import (
    runtime_loaded_plugin_ids as runtime_loaded_plugin_ids,
)
from branespace.app.server.features.plugin_views.composition import AppPluginViewEndpoint
from branespace.app.server.features.relevance_federation import (
    AppRelevanceFederationEndpoint,
    RelevanceFederationQueryService,
)
from branespace.app.server.features.secrets.composition import AppSecretCommand
from branespace.app.server.features.spatial_semantic_neighborhoods.relevance import (
    AppRelevanceMessageNeighborhoodEndpoint,
)
from branespace.app.server.features.substrate_inspection.composition import (
    AppBraneRegistryReader,
    AppEventLedgerReader,
    AppObjectStoreReader,
    AppRelationRegistryReader,
    AppRuntimeReader,
    AppSettingRegistryReader,
)
from branespace.app.services.agent_runs.sequential.execution.foreground.artifact_handoff import (
    SequentialGeneratedArtifactHandoff,
)
from branespace.app.services.agent_runs.sequential.http.challenge.custody import (
    SequentialHttpChallengeCustodyManager,
)
from branespace.app.services.agent_runs.sequential.http.commands.commands import (
    SequentialHttpAgentRunCommandCoordinator,
)
from branespace.app.services.agent_runs.sequential.http.commands.idempotency import (
    SequentialHttpIdempotencyCoordinator,
)
from branespace.app.services.agent_runs.sequential.http.commands.sqlite_metadata import (
    SQLiteSequentialHttpDurableMetadataAdapter,
)
from branespace.app.services.agent_runs.sequential.http.construction.commands import (
    SequentialHttpResponseConstructionCommandCoordinator,
)
from branespace.app.services.agent_runs.sequential.http.construction.production_owner import (
    ProductionSequentialHttpResponseConstructionChallengeOwnerFactory,
)
from branespace.app.services.agent_runs.sequential.http.construction.sqlite_metadata import (
    SQLiteSequentialHttpResponseConstructionMetadataAdapter,
)
from branespace.app.services.agent_runs.sequential.http.owner.live_execution import (
    ProductionSequentialHttpConsumedRunExecutor,
)
from branespace.app.services.agent_runs.sequential.http.owner.production_owner import (
    ProductionSequentialHttpChallengeOwnerFactory,
)
from branespace.app.services.agent_sessions.runtime.sequential_runtime import (
    ProductionAgentSessionSequentialRunner,
)
from branespace.app.services.computer_executions.custody.gates import ComputerExecutionProcessGates
from branespace.app.services.feedback import LocalFeedbackCommands
from branespace.app.services.local_access.browser_bindings import (
    BrowserBindingAuthorityCoordinator,
    BrowserBindingAuthorityGate,
)
from branespace.app.services.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
    generate_local_http_command_authority_token,
)
from branespace.app.services.local_access.shell_authority_handoff import (
    DEFAULT_SHELL_AUTHORITY_HANDOFF_TTL_SECONDS,
    InMemoryShellAuthorityHandoffCommand,
    ShellAuthorityHandoffValidationError,
    generate_shell_authority_handoff_code,
    require_url_safe_handoff_code,
)
from branespace.app.services.local_access.shell_session_reattachment import (
    InMemoryShellSessionReattachmentRegistry,
)
from branespace.app.services.local_access.trusted_shell_launch import (
    TrustedShellLaunchIssuer,
)
from branespace.app.services.local_access.web_shell_presenter import (
    WEB_SHELL_PRESENTER_HANDOFF_TTL_SECONDS,
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
    WebShellPresenterValidationError,
    generate_web_shell_presenter_handoff_code,
)
from branespace.app.services.memory.revectorizations.execution.wake_worker import (
    MemoryRevectorizationWakeWorker,
)
from branespace.app.services.onboarding.runtime_reconciliation import (
    reconcile_sequential_preset_computer_selections,
    reconcile_standard_sequential_preset_resource,
)
from branespace.app.services.plugin_management.skills.catalog import skill_source_roots
from branespace.app.services.plugin_registry_sources import (
    plugin_registry_source_recommendation_from_environment,
)
from branespace.app.services.plugin_runtime import (
    current_runtime_loading_result,
    load_and_mount_plugin_runtime,
)
from branespace.app.services.relevance.runtime.production import (
    create_production_relevance_composition,
)
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.data_layer.sqlite.database.manager import database_path, inspect_database
from branespace.data_layer.sqlite.local_shell_browser_bindings import (
    SQLiteLocalShellBrowserBindingStore,
)

DEFAULT_SERVER_HOST = "127.0.0.1"
DEFAULT_SERVER_PORT = 8765
# Give ordinary request tasks a brief drain window, then let Uvicorn cancel the
# transport task and enter ASGI lifespan shutdown. Long sequential work is
# shielded from transport cancellation and is settled there by host custody.
SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS = 1
SERVER_EXTRA_INSTALL_HINT = 'Install with: python -m pip install -e ".[server]"'
SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR = (
    "shell_url must be an http or https URL with a network location."
)
SHELL_AUTHORITY_HANDOFF_CODE_ERROR = "handoff_code must be a non-empty URL-safe unpadded string."
SHELL_AUTHORITY_HANDOFF_LOOPBACK_HOSTNAMES = frozenset({"127.0.0.1", "localhost", "::1"})
WEB_SHELL_PRESENTER_ACTOR_ID = "local.node.operator"
WEB_SHELL_PRESENTER_HANDOFF_CODE_ERROR = (
    "presenter_handoff_code must be canonical 32-byte base64url."
)


class ServerDependencyError(RuntimeError):
    pass


class ShellAuthorityHandoffLaunchUrlError(ValueError):
    pass


class ShellAuthorityHandoffCodeError(ValueError):
    pass


def create_server_app(
    *,
    app_home: Path,
    core_port: int = DEFAULT_SERVER_PORT,
    plugin_source_roots: Iterable[str | Path] = (),
    enable_local_shell_authority_handoff: bool = False,
    local_shell_authority_handoff_shell_url: str | None = None,
    installed_runtime_installation_id: str | None = None,
    supervisor_lifetime_id: str | None = None,
    issue_initial_trusted_shell_launch: bool = True,
    local_shell_authority_handoff_ttl_seconds: int = (DEFAULT_SHELL_AUTHORITY_HANDOFF_TTL_SECONDS),
    request_drain_signal: asyncio.Event | None = None,
    request_runtime_rollover: Callable[[], bool] | None = None,
    reconcile_standard_agentic_foundation_on_start: bool = False,
    relevance_federation_query_service: RelevanceFederationQueryService | None = None,
) -> Any:
    require_server_dependency("fastapi")
    if type(issue_initial_trusted_shell_launch) is not bool:
        raise ValueError("initial trusted Shell launch policy is invalid.")
    if (installed_runtime_installation_id is None) != (supervisor_lifetime_id is None):
        raise ValueError("installed runtime supervisor identity is invalid.")
    if supervisor_lifetime_id is not None:
        try:
            parsed_supervisor_lifetime_id = UUID(supervisor_lifetime_id)
        except AttributeError, TypeError, ValueError:
            raise ValueError("installed runtime supervisor identity is invalid.") from None
        if (
            str(parsed_supervisor_lifetime_id) != supervisor_lifetime_id
            or parsed_supervisor_lifetime_id.variant != RFC_4122
            or parsed_supervisor_lifetime_id.version != 4
        ):
            raise ValueError("installed runtime supervisor identity is invalid.")
    source_roots = skill_source_roots(app_home, plugin_source_roots)
    registry_recommendation = plugin_registry_source_recommendation_from_environment(os.environ)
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
    memory_revectorization_wake_worker = MemoryRevectorizationWakeWorker(
        app_home=app_home,
        plugin_source_roots=source_roots,
        mounted_runtime=mounted_runtime,
    )
    computer_execution_process_gates = ComputerExecutionProcessGates()
    computer_execution_endpoint = AppComputerExecutionEndpoint(
        app_home=app_home,
        mounted_runtime=mounted_runtime,
        process_gates=computer_execution_process_gates,
    )
    database_inspection = inspect_database(database_path(app_home))
    database_is_current = (
        database_inspection.exists
        and database_inspection.reachable
        and database_inspection.migration_problem is None
    )
    secret_vault = default_secret_vault_registry()
    production_relevance = (
        create_production_relevance_composition(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            vault=secret_vault,
        )
        if database_is_current and relevance_federation_query_service is None
        else None
    )
    # Keep diagnostics available for an uninitialized, unreachable, or
    # migration-incompatible node without pretending that the optional
    # operation-specific wake lane is running.
    memory_wake_worker = memory_revectorization_wake_worker if database_is_current else None
    from branespace.surfaces.http.application.asgi import create_asgi_app
    from branespace.surfaces.http.application.services import HttpServices

    runtime_reader = AppRuntimeReader(app_home=app_home)
    authority_token = _generate_http_command_authority_secret()
    authority_scope = f"app_home:{app_home}"
    local_http_command_authority_verifier = LocalHttpCommandAuthorityVerifier(
        expected_token=authority_token,
        authority_scope=authority_scope,
    )
    agent_run_command = AppAgentRunCommand(
        app_home=app_home,
        plugin_source_roots=source_roots,
        runtime_loading_result=mounted_runtime,
    )
    agent_session_service = agent_sessions.AgentSessionService(
        app_home=app_home,
        plugin_source_roots=source_roots,
    )
    agent_session_activity_hub = agent_sessions.AgentSessionActivityHub()
    shell_authority_handoff_command = None
    shell_authority_handoff_registry = None
    shell_authority_handoff_url = None
    web_shell_presenter_bootstrap_command = None
    web_shell_presenter_registry = None
    shell_session_reattachment_command = None
    shell_session_reattachment_registry = None
    browser_binding_coordinator = None
    browser_binding_endpoint = None
    trusted_shell_launch_issuer = None
    trusted_shell_origin = None
    if should_create_shell_authority_handoff:
        create_initial_handoff = (
            local_shell_authority_handoff_shell_url is None or issue_initial_trusted_shell_launch
        )
        handoff_code = (
            _require_valid_shell_authority_handoff_code(_generate_shell_handoff_secret())
            if create_initial_handoff
            else None
        )
        shell_authority_handoff_registry = InMemoryShellAuthorityHandoffCommand(
            authority_token=authority_token,
            handoff_code=handoff_code,
            create_initial_handoff=create_initial_handoff,
            ttl_seconds=local_shell_authority_handoff_ttl_seconds,
        )
        shell_authority_handoff_command = AppShellAuthorityHandoffCommand(
            command=shell_authority_handoff_registry
        )
        if local_shell_authority_handoff_shell_url is not None:
            presenter_handoff_code = (
                _generate_web_shell_presenter_handoff_secret()
                if issue_initial_trusted_shell_launch
                else None
            )
            if (
                handoff_code is not None
                and presenter_handoff_code is not None
                and hmac.compare_digest(handoff_code, presenter_handoff_code)
            ):
                raise RuntimeError("Trusted Web Shell bootstrap material is unavailable.")
            trusted_shell_origin = shell_origin_from_launch_url(
                local_shell_authority_handoff_shell_url
            )
            host_generation_id = mounted_runtime.computer_resources.host_generation_id
            browser_binding_store = (
                SQLiteLocalShellBrowserBindingStore(database_path(app_home))
                if database_is_current and installed_runtime_installation_id is not None
                else None
            )
            browser_binding_gate = (
                BrowserBindingAuthorityGate(
                    store=browser_binding_store,
                    installation_id=installed_runtime_installation_id,
                    shell_origin=trusted_shell_origin,
                )
                if browser_binding_store is not None
                else None
            )
            web_shell_presenter_registry = InMemoryWebShellPresenterRegistry(
                host_generation_id=host_generation_id,
                shell_origin=trusted_shell_origin,
                actor_id=WEB_SHELL_PRESENTER_ACTOR_ID,
                authority_scope=authority_scope,
                handoff_code=presenter_handoff_code,
                create_initial_handoff=issue_initial_trusted_shell_launch,
                binding_authority_validator=(
                    None if browser_binding_gate is None else browser_binding_gate.allows
                ),
            )
            web_shell_presenter_bootstrap_command = AppWebShellPresenterBootstrapCommand(
                registry=web_shell_presenter_registry,
                shell_origin=trusted_shell_origin,
                actor_id=WEB_SHELL_PRESENTER_ACTOR_ID,
                host_generation_id=host_generation_id,
            )
            trusted_shell_launch_issuer = TrustedShellLaunchIssuer(
                command_handoffs=shell_authority_handoff_registry,
                presenter_handoffs=web_shell_presenter_registry,
                launch_url_builder=lambda command_code, presenter_code: (
                    shell_authority_handoff_launch_url(
                        shell_url=local_shell_authority_handoff_shell_url,
                        handoff_code=command_code,
                        presenter_handoff_code=presenter_code,
                    )
                ),
                launch_ttl_seconds=min(
                    local_shell_authority_handoff_ttl_seconds,
                    WEB_SHELL_PRESENTER_HANDOFF_TTL_SECONDS,
                ),
            )
            shell_session_reattachment_registry = InMemoryShellSessionReattachmentRegistry(
                authority_token=authority_token,
                presenter_registry=web_shell_presenter_registry,
                shell_origin=trusted_shell_origin,
                actor_id=WEB_SHELL_PRESENTER_ACTOR_ID,
                authority_scope=authority_scope,
                host_generation_id=host_generation_id,
            )
            shell_session_reattachment_command = AppShellSessionReattachmentCommand(
                registry=shell_session_reattachment_registry,
                shell_origin=trusted_shell_origin,
            )
            if browser_binding_gate is not None:
                browser_binding_coordinator = BrowserBindingAuthorityCoordinator(
                    installation_id=installed_runtime_installation_id,
                    shell_origin=trusted_shell_origin,
                    authority_scope=authority_scope,
                    authority_token=authority_token,
                    host_generation_id=host_generation_id,
                    supervisor_lifetime_id=supervisor_lifetime_id,
                    store=browser_binding_store,
                    presenter_registry=web_shell_presenter_registry,
                    authority_gate=browser_binding_gate,
                    trusted_launch_issuer=trusted_shell_launch_issuer,
                )
                browser_binding_endpoint = AppBrowserBindingEndpoint(browser_binding_coordinator)
            if handoff_code is not None and presenter_handoff_code is not None:
                shell_authority_handoff_url = shell_authority_handoff_launch_url(
                    shell_url=local_shell_authority_handoff_shell_url,
                    handoff_code=handoff_code,
                    presenter_handoff_code=presenter_handoff_code,
                )
    sequential_http_metadata = SQLiteSequentialHttpDurableMetadataAdapter(
        app_home=app_home,
    )
    sequential_generated_artifact_handoff = SequentialGeneratedArtifactHandoff()
    sequential_http_executor = ProductionSequentialHttpConsumedRunExecutor(
        app_home=app_home,
        verified_authority_scope=authority_scope,
        computer_process_gates=computer_execution_process_gates,
        metadata_classifier=sequential_http_metadata,
        generated_artifact_handoff=sequential_generated_artifact_handoff,
    )
    sequential_http_owner_factory = ProductionSequentialHttpChallengeOwnerFactory(
        home=app_home,
        plugin_source_roots=tuple(Path(root) for root in source_roots),
        mounted_runtime=mounted_runtime,
        verified_authority_scope=authority_scope,
        consumed_run_executor=sequential_http_executor,
        presenter_registry=web_shell_presenter_registry,
        shell_origin=trusted_shell_origin,
    )
    sequential_http_response_construction_owner_factory = (
        ProductionSequentialHttpResponseConstructionChallengeOwnerFactory(
            home=app_home,
            plugin_source_roots=tuple(Path(root) for root in source_roots),
            mounted_runtime=mounted_runtime,
            verified_authority_scope=authority_scope,
            computer_process_gates=computer_execution_process_gates,
            metadata_classifier=sequential_http_metadata,
            presenter_registry=web_shell_presenter_registry,
            shell_origin=trusted_shell_origin,
        )
    )
    sequential_http_challenge_custody = SequentialHttpChallengeCustodyManager(
        owner_factory=sequential_http_owner_factory,
        response_construction_owner_factory=(sequential_http_response_construction_owner_factory),
        cancellation_preflight_reader=sequential_http_metadata,
    )
    sequential_http_commands = SequentialHttpAgentRunCommandCoordinator(
        custody_manager=sequential_http_challenge_custody,
        idempotency_coordinator=SequentialHttpIdempotencyCoordinator(home=app_home),
        metadata_classifier=sequential_http_metadata,
        start_preflight_reader=sequential_http_metadata,
        cancellation_preflight_reader=sequential_http_metadata,
    )
    sequential_http_response_construction_metadata = (
        SQLiteSequentialHttpResponseConstructionMetadataAdapter(
            app_home=app_home,
        )
    )
    sequential_http_response_construction_commands = (
        SequentialHttpResponseConstructionCommandCoordinator(
            custody_manager=sequential_http_challenge_custody,
            idempotency_coordinator=SequentialHttpIdempotencyCoordinator(home=app_home),
            metadata_reader=sequential_http_response_construction_metadata,
        )
    )
    sequential_http_execution_lanes = SequentialHttpServerExecutionLanes()
    agent_run_endpoints = compose_agent_run_metadata_endpoints(
        app_home,
        source_roots,
        mounted_runtime,
        computer_process_gates=computer_execution_process_gates,
        presenter_registry=web_shell_presenter_registry,
        shell_origin=trusted_shell_origin,
        activity_hub=agent_session_activity_hub,
    )
    sequential_http_endpoint = AppSequentialAgentRunsHttpEndpoint(
        app_home=app_home,
        plugin_source_roots=source_roots,
        mounted_runtime=mounted_runtime,
        authority_scope=authority_scope,
        challenge_custody=sequential_http_challenge_custody,
        command_coordinator=sequential_http_commands,
        response_construction_command_coordinator=(sequential_http_response_construction_commands),
        execution_lanes=sequential_http_execution_lanes,
        shell_origin=trusted_shell_origin,
        function_tool_control=agent_run_endpoints["function_tool_web_endpoint"],
    )
    agent_session_sequential_runner = (
        ProductionAgentSessionSequentialRunner(
            app_home=app_home,
            authority_scope=authority_scope,
            host_generation_id=mounted_runtime.computer_resources.host_generation_id,
            shell_origin=trusted_shell_origin,
            presenter_registry=web_shell_presenter_registry,
            runtime_snapshot=current_runtime_loading_result(mounted_runtime),
            computer_resources=mounted_runtime.computer_resources,
            challenge_custody=sequential_http_challenge_custody,
            command_coordinator=sequential_http_commands,
            generated_artifact_handoff=sequential_generated_artifact_handoff,
        )
        if trusted_shell_origin is not None and web_shell_presenter_registry is not None
        else None
    )
    agent_session_worker = (
        AgentSessionWorker(
            service=agent_session_service,
            command=agent_run_command,
            sequential_runner=agent_session_sequential_runner,
            authority_scope=authority_scope,
            generation_id=mounted_runtime.computer_resources.host_generation_id,
            activity_hub=agent_session_activity_hub,
        )
        if database_is_current
        else None
    )
    agent_session_endpoint = AppAgentSessionEndpoint(
        service=agent_session_service,
        worker=agent_session_worker,
        sequential_control=agent_session_sequential_runner,
        function_tool_control=agent_run_endpoints["function_tool_web_endpoint"],
        activity_hub=agent_session_activity_hub,
        provider_failure_code_reader=agent_sessions.AgentSessionProviderFailureCodeReader(
            app_home=app_home
        ),
    )

    def reconcile_runtime_ready_profiles() -> None:
        reconcile_sequential_preset_computer_selections(
            home=app_home,
            mounted_runtime=mounted_runtime,
        )
        if reconcile_standard_agentic_foundation_on_start:
            reconcile_standard_sequential_preset_resource(
                home=app_home,
                mounted_runtime=mounted_runtime,
                plugin_source_roots=source_roots,
            )

    oauth_endpoint = compose_oauth_endpoint(
        app_home, source_roots, mounted_runtime, core_port, web_shell_presenter_registry
    )
    lifespan_service = AppServerLifespan(
        mounted_runtime=mounted_runtime,
        computer_executions=computer_execution_endpoint,
        memory_wake_worker=memory_wake_worker,
        relevance_maintenance_worker=(
            None if production_relevance is None else production_relevance.maintenance_runtime
        ),
        agent_session_worker=agent_session_worker,
        trusted_shell_launch_issuer=trusted_shell_launch_issuer,
        browser_binding_coordinator=browser_binding_coordinator,
        web_shell_reattachment_registry=shell_session_reattachment_registry,
        web_shell_presenter_registry=web_shell_presenter_registry,
        sequential_http_challenge_custody=sequential_http_challenge_custody,
        sequential_http_execution_lanes=sequential_http_execution_lanes,
        runtime_ready_reconciliation=reconcile_runtime_ready_profiles,
        function_tool_presets_close=agent_run_endpoints["function_tool_preset_endpoint"].close,
        function_tool_runs_close=agent_run_endpoints["function_tool_web_endpoint"].close,
        oauth_setup_close=oauth_endpoint.close,
    )
    services = HttpServices(
        agent_run_defaults_endpoint=AppAgentRunDefaultsEndpoint(app_home=app_home),
        feedback_endpoint=LocalFeedbackCommands(app_home),
        operational_endpoint=AppOperationalEndpoint(
            app_home=app_home,
            mounted_runtime=mounted_runtime,
            plugin_source_roots=source_roots,
            maintenance_service=(
                None
                if production_relevance is None
                else production_relevance.maintenance_runtime.service
            ),
        ),
        skill_management_endpoint=AppSkillManagementEndpoint(home=app_home, roots=source_roots),
        oauth_callback_endpoint=oauth_endpoint,
        status_service=local_status_service(
            app_home,
            plugin_source_roots=source_roots,
            runtime_inspection_reader=lambda: mounted_runtime.runtime_inspection,
        ),
        lifespan_startup_service=lifespan_service,
        request_drain_signal=request_drain_signal,
        request_runtime_rollover=request_runtime_rollover,
        local_http_command_authority_verifier=local_http_command_authority_verifier,
        shell_authority_handoff_command=shell_authority_handoff_command,
        shell_session_reattachment_command=shell_session_reattachment_command,
        web_shell_presenter_bootstrap_command=web_shell_presenter_bootstrap_command,
        browser_binding_endpoint=browser_binding_endpoint,
        activated_plugin_contract_reader=AppActivatedPluginContractReader(
            app_home=app_home,
            plugin_source_roots=source_roots,
        ),
        agent_run_command=agent_run_command,
        agent_session_endpoint=agent_session_endpoint,
        **agent_run_endpoints,
        artifact_import_endpoint=AppArtifactImportEndpoint(
            app_home=app_home,
            plugin_source_roots=source_roots,
        ),
        model_embedding_target_preset_endpoint=AppModelEmbeddingTargetPresetEndpoint(
            app_home=app_home,
            plugin_source_roots=source_roots,
            runtime_snapshot=mounted_runtime,
        ),
        brane_registry_reader=AppBraneRegistryReader(app_home=app_home),
        capability_catalog_reader=AppCapabilityCatalogReader(
            plugin_source_roots=source_roots,
        ),
        capability_invocation_command=AppCapabilityInvocationCommand(
            app_home=app_home,
            plugin_source_roots=source_roots,
            runtime_loading_result=mounted_runtime,
        ),
        capability_invocation_preflight_reader=AppCapabilityInvocationPreflightReader(
            app_home=app_home,
            plugin_source_roots=source_roots,
            runtime_loading_result=mounted_runtime,
        ),
        local_http_capability_invocation_preflight_reader=(
            AppLocalHttpCapabilityInvocationPreflightReader(
                app_home=app_home,
                plugin_source_roots=source_roots,
                runtime_loading_result=mounted_runtime,
            )
        ),
        capability_invocation_trace_reader=AppCapabilityInvocationTraceReader(
            app_home=app_home,
        ),
        connection_command=AppConnectionCommand(
            app_home=app_home,
            plugin_source_roots=source_roots,
        ),
        connection_reader=AppConnectionReader(
            app_home=app_home,
            plugin_source_roots=source_roots,
        ),
        computer_execution_endpoint=computer_execution_endpoint,
        domain_record_endpoint=AppDomainRecordEndpoint(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            vault=secret_vault,
        ),
        domain_record_authority_endpoint=AppDomainRecordAuthorityEndpoint(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            vault=secret_vault,
        ),
        plugin_view_endpoint=AppPluginViewEndpoint(
            app_home=app_home,
            plugin_source_roots=source_roots,
        ),
        relevance_federation_endpoint=AppRelevanceFederationEndpoint(
            query_service=(
                relevance_federation_query_service
                if production_relevance is None
                else production_relevance.query_service
            ),
            authorization_ceremony=(
                None
                if production_relevance is None
                else production_relevance.authorization_ceremony
            ),
            maintenance_authorization_ceremony=(
                None
                if production_relevance is None
                else production_relevance.maintenance_authorization_ceremony
            ),
        ),
        event_ledger_reader=AppEventLedgerReader(app_home=app_home),
        memory_aware_agent_run_command=AppMemoryAwareAgentRunCommand(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
        ),
        memory_manager_endpoint=AppMemoryManagerEndpoint(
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
        model_provider_account_catalog_reader=AppModelProviderAccountCatalogReader(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
        ),
        object_store_reader=AppObjectStoreReader(app_home=app_home),
        onboarding_reader=AppOnboardingReader(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
        ),
        onboarding_command=AppOnboardingCommand(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
        ),
        permission_decision_reader=AppPermissionDecisionReader(
            app_home=app_home,
            plugin_source_roots=source_roots,
            runtime_loading_result=mounted_runtime,
        ),
        permission_promptability_reader=AppPermissionPromptabilityReader(
            app_home=app_home,
            plugin_source_roots=source_roots,
            runtime_loading_result=mounted_runtime,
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
        plugin_lifecycle_command=AppPluginLifecycleCommand(
            app_home=app_home,
            plugin_source_roots=source_roots,
        ),
        plugin_settings_service=AppPluginSettingsService(
            app_home=app_home,
            plugin_source_roots=source_roots,
            runtime_snapshot=mounted_runtime,
        ),
        plugin_settings_schema_catalog_reader=AppPluginSettingsSchemaCatalogReader(
            plugin_source_roots=source_roots,
        ),
        plugin_list_reader=AppPluginListReader(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
        ),
        plugin_preflight_reader=AppPluginPreflightReader(
            app_home=app_home,
            plugin_source_roots=source_roots,
        ),
        plugin_registry_source_endpoint=AppPluginRegistrySourceEndpoint(
            app_home=app_home,
            recommendation=registry_recommendation,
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
            mounted_runtime=mounted_runtime,
            vault=secret_vault,
        ),
        sequential_agent_runs_http_endpoint=sequential_http_endpoint,
        setting_registry_reader=AppSettingRegistryReader(app_home=app_home),
        spatial_semantic_neighborhood_endpoint=AppRelevanceMessageNeighborhoodEndpoint(
            app_home=app_home,
            query_service=(
                None if production_relevance is None else production_relevance.query_service
            ),
        ),
        spatial_semantic_record_neighborhood_endpoint=None,
    )
    app = create_asgi_app(services=services)
    app.state.plugin_runtime = mounted_runtime
    if shell_authority_handoff_url is not None:
        app.state.shell_authority_handoff_launch_url = shell_authority_handoff_url
    if trusted_shell_launch_issuer is not None:
        app.state.trusted_shell_launch_issuer = trusted_shell_launch_issuer
    if browser_binding_coordinator is not None:
        app.state.browser_binding_coordinator = browser_binding_coordinator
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

    request_drain_signal = asyncio.Event()
    development_binding = (
        None
        if shell_launch_url is None
        else prepare_development_shell_binding(
            app_home=app_home, shell_url=shell_origin_from_launch_url(shell_launch_url)
        )
    )
    app = create_server_app(
        app_home=app_home,
        core_port=port,
        plugin_source_roots=plugin_source_roots,
        local_shell_authority_handoff_shell_url=shell_launch_url,
        installed_runtime_installation_id=(
            None if development_binding is None else development_binding.installation_id
        ),
        supervisor_lifetime_id=None if development_binding is None else str(uuid4()),
        request_drain_signal=request_drain_signal,
        reconcile_standard_agentic_foundation_on_start=True,
    )
    launch_url = getattr(app.state, "shell_authority_handoff_launch_url", None)
    if launch_url is not None:
        print(f"Trusted Web Shell launch URL: {launch_url}", flush=True)
        delattr(app.state, "shell_authority_handoff_launch_url")
        del launch_url
    _run_uvicorn(
        uvicorn=uvicorn,
        app=app,
        host=host,
        port=port,
        request_drain_signal=request_drain_signal,
        timeout_graceful_shutdown=SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS,
    )
    return 0


def _run_uvicorn(
    app: Any,
    *,
    uvicorn: Any,
    host: str,
    port: int,
    request_drain_signal: asyncio.Event,
    timeout_graceful_shutdown: int,
) -> None:
    class RequestDrainServer(uvicorn.Server):
        def handle_exit(self, sig: int, frame: FrameType | None) -> None:
            request_drain_signal.set()
            super().handle_exit(sig, frame)

    config = uvicorn.Config(
        app,
        access_log=False,
        host=host,
        port=port,
        timeout_graceful_shutdown=timeout_graceful_shutdown,
    )
    server = RequestDrainServer(config=config)
    with suppress(KeyboardInterrupt):  # pragma: full coverage
        server.run()
    if not server.started:
        raise SystemExit(1)


def _generate_http_command_authority_secret() -> str:
    return generate_local_http_command_authority_token()


def _generate_shell_handoff_secret() -> str:
    return generate_shell_authority_handoff_code()


def _generate_web_shell_presenter_handoff_secret() -> str:
    return generate_web_shell_presenter_handoff_code()


def shell_authority_handoff_launch_url(
    *,
    shell_url: str,
    handoff_code: str,
    presenter_handoff_code: str | None = None,
) -> str:
    _require_valid_shell_authority_handoff_shell_url(shell_url)
    validated_handoff_code = _require_valid_shell_authority_handoff_code(handoff_code)
    base_without_fragment = shell_url.partition("#")[0]
    fragment = f"branespace_handoff={validated_handoff_code}"
    if presenter_handoff_code is not None:
        exact_presenter_code = _require_valid_web_shell_presenter_handoff_code(
            presenter_handoff_code
        )
        if hmac.compare_digest(validated_handoff_code, exact_presenter_code):
            raise ShellAuthorityHandoffCodeError(WEB_SHELL_PRESENTER_HANDOFF_CODE_ERROR)
        fragment = f"{fragment}&branespace_presenter_handoff={exact_presenter_code}"
    return f"{base_without_fragment}#{fragment}"


def shell_origin_from_launch_url(shell_url: str) -> str:
    _require_valid_shell_authority_handoff_shell_url(shell_url)
    parts = urlsplit(shell_url)
    hostname = parts.hostname
    port = parts.port
    assert hostname is not None
    assert port is not None
    serialized_host = f"[{hostname}]" if hostname == "::1" else hostname
    return f"{parts.scheme.lower()}://{serialized_host}:{port}"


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


def _require_valid_web_shell_presenter_handoff_code(handoff_code: str) -> str:
    try:
        return WebShellPresenterBootstrap(handoff_code=handoff_code).handoff_code
    except WebShellPresenterValidationError:
        raise ShellAuthorityHandoffCodeError(WEB_SHELL_PRESENTER_HANDOFF_CODE_ERROR) from None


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


def require_server_dependency(module_name: str) -> None:
    if find_spec(module_name) is None:
        raise ServerDependencyError(
            f"HTTP server dependencies are not installed. {SERVER_EXTRA_INSTALL_HINT}"
        )
