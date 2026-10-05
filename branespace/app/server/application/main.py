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
from uuid import RFC_4122, UUID

import branespace.app.services.agents.sessions as agent_sessions
from branespace.app.runtime.inspection.status import local_status_service
from branespace.app.server.application.lifespan import AppServerLifespan
from branespace.app.server.application.shell_launch import (
    SHELL_AUTHORITY_HANDOFF_CODE_ERROR as SHELL_AUTHORITY_HANDOFF_CODE_ERROR,
)
from branespace.app.server.application.shell_launch import (
    SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR as SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR,
)
from branespace.app.server.application.shell_launch import (
    SHELL_AUTHORITY_HANDOFF_LOOPBACK_HOSTNAMES as SHELL_AUTHORITY_HANDOFF_LOOPBACK_HOSTNAMES,
)
from branespace.app.server.application.shell_launch import (
    WEB_SHELL_PRESENTER_HANDOFF_CODE_ERROR as WEB_SHELL_PRESENTER_HANDOFF_CODE_ERROR,
)
from branespace.app.server.application.shell_launch import (
    ShellAuthorityHandoffCodeError as ShellAuthorityHandoffCodeError,
)
from branespace.app.server.application.shell_launch import (
    ShellAuthorityHandoffLaunchUrlError as ShellAuthorityHandoffLaunchUrlError,
)
from branespace.app.server.application.shell_launch import (
    _require_valid_shell_authority_handoff_code,
    _require_valid_shell_authority_handoff_shell_url,
)
from branespace.app.server.application.shell_launch import (
    shell_authority_handoff_launch_url as shell_authority_handoff_launch_url,
)
from branespace.app.server.application.shell_launch import (
    shell_origin_from_launch_url as shell_origin_from_launch_url,
)
from branespace.app.server.features.extensions.update_setup.endpoint import compose_update_setup
from branespace.app.server.features.governance.channel_setup.composition import (
    AppChannelSetupEndpoint,
)
from branespace.app.services.agents.debugging.capture import AgentModelInputCaptureStore
from branespace.app.services.agents.runs.sequential.execution.foreground.artifact_handoff import (
    SequentialGeneratedArtifactHandoff,
)
from branespace.app.services.agents.runs.sequential.http.challenge.custody import (
    SequentialHttpChallengeCustodyManager,
)
from branespace.app.services.agents.runs.sequential.http.commands.commands import (
    SequentialHttpAgentRunCommandCoordinator,
)
from branespace.app.services.agents.runs.sequential.http.commands.idempotency import (
    SequentialHttpIdempotencyCoordinator,
)
from branespace.app.services.agents.runs.sequential.http.commands.sqlite_metadata import (
    SQLiteSequentialHttpDurableMetadataAdapter,
)
from branespace.app.services.agents.runs.sequential.http.construction.commands import (
    SequentialHttpResponseConstructionCommandCoordinator,
)
from branespace.app.services.agents.runs.sequential.http.construction.production_owner import (
    ProductionSequentialHttpResponseConstructionChallengeOwnerFactory,
)
from branespace.app.services.agents.runs.sequential.http.construction.sqlite_metadata import (
    SQLiteSequentialHttpResponseConstructionMetadataAdapter,
)
from branespace.app.services.agents.runs.sequential.http.owner.live_execution import (
    ProductionSequentialHttpConsumedRunExecutor,
)
from branespace.app.services.agents.runs.sequential.http.owner.production_owner import (
    ProductionSequentialHttpChallengeOwnerFactory,
)
from branespace.app.services.agents.sessions.runtime.sequential_runtime import (
    ProductionAgentSessionSequentialRunner,
)
from branespace.app.services.computer_executions.custody.gates import ComputerExecutionProcessGates
from branespace.app.services.extensions.management.lifecycle.admission import (
    PluginLifecycleAdmission,
)
from branespace.app.services.extensions.management.skills.catalog import skill_source_roots
from branespace.app.services.extensions.registry_sources import (
    plugin_registry_source_recommendation_from_environment,
)
from branespace.app.services.extensions.runtime import (
    current_runtime_loading_result,
    load_and_mount_plugin_runtime,
)
from branespace.app.services.feedback import LocalFeedbackCommands
from branespace.app.services.governance.computer_delegation_policy import (
    ComputerDelegationPolicyUnavailable,
    initialize_computer_delegation_policy,
)
from branespace.app.services.governance.local_access.browser_bindings import (
    BrowserBindingAuthorityCoordinator,
    BrowserBindingAuthorityGate,
)
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.app.services.governance.local_access.http_command_authority import (
    generate_local_http_command_authority_token as _generate_http_command_authority_secret,
)
from branespace.app.services.governance.local_access.shell_authority_handoff import (
    DEFAULT_SHELL_AUTHORITY_HANDOFF_TTL_SECONDS,
    InMemoryShellAuthorityHandoffCommand,
)
from branespace.app.services.governance.local_access.shell_authority_handoff import (
    generate_shell_authority_handoff_code as _generate_shell_handoff_secret,
)
from branespace.app.services.governance.local_access.shell_session_reattachment import (
    InMemoryShellSessionReattachmentRegistry,
)
from branespace.app.services.governance.local_access.trusted_shell_launch import (
    TrustedShellLaunchIssuer,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WEB_SHELL_PRESENTER_HANDOFF_TTL_SECONDS,
    InMemoryWebShellPresenterRegistry,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    generate_web_shell_presenter_handoff_code as _generate_web_shell_presenter_handoff_secret,
)
from branespace.app.services.governance.remote_channels.supervisor import ChannelHostSupervisor
from branespace.app.services.memory.revectorizations.execution.wake_worker import (
    MemoryRevectorizationWakeWorker,
)
from branespace.app.services.onboarding.runtime_reconciliation import (
    reconcile_ready_profiles,
)
from branespace.app.services.relevance.runtime.production import (
    create_production_relevance_composition,
)
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.data_layer.sqlite.database.manager import database_path, inspect_database
from branespace.data_layer.sqlite.extensions.plugins.agent_activity import (
    has_pending_agent_activity,
)
from branespace.data_layer.sqlite.governance.local_shell_browser_bindings import (
    SQLiteLocalShellBrowserBindingStore,
)

