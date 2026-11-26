from __future__ import annotations

import asyncio
import hmac
import os
from collections.abc import Callable, Iterable
from contextlib import suppress
from pathlib import Path
from typing import Any
from uuid import RFC_4122, UUID

import branespace.app.services.agents.sessions as agent_sessions
from branespace.app.runtime.inspection.status import local_status_service
from branespace.app.server.application import local_storage
from branespace.app.server.application.lifespan import AppServerLifespan
from branespace.app.server.application.local_transport import require_server_dependency
from branespace.app.server.application.local_transport import run_local_uvicorn as _run_uvicorn
from branespace.app.server.application.sequential import compose_sequential_http_commands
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
from branespace.app.server.application.update_preparation import compose_server_update_preparation
from branespace.app.server.features.extensions.update_setup.endpoint import compose_update_setup
from branespace.app.server.features.governance.channel_setup.composition import (
    compose_channel_services,
)
from branespace.app.server.features.governance.local_access.identity import LocalIdentityReader
from branespace.app.server.features.governance.local_access.managed_composition import (
    compose_local_managed_services,
)
from branespace.app.server.features.substrate_inspection.storage import AppCoreStorageReader
from branespace.app.services.agents.debugging.capture import AgentModelInputCaptureStore
from branespace.app.services.agents.sessions.runtime.sequential_runtime import (
    ProductionAgentSessionSequentialRunner,
)
from branespace.app.services.computer_executions.custody.gates import ComputerExecutionProcessGates
from branespace.app.services.extensions.management.lifecycle.activity import (
    selected_agent_activity_reader,
)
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
from branespace.app.services.memory.revectorizations.execution.wake_worker import (
    MemoryRevectorizationWakeWorker,
)
from branespace.app.services.onboarding.runtime_reconciliation import (
    reconcile_ready_profiles,
)
from branespace.app.services.onboarding.storage import onboarding_storage_from_selection
from branespace.app.services.relevance.runtime.production import (
    create_production_relevance_composition,
)
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.bootstrap.storage.runtime import personal_storage_runtime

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
from ..features.governance.capabilities.composition import compose_capability_endpoints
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
WEB_SHELL_PRESENTER_ACTOR_ID = "local.node.operator"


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
    record_preparation=None,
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
    with local_storage.storage_for_composition(app_home) as (
        selected_storage,
        conversation_storage,
        database_is_current,
    ):
        from branespace.app.services.extensions.registry_acquisition.sources import (
            acquired_source_roots,
        )

        if database_is_current:
            source_roots = acquired_source_roots(
                app_home,
                source_roots,
                storage_provider=selected_storage.plugin_configuration_storage(),
            )
        native_statistics = local_storage.optional_native_statistics(selected_storage)
        memory_native_layouts = (
            selected_storage.memory_native_vector_layouts() if database_is_current else None
        )
        onboarding_storage = onboarding_storage_from_selection(selected_storage)
        profile_storage = local_storage.compose_sequential_profile_storage(
            conversation_storage, full_personal=database_is_current
        )
        mounted_runtime = load_and_mount_plugin_runtime(
            storage_provider=conversation_storage,
            native_stats_repository=native_statistics,
            memory_native_vector_layouts=memory_native_layouts,
            home=app_home,
            plugin_source_roots=source_roots,
            observation_recorder=(
                AppPluginRuntimeObservationRecorder(storage_provider=conversation_storage)
                if database_is_current
                else None
            ),
        )
        memory_revectorization_wake_worker = MemoryRevectorizationWakeWorker(
            native_vector_layouts=memory_native_layouts,
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
        )
        computer_execution_process_gates = ComputerExecutionProcessGates()
        computer_execution_endpoint = AppComputerExecutionEndpoint(
            app_home=app_home,
            storage_provider=conversation_storage,
            mounted_runtime=mounted_runtime,
            process_gates=computer_execution_process_gates,
        )
        if database_is_current:
            # Preserve diagnostics; policy and response-selection reads fail closed
            # while legacy custody cannot be converted canonically.
            with suppress(ComputerDelegationPolicyUnavailable):
                initialize_computer_delegation_policy(storage_provider=conversation_storage)
        secret_vault = default_secret_vault_registry()
        production_relevance = (
            create_production_relevance_composition(
                native_vector_layouts=selected_storage.native_vector_layouts(),
                app_home=app_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                vault=secret_vault,
            )
            if database_is_current and relevance_federation_query_service is None
            else None
        )
        # Optional wake work still requires its admitted full personal profile.
        memory_wake_worker = memory_revectorization_wake_worker if database_is_current else None
        from branespace.surfaces.http.application.asgi import create_asgi_app
        from branespace.surfaces.http.application.services import HttpServices

        lifecycle_admission = PluginLifecycleAdmission(
            has_pending_activity=selected_agent_activity_reader(
                app_home, storage_provider=conversation_storage
            ),
        )
        runtime_reader = AppRuntimeReader(app_home=app_home, storage_provider=conversation_storage)
        authority_token = _generate_http_command_authority_secret()
        authority_scope = f"app_home:{app_home}"
        local_http_command_authority_verifier = LocalHttpCommandAuthorityVerifier(
            expected_token=authority_token,
            authority_scope=authority_scope,
        )
        agent_run_command = AppAgentRunCommand(
            storage_provider=conversation_storage,
            app_home=app_home,
            plugin_source_roots=source_roots,
            runtime_loading_result=mounted_runtime,
            lifecycle_admission=lifecycle_admission,
        )
        agent_session_service = local_storage.compose_agent_session_service(
            app_home,
            source_roots,
            conversation_storage,
            full_personal=database_is_current,
            native_statistics=native_statistics,
            expected_history=mounted_runtime.loading_result._publication_metadata.history,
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
                local_shell_authority_handoff_shell_url is None
                or issue_initial_trusted_shell_launch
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
                    selected_storage.browser_binding_storage()
                    if installed_runtime_installation_id is not None
                    else None
                )
                browser_binding_gate = (
                    BrowserBindingAuthorityGate(
                        store=browser_binding_store,
                        installation_id=installed_runtime_installation_id,
                        shell_origin=trusted_shell_origin,
                        expected_history=mounted_runtime.loading_result._publication_metadata.history,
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
                    binding_observation_validator=(
                        None
                        if browser_binding_gate is None
                        else browser_binding_gate.allows_preliminary
                    ),
                    binding_snapshot_validator=(
                        None
                        if browser_binding_gate is None
                        else browser_binding_gate.allows_in_storage
                    ),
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
                    browser_binding_endpoint = AppBrowserBindingEndpoint(
                        browser_binding_coordinator
                    )
                if handoff_code is not None and presenter_handoff_code is not None:
                    shell_authority_handoff_url = shell_authority_handoff_launch_url(
                        shell_url=local_shell_authority_handoff_shell_url,
                        handoff_code=handoff_code,
                        presenter_handoff_code=presenter_handoff_code,
                    )
        model_input_capture = AgentModelInputCaptureStore()
        (
            sequential_http_challenge_custody,
            sequential_http_commands,
            sequential_generated_artifact_handoff,
            sequential_http_response_construction_commands,
        ) = compose_sequential_http_commands(
            app_home=app_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            authority_scope=authority_scope,
            computer_execution_process_gates=computer_execution_process_gates,
            web_shell_presenter_registry=web_shell_presenter_registry,
            trusted_shell_origin=trusted_shell_origin,
            model_input_capture=model_input_capture,
        )
        sequential_http_execution_lanes = SequentialHttpServerExecutionLanes()
        agent_run_endpoints = compose_agent_run_metadata_endpoints(
            app_home,
            source_roots,
            mounted_runtime,
            storage_provider=conversation_storage,
            expected_history=mounted_runtime.loading_result._publication_metadata.history,
            computer_process_gates=computer_execution_process_gates,
            presenter_registry=web_shell_presenter_registry,
            shell_origin=trusted_shell_origin,
            activity_hub=agent_session_activity_hub,
            lifecycle_admission=lifecycle_admission,
            model_input_capture=model_input_capture,
            sequential_storage_context=profile_storage,
        )
        sequential_http_endpoint = AppSequentialAgentRunsHttpEndpoint(
            app_home=app_home,
            storage_provider=conversation_storage,
            expected_history=mounted_runtime.loading_result._publication_metadata.history,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            authority_scope=authority_scope,
            challenge_custody=sequential_http_challenge_custody,
            command_coordinator=sequential_http_commands,
            response_construction_command_coordinator=(
                sequential_http_response_construction_commands
            ),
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
        agent_session_worker, agent_work_polling, session_endpoints, routing_close = (
            compose_session_endpoints(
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
                storage_provider=conversation_storage,
                relevance_maintenance=None
                if production_relevance is None
                else production_relevance.maintenance_runtime,
            )
        )

        def reconcile_runtime_ready_profiles() -> None:
            reconcile_ready_profiles(
                home=app_home,
                mounted_runtime=mounted_runtime,
                plugin_source_roots=source_roots,
                reconcile_standard=reconcile_standard_agentic_foundation_on_start,
                storage_context=profile_storage,
            )

        oauth_endpoint = compose_oauth_endpoint(
            app_home,
            source_roots,
            mounted_runtime,
            core_port,
            web_shell_presenter_registry,
            storage_provider=conversation_storage,
        )
        channel_host_supervisor, channel_setup_endpoint = compose_channel_services(
            home=app_home,
            roots=source_roots,
            mounted=mounted_runtime,
            storage_provider=conversation_storage,
            presenter_registry=web_shell_presenter_registry,
            shell_origin=trusted_shell_origin,
            lifecycle_admission=lifecycle_admission,
            database_is_current=database_is_current,
        )
        managed_local = compose_local_managed_services(
            home=app_home,
            shell_origin=trusted_shell_origin,
            mounted_runtime=mounted_runtime,
            plugin_source_roots=source_roots,
            vault=secret_vault,
            storage_provider=conversation_storage,
        )
        lifespan_service = AppServerLifespan(
            scheduler=session_endpoints["scheduler_endpoint"],
            agent_work_polling=agent_work_polling,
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
            managed_context_close=managed_local.close,
            storage_close=selected_storage.close,
        )
        services = HttpServices(
            core_storage_reader=AppCoreStorageReader(selected_storage),
            local_identity_reader=LocalIdentityReader(storage_provider=conversation_storage),
            managed_context_endpoint=managed_local.contexts,
            managed_conversation_endpoint=managed_local.conversations,
            managed_queue_endpoint=managed_local.queue,
            channel_setup_endpoint=channel_setup_endpoint,
            agent_run_policy_endpoint=AppAgentRunPolicyEndpoint(
                app_home=app_home, storage_provider=conversation_storage
            ),
            computer_delegation_policy_endpoint=AppComputerDelegationPolicyEndpoint(
                storage_provider=conversation_storage
            ),
            response_construction_selection_endpoint=AppResponseConstructionSelectionEndpoint(
                storage_provider=conversation_storage
            ),
            feedback_endpoint=LocalFeedbackCommands(
                app_home, storage_provider=conversation_storage
            ),
            notification_center_endpoint=AppNotificationCenterEndpoint(
                app_home=app_home,
                storage_provider=conversation_storage,
                expected_history=mounted_runtime.loading_result._publication_metadata.history,
            ),
            operational_endpoint=AppOperationalEndpoint(
                app_home=app_home,
                storage_provider=conversation_storage,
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
            skill_management_endpoint=AppSkillManagementEndpoint(
                home=app_home, roots=source_roots, storage_provider=conversation_storage
            ),
            oauth_callback_endpoint=oauth_endpoint,
            status_service=local_status_service(
                app_home,
                storage_provider=conversation_storage,
                plugin_source_roots=source_roots,
                runtime_inspection_reader=lambda: mounted_runtime.runtime_inspection,
            ),
            lifespan_startup_service=lifespan_service,
            request_drain_signal=request_drain_signal,
            request_runtime_rollover=request_runtime_rollover,
            request_record_preparation=(
                record_preparation.request_after_response if record_preparation else None
            ),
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
                storage_provider=conversation_storage,
            ),
            agent_run_command=agent_run_command,
            **session_endpoints,
            **agent_run_endpoints,
            artifact_import_endpoint=AppArtifactImportEndpoint(
                app_home=app_home,
                plugin_source_roots=source_roots,
                storage_provider=conversation_storage,
            ),
            model_embedding_target_preset_endpoint=AppModelEmbeddingTargetPresetEndpoint(
                storage_provider=conversation_storage,
                app_home=app_home,
                plugin_source_roots=source_roots,
                runtime_snapshot=mounted_runtime,
            ),
            brane_registry_reader=AppBraneRegistryReader(
                app_home=app_home, storage_provider=conversation_storage
            ),
            **compose_capability_endpoints(
                app_home=app_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                storage_provider=conversation_storage,
            ),
            connection_command=AppConnectionCommand(
                storage_provider=conversation_storage,
                app_home=app_home,
                plugin_source_roots=source_roots,
            ),
            connection_reader=AppConnectionReader(
                storage_provider=conversation_storage,
                app_home=app_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
            ),
            computer_execution_endpoint=computer_execution_endpoint,
            domain_record_endpoint=AppDomainRecordEndpoint(
                storage_provider=conversation_storage,
                app_home=app_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                vault=secret_vault,
            ),
            domain_record_authority_endpoint=AppDomainRecordAuthorityEndpoint(
                app_home=app_home,
                storage_provider=conversation_storage,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                vault=secret_vault,
            ),
            plugin_view_endpoint=AppPluginViewEndpoint(
                app_home=app_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                storage_provider=conversation_storage,
            ),
            update_setup_endpoint=compose_update_setup(
                app_home,
                source_roots,
                mounted_runtime,
                web_shell_presenter_registry,
                trusted_shell_origin,
                agent_run_endpoints,
                production_relevance,
                storage_provider=conversation_storage,
            ),
            relevance_federation_endpoint=AppRelevanceFederationEndpoint(
                maintenance_runtime=(
                    None
                    if production_relevance is None
                    else production_relevance.maintenance_runtime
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
            event_ledger_reader=AppEventLedgerReader(
                app_home=app_home, storage_provider=conversation_storage
            ),
            memory_aware_agent_run_command=AppMemoryAwareAgentRunCommand(
                native_stats_repository=native_statistics,
                storage_provider=conversation_storage,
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
                storage_provider=conversation_storage,
                app_home=app_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                wake_worker=memory_revectorization_wake_worker,
            ),
            model_token_usage_reader=(
                None
                if native_statistics is None
                else AppModelTokenUsageReader(repository=native_statistics)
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
                storage_context=onboarding_storage,
                app_home=app_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
            ),
            onboarding_command=AppOnboardingCommand(
                storage_context=onboarding_storage,
                app_home=app_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                lifecycle_admission=lifecycle_admission,
            ),
            permission_decision_reader=AppPermissionDecisionReader(
                app_home=app_home,
                plugin_source_roots=source_roots,
                runtime_loading_result=mounted_runtime,
                storage_provider=conversation_storage,
            ),
            permission_promptability_reader=AppPermissionPromptabilityReader(
                app_home=app_home,
                plugin_source_roots=source_roots,
                runtime_loading_result=mounted_runtime,
                storage_provider=conversation_storage,
            ),
            permission_recovery_command=AppPermissionRecoveryCommand(
                app_home=app_home,
                plugin_source_roots=source_roots,
                storage_provider=conversation_storage,
            ),
            permission_grant_audit_reader=AppPermissionGrantAuditReader(
                app_home=app_home, storage_provider=conversation_storage
            ),
            permission_grant_reader=AppPermissionGrantReader(
                app_home=app_home, storage_provider=conversation_storage
            ),
            plugin_contract_catalog_reader=AppPluginContractCatalogReader(
                plugin_source_roots=source_roots,
            ),
            plugin_lifecycle_command=AppPluginLifecycleCommand(
                storage_provider=conversation_storage,
                app_home=app_home,
                plugin_source_roots=source_roots,
                lifecycle_admission=lifecycle_admission,
                mounted_runtime=mounted_runtime,
                record_preparation=record_preparation,
            ),
            plugin_settings_service=AppPluginSettingsService(
                app_home=app_home,
                plugin_source_roots=source_roots,
                runtime_snapshot=mounted_runtime,
                storage_provider=conversation_storage,
            ),
            plugin_settings_schema_catalog_reader=AppPluginSettingsSchemaCatalogReader(
                plugin_source_roots=source_roots,
            ),
            plugin_list_reader=AppPluginListReader(
                storage_provider=conversation_storage,
                app_home=app_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
            ),
            plugin_preflight_reader=AppPluginPreflightReader(
                storage_provider=conversation_storage,
                app_home=app_home,
                plugin_source_roots=source_roots,
            ),
            plugin_registry_source_endpoint=AppPluginRegistrySourceEndpoint(
                app_home=app_home,
                recommendation=registry_recommendation,
                storage_provider=selected_storage.plugin_configuration_storage(),
                lifecycle_admission=lifecycle_admission,
            ),
            plugin_runtime_inspection_reader=AppPluginRuntimeInspectionReader(
                mounted_runtime=mounted_runtime,
            ),
            relation_registry_reader=AppRelationRegistryReader(
                app_home=app_home, storage_provider=conversation_storage
            ),
            runtime_job_reader=runtime_reader,
            runtime_move_reader=runtime_reader,
            runtime_run_reader=runtime_reader,
            secret_command=AppSecretCommand(
                profile_storage_context=profile_storage,
                storage_provider=conversation_storage,
                app_home=app_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                vault=secret_vault,
            ),
            sequential_agent_runs_http_endpoint=sequential_http_endpoint,
            setting_registry_reader=AppSettingRegistryReader(
                app_home=app_home, storage_provider=conversation_storage
            ),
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
        app.state.update_preparation = compose_server_update_preparation(
            http=app.state.http_update_admission,
            lifespan=lifespan_service,
            sessions=session_endpoints,
            agent_work_polling=agent_work_polling,
            agent_worker=agent_session_worker,
            channels=channel_host_supervisor,
            relevance=production_relevance,
            managed=managed_local,
            lifecycle=lifecycle_admission,
            memory=memory_wake_worker,
            computer=computer_execution_process_gates,
            generation_id=mounted_runtime.computer_resources.host_generation_id,
        )
        if record_preparation is not None:
            record_preparation.bind(app.state.update_preparation, selected_storage)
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
    storage_setup: bool = False,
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
            storage_setup=storage_setup,
        )
    if storage_setup:
        raise ValueError("Storage setup requires an explicit native Shell launch.")

    with personal_storage_runtime(app_home):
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