from ..features.agents.agent_runs.composition import (
    AppAgentRunCommand,
    AppMemoryAwareAgentRunCommand,
    compose_agent_run_metadata_endpoints,
)
from ..features.agents.agent_runs.sequential_composition import AppSequentialAgentRunsHttpEndpoint
from ..features.agents.agent_runs.sequential_execution_lanes import (
    SequentialHttpServerExecutionLanes,
)
from ..features.agents.agent_sessions.endpoints import compose_session_endpoints
from ..features.agents.response_construction_selection import (
    AppResponseConstructionSelectionEndpoint,
)
from ..features.artifacts.composition import AppArtifactImportEndpoint
from ..features.computer_executions.composition import AppComputerExecutionEndpoint
from ..features.extensions.domain_record_authorities import AppDomainRecordAuthorityEndpoint
from ..features.extensions.domain_records.composition import AppDomainRecordEndpoint
from ..features.extensions.plugin_management.composition import (
    AppActivatedPluginContractReader,
    AppPluginContractCatalogReader,
    AppPluginLifecycleCommand,
    AppPluginListReader,
    AppPluginPreflightReader,
    AppPluginSettingsService,
)
from ..features.extensions.plugin_management.settings_schemas import (
    AppPluginSettingsSchemaCatalogReader,
)
from ..features.extensions.plugin_management.skills import AppSkillManagementEndpoint
from ..features.extensions.plugin_registry_sources.composition import (
    AppPluginRegistrySourceEndpoint,
)
from ..features.extensions.plugin_runtime.composition import (
    AppPluginRuntimeInspectionReader,
    AppPluginRuntimeObservationRecorder,
)
from ..features.extensions.plugin_runtime.composition import (
    runtime_loaded_plugin_ids as runtime_loaded_plugin_ids,
)
from ..features.extensions.plugin_views.composition import AppPluginViewEndpoint
from ..features.governance.agent_run_policy import AppAgentRunPolicyEndpoint
from ..features.governance.capabilities.composition import (
    AppCapabilityCatalogReader,
    AppCapabilityInvocationCommand,
    AppCapabilityInvocationPreflightReader,
    AppCapabilityInvocationTraceReader,
    AppLocalHttpCapabilityInvocationPreflightReader,
)
from ..features.governance.computer_delegation_policy import AppComputerDelegationPolicyEndpoint
from ..features.governance.connections.composition import AppConnectionCommand, AppConnectionReader
from ..features.governance.connections.oauth import compose_oauth_endpoint
from ..features.governance.local_access.composition import (
    AppBrowserBindingEndpoint,
    AppShellAuthorityHandoffCommand,
    AppShellSessionReattachmentCommand,
    AppWebShellPresenterBootstrapCommand,
)
from ..features.governance.permissions.composition import (
    AppPermissionDecisionReader,
    AppPermissionGrantAuditReader,
    AppPermissionGrantReader,
    AppPermissionPromptabilityReader,
    AppPermissionRecoveryCommand,
)
from ..features.governance.secrets.composition import AppSecretCommand
from ..features.memory.composition import AppMemoryRevectorizationEndpoint
from ..features.memory.manager_composition import AppMemoryManagerEndpoint
from ..features.model_embedding_target_presets.composition import (
    AppModelEmbeddingTargetPresetEndpoint,
)
from ..features.models.composition import (
    AppModelProviderAccountCatalogReader,
    AppModelProviderOptionsReader,
    AppModelTokenUsageReader,
)
from ..features.onboarding.composition import AppOnboardingCommand, AppOnboardingReader
from ..features.operational_status import AppOperationalEndpoint
from ..features.relevance_federation import (
    AppRelevanceFederationEndpoint,
    RelevanceFederationQueryService,
)
from ..features.spatial_semantic_neighborhoods.relevance import (
    AppRelevanceMessageNeighborhoodEndpoint,
)
from ..features.substrate_inspection.composition import (
    AppBraneRegistryReader,
    AppEventLedgerReader,
    AppObjectStoreReader,
    AppRelationRegistryReader,
    AppRuntimeReader,
    AppSettingRegistryReader,
)
from ..features.substrate_inspection.notifications import AppNotificationCenterEndpoint
from .runtime_restart import AppRuntimeRestartCommand

DEFAULT_SERVER_HOST = "127.0.0.1"
DEFAULT_SERVER_PORT = 8765
# Give ordinary request tasks a brief drain window, then let Uvicorn cancel the
# transport task and enter ASGI lifespan shutdown. Long sequential work is
# shielded from transport cancellation and is settled there by host custody.
SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS = 1
SERVER_EXTRA_INSTALL_HINT = 'Install with: python -m pip install -e ".[server]"'
WEB_SHELL_PRESENTER_ACTOR_ID = "local.node.operator"


class ServerDependencyError(RuntimeError):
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
    request_runtime_restart: Callable[[], bool] | None = None,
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
    if database_is_current:
        # Preserve diagnostics; policy and response-selection reads fail closed
        # while legacy custody cannot be converted canonically.
        with suppress(ComputerDelegationPolicyUnavailable):
            initialize_computer_delegation_policy(home=app_home)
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

    lifecycle_admission = PluginLifecycleAdmission(
        has_pending_activity=lambda: has_pending_agent_activity(database_path(app_home)),
    )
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
        lifecycle_admission=lifecycle_admission,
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
    model_input_capture = AgentModelInputCaptureStore()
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
        model_input_capture=model_input_capture,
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
            model_input_capture=model_input_capture,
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
        lifecycle_admission=lifecycle_admission,
        model_input_capture=model_input_capture,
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
        lifecycle_admission=lifecycle_admission,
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
            mounted_runtime=mounted_runtime,
            plugin_source_roots=source_roots,
        )
        if trusted_shell_origin is not None and web_shell_presenter_registry is not None
        else None
    )
    agent_session_worker, session_endpoints, routing_close = compose_session_endpoints(
        app_home=app_home,
        source_roots=source_roots,
        mounted_runtime=mounted_runtime,
        database_is_current=database_is_current,
        service=agent_session_service,
        command=agent_run_command,
        sequential_runner=agent_session_sequential_runner,
        agent_run_endpoints=agent_run_endpoints,
        activity_hub=agent_session_activity_hub,
        authority_scope=authority_scope,
        lifecycle_admission=lifecycle_admission,
        presenter_registry=web_shell_presenter_registry,
        shell_origin=trusted_shell_origin,
    )

    def reconcile_runtime_ready_profiles() -> None:
        reconcile_ready_profiles(
            home=app_home,
            mounted_runtime=mounted_runtime,
            plugin_source_roots=source_roots,
            reconcile_standard=reconcile_standard_agentic_foundation_on_start,
        )

    oauth_endpoint = compose_oauth_endpoint(
        app_home, source_roots, mounted_runtime, core_port, web_shell_presenter_registry
    )
    channel_host_supervisor = (
        ChannelHostSupervisor(
            home=app_home,
            roots=source_roots,
            mounted=mounted_runtime,
            lifecycle_admission=lifecycle_admission,
        )
        if database_is_current
        else None
    )
    lifespan_service = AppServerLifespan(
        scheduler=session_endpoints["scheduler_endpoint"],
        mounted_runtime=mounted_runtime,
        computer_executions=computer_execution_endpoint,
        memory_wake_worker=memory_wake_worker,
        relevance_maintenance_worker=production_relevance,
        agent_session_worker=agent_session_worker,
        channel_host_supervisor=channel_host_supervisor,
        trusted_shell_launch_issuer=trusted_shell_launch_issuer,
        browser_binding_coordinator=browser_binding_coordinator,
        web_shell_reattachment_registry=shell_session_reattachment_registry,
        web_shell_presenter_registry=web_shell_presenter_registry,
        sequential_http_challenge_custody=sequential_http_challenge_custody,
        sequential_http_execution_lanes=sequential_http_execution_lanes,
        runtime_ready_reconciliation=reconcile_runtime_ready_profiles,
        function_tool_presets_close=agent_run_endpoints["function_tool_preset_endpoint"].close,
        function_tool_runs_close=agent_run_endpoints["function_tool_web_endpoint"].close,
        routing_close=routing_close,
        agent_debugger_close=model_input_capture.close,
        agent_debugger_prune=model_input_capture.prune,
        oauth_setup_close=oauth_endpoint.close,
    )
    services = HttpServices(
        channel_setup_endpoint=AppChannelSetupEndpoint(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            supervisor=channel_host_supervisor,
            presenter_registry=web_shell_presenter_registry,
            shell_origin=trusted_shell_origin,
        ),
        agent_run_policy_endpoint=AppAgentRunPolicyEndpoint(app_home=app_home),
        computer_delegation_policy_endpoint=AppComputerDelegationPolicyEndpoint(app_home=app_home),
        response_construction_selection_endpoint=AppResponseConstructionSelectionEndpoint(
            app_home=app_home
        ),
        feedback_endpoint=LocalFeedbackCommands(app_home),
        notification_center_endpoint=AppNotificationCenterEndpoint(app_home=app_home),
        operational_endpoint=AppOperationalEndpoint(
            app_home=app_home,
            mounted_runtime=mounted_runtime,
            plugin_source_roots=source_roots,
            reporting_complete=(
                None
                if production_relevance is None
                else production_relevance.query_service.require_reporting_complete
            ),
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
        runtime_restart_command=AppRuntimeRestartCommand(
            mounted_runtime.computer_resources.host_generation_id,
            request_runtime_restart,
        ),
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
        **session_endpoints,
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
            mounted_runtime=mounted_runtime,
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
            mounted_runtime=mounted_runtime,
        ),
        update_setup_endpoint=compose_update_setup(
            app_home,
            source_roots,
            mounted_runtime,
            web_shell_presenter_registry,
            trusted_shell_origin,
            agent_run_endpoints,
            production_relevance,
        ),
        relevance_federation_endpoint=AppRelevanceFederationEndpoint(
            maintenance_runtime=(
                None if production_relevance is None else production_relevance.maintenance_runtime
            ),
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
            lifecycle_admission=lifecycle_admission,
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
        model_token_usage_reader=AppModelTokenUsageReader(app_home=app_home),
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
            lifecycle_admission=lifecycle_admission,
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
            lifecycle_admission=lifecycle_admission,
            mounted_runtime=mounted_runtime,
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
    app.state.begin_request_drain = lifespan_service.begin_request_drain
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
    require_server_dependency("uvicorn")
    if shell_launch_url is not None:
        _require_valid_shell_authority_handoff_shell_url(shell_launch_url)
        from branespace.app.runtime.web_shell.development_supervisor import run_development_server

        return run_development_server(
            app_home=app_home,
            host=host,
            port=port,
            plugin_source_roots=tuple(Path(root) for root in plugin_source_roots),
            shell_launch_url=shell_launch_url,
        )

    import uvicorn

    request_drain_signal = asyncio.Event()
    app = create_server_app(
        app_home=app_home,
        core_port=port,
        plugin_source_roots=plugin_source_roots,
        local_shell_authority_handoff_shell_url=shell_launch_url,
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


def require_server_dependency(module_name: str) -> None:
    if find_spec(module_name) is None:
        raise ServerDependencyError(
            f"HTTP server dependencies are not installed. {SERVER_EXTRA_INSTALL_HINT}"
        )
