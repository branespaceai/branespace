from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from branespace import __version__
from branespace.surfaces.http.application.runtime_reconciliation import (
    RuntimeRolloverAfterResponseMiddleware,
)
from branespace.surfaces.http.application.services import (
    HttpServices,
    LifespanStartupService,
)
from branespace.surfaces.http.application.shutdown_diagnostics import (
    HttpShutdownDiagnosticsMiddleware,
)
from branespace.surfaces.http.application.update_admission import (
    HttpUpdateAdmission,
    bind_http_update_admission,
)
from branespace.surfaces.http.features.agents.agent_debugger.routes import (
    router as agent_debugger_router,
)
from branespace.surfaces.http.features.agents.agent_run_composition_presets.routes import (
    router as agent_run_composition_presets_router,
)
from branespace.surfaces.http.features.agents.agent_runs.function_tools.routes import (
    router as function_tool_inspection_router,
)
from branespace.surfaces.http.features.agents.agent_runs.model_profiles.memory_aware_routes import (
    router as memory_aware_agent_runs_router,
)
from branespace.surfaces.http.features.agents.agent_runs.model_profiles.model_only_routes import (
    router as agent_runs_router,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.routes import (
    router as sequential_agent_runs_router,
)
from branespace.surfaces.http.features.agents.agent_sessions.construction_routes import (
    router as conversation_construction_router,
)
from branespace.surfaces.http.features.agents.agent_sessions.function_tool_routes import (
    router as function_tool_web_router,
)
from branespace.surfaces.http.features.agents.agent_sessions.input_routes import (
    router as pending_inputs_router,
)
from branespace.surfaces.http.features.agents.agent_sessions.routes import (
    router as agent_sessions_router,
)
from branespace.surfaces.http.features.agents.agent_sessions.routing_routes import (
    router as routing_submission_router,
)
from branespace.surfaces.http.features.agents.response_construction_selection.routes import (
    router as response_construction_selection_router,
)
from branespace.surfaces.http.features.agents.routing_profiles.routes import (
    router as routing_profiles_router,
)
from branespace.surfaces.http.features.agents.scheduling.routes import router as scheduler_router
from branespace.surfaces.http.features.agents.sequential_presets.function_tool_grant_routes import (
    router as function_tool_grants_router,
)
from branespace.surfaces.http.features.agents.sequential_presets.function_tool_routes import (
    router as function_tool_presets_router,
)
from branespace.surfaces.http.features.agents.sequential_presets.routes import (
    router as sequential_agent_run_composition_presets_router,
)
from branespace.surfaces.http.features.artifacts.routes import (
    router as artifact_imports_router,
)
from branespace.surfaces.http.features.computer_executions.routes import (
    router as computer_executions_router,
)
from branespace.surfaces.http.features.extensions.domain_record_authorities.routes import (
    domain_record_authority_router,
)
from branespace.surfaces.http.features.extensions.domain_records.routes import (
    router as domain_records_router,
)
from branespace.surfaces.http.features.extensions.plugin_management.routes import (
    activated_plugin_contracts_router,
    plugin_contracts_router,
    plugin_settings_router,
    plugin_settings_schemas_router,
    plugins_router,
)
from branespace.surfaces.http.features.extensions.plugin_management.skills_routes import (
    skills_router,
)
from branespace.surfaces.http.features.extensions.plugin_registry_sources.routes import (
    router as plugin_registry_sources_router,
)
from branespace.surfaces.http.features.extensions.plugin_runtime.routes import (
    plugin_runtime_router,
)
from branespace.surfaces.http.features.extensions.plugin_views.routes import (
    router as plugin_views_router,
)
from branespace.surfaces.http.features.extensions.update_setup.routes import (
    router as update_setup_router,
)
from branespace.surfaces.http.features.feedback.routes import router as feedback_router
from branespace.surfaces.http.features.governance.agent_run_policy.routes import (
    router as agent_run_policy_router,
)
from branespace.surfaces.http.features.governance.capabilities.routes import (
    capabilities_router,
    capability_invocation_local_http_preflights_router,
    capability_invocation_preflights_router,
    capability_invocation_traces_router,
    capability_invocations_router,
)
from branespace.surfaces.http.features.governance.channel_setup.routes import (
    router as channel_setup_router,
)
from branespace.surfaces.http.features.governance.computer_delegation_policy.routes import (
    router as computer_delegation_policy_router,
)
from branespace.surfaces.http.features.governance.connections.oauth_routes import (
    router as oauth_router,
)
from branespace.surfaces.http.features.governance.connections.remote_tool_routes import (
    router as remote_tools_router,
)
from branespace.surfaces.http.features.governance.connections.routes import (
    router as connections_router,
)
from branespace.surfaces.http.features.governance.local_access.browser_binding_routes import (
    BrowserBindingHttpError,
    browser_binding_http_error_response,
)
from branespace.surfaces.http.features.governance.local_access.browser_binding_routes import (
    router as browser_binding_router,
)
from branespace.surfaces.http.features.governance.local_access.identity_routes import (
    router as local_identity_router,
)
from branespace.surfaces.http.features.governance.local_access.presenter_routes import (
    router as web_shell_presenter_router,
)
from branespace.surfaces.http.features.governance.local_access.restart_routes import (
    router as runtime_restart_router,
)
from branespace.surfaces.http.features.governance.local_access.routes import (
    router as shell_authority_handoff_router,
)
from branespace.surfaces.http.features.governance.managed_contexts.routes import (
    router as managed_context_router,
)
from branespace.surfaces.http.features.governance.managed_conversations.artifact_routes import (
    router as managed_artifact_router,
)
from branespace.surfaces.http.features.governance.managed_conversations.routes import (
    router as managed_conversation_router,
)
from branespace.surfaces.http.features.governance.managed_queue.routes import (
    router as managed_queue_router,
)
from branespace.surfaces.http.features.governance.permissions.routes import (
    router as permissions_router,
)
from branespace.surfaces.http.features.governance.secrets.routes import router as secrets_router
from branespace.surfaces.http.features.memory.manager_routes import (
    router as memory_manager_router,
)
from branespace.surfaces.http.features.memory.routes import (
    router as memory_revectorizations_router,
)
from branespace.surfaces.http.features.model_embedding_target_presets.routes import (
    router as model_embedding_target_presets_router,
)
from branespace.surfaces.http.features.models.account_catalog_routes import (
    router as model_provider_account_catalog_router,
)
from branespace.surfaces.http.features.models.routes import (
    router as model_provider_options_router,
)
from branespace.surfaces.http.features.models.usage_routes import router as model_token_usage_router
from branespace.surfaces.http.features.notifications.routes import router as notifications_router
from branespace.surfaces.http.features.onboarding.routes import router as onboarding_router
from branespace.surfaces.http.features.operational.routes import router as operational_router
from branespace.surfaces.http.features.relevance.relevance_federation.routes import (
    router as relevance_federations_router,
)
from branespace.surfaces.http.features.relevance.spatial_semantic_neighborhoods.routes import (
    router as spatial_semantic_neighborhoods_router,
)
from branespace.surfaces.http.features.relevance.spatial_semantic_record_neighborhoods.routes import (
    router as spatial_semantic_record_neighborhoods_router,
)
from branespace.surfaces.http.features.substrate_inspection.routes import (
    branes_router,
    core_storage_router,
    events_router,
    objects_router,
    relations_router,
    runtime_router,
    settings_router,
    status_router,
)


def create_asgi_app(*, services: HttpServices) -> FastAPI:
    lifespan_startup_service = services.lifespan_startup_service
    update_admission = HttpUpdateAdmission()
    app = FastAPI(
        title="branespace local node",
        version=__version__,
        lifespan=lambda _app: branespace_lifespan(
            lifespan_startup_service, update_admission=update_admission
        ),
    )
    app.add_exception_handler(
        BrowserBindingHttpError,
        browser_binding_http_error_response,
    )

    @app.middleware("http")
    async def add_sensitive_surface_no_store_header(
        request: Request,
        call_next,
    ) -> Response:
        requires_no_store = _requires_no_store(request.url.path)
        try:
            response = await call_next(request)
        except asyncio.CancelledError:
            task = asyncio.current_task()
            # An abandoned read is transport cancellation, not an unavailable
            # projection. Mutations keep their conservative acknowledgement
            # handling because the underlying effect may already have occurred.
            if not requires_no_store or (
                request.method in {"GET", "HEAD"} and task is not None and task.cancelling()
            ):
                raise
            return JSONResponse(
                status_code=503,
                content={
                    "detail": _sensitive_surface_unavailable_detail(
                        request.url.path,
                        policy_mutation_dispatched=getattr(
                            request.state, "capability_policy_mutation_dispatched", False
                        ),
                    )
                },
                headers={"Cache-Control": "no-store"},
            )
        except Exception:
            if not requires_no_store:
                raise
            return JSONResponse(
                status_code=503,
                content={
                    "detail": _sensitive_surface_unavailable_detail(
                        request.url.path,
                        policy_mutation_dispatched=getattr(
                            request.state, "capability_policy_mutation_dispatched", False
                        ),
                    )
                },
                headers={"Cache-Control": "no-store"},
            )
        if requires_no_store:
            response.headers["Cache-Control"] = "no-store"
        return response

    app.state.services = services
    app.include_router(activated_plugin_contracts_router)
    app.include_router(agent_run_composition_presets_router)
    app.include_router(agent_runs_router)
    app.include_router(agent_sessions_router)
    app.include_router(pending_inputs_router)
    app.include_router(scheduler_router)
    app.include_router(agent_debugger_router)
    app.include_router(conversation_construction_router)
    app.include_router(function_tool_inspection_router)
    app.include_router(agent_run_policy_router)
    app.include_router(computer_delegation_policy_router)
    app.include_router(channel_setup_router)
    app.include_router(response_construction_selection_router)
    app.include_router(function_tool_web_router)
    app.include_router(routing_submission_router)
    app.include_router(routing_profiles_router)
    app.include_router(update_setup_router)
    app.include_router(artifact_imports_router)
    app.include_router(branes_router)
    app.include_router(core_storage_router)
    app.include_router(browser_binding_router)
    app.include_router(capabilities_router)
    app.include_router(capability_invocations_router)
    app.include_router(capability_invocation_local_http_preflights_router)
    app.include_router(capability_invocation_preflights_router)
    app.include_router(capability_invocation_traces_router)
    app.include_router(secrets_router)
    app.include_router(sequential_agent_run_composition_presets_router)
    app.include_router(function_tool_presets_router)
    app.include_router(function_tool_grants_router)
    app.include_router(connections_router)
    app.include_router(remote_tools_router)
    app.include_router(oauth_router)
    app.include_router(computer_executions_router)
    app.include_router(domain_record_authority_router)
    app.include_router(domain_records_router)
    app.include_router(events_router)
    app.include_router(memory_aware_agent_runs_router)
    # Keep the static sequential routes ahead of the future profile-aware
    # ``/agent-runs/{job_id}`` inspection route.
    app.include_router(sequential_agent_runs_router)
    app.include_router(memory_manager_router)
    app.include_router(memory_revectorizations_router)
    app.include_router(model_embedding_target_presets_router)
    app.include_router(model_provider_options_router)
    app.include_router(model_token_usage_router)
    app.include_router(model_provider_account_catalog_router)
    app.include_router(objects_router)
    app.include_router(onboarding_router)
    app.include_router(operational_router)
    app.include_router(notifications_router)
    app.include_router(permissions_router)
    app.include_router(plugin_contracts_router)
    app.include_router(plugin_settings_router)
    app.include_router(plugin_settings_schemas_router)
    app.include_router(plugins_router)
    app.include_router(skills_router)
    app.include_router(feedback_router)
    app.include_router(plugin_registry_sources_router)
    app.include_router(plugin_runtime_router)
    app.include_router(plugin_views_router)
    app.include_router(relevance_federations_router)
    app.include_router(relations_router)
    app.include_router(runtime_router)
    app.include_router(settings_router)
    app.include_router(shell_authority_handoff_router)
    app.include_router(runtime_restart_router)
    app.include_router(local_identity_router)
    app.include_router(managed_context_router)
    app.include_router(managed_conversation_router)
    app.include_router(managed_artifact_router)
    app.include_router(managed_queue_router)
    app.include_router(spatial_semantic_neighborhoods_router)
    app.include_router(spatial_semantic_record_neighborhoods_router)
    app.include_router(status_router)
    app.include_router(web_shell_presenter_router)
    # This pure-ASGI finalizer must remain outside the decorator-backed
    # BaseHTTPMiddleware above so rollover begins only after outer response
    # handling returns or fails, including response-construction/send failure.
    app.add_middleware(
        RuntimeRolloverAfterResponseMiddleware,
        requester=services.request_runtime_rollover,
        preparation_requester=services.request_record_preparation,
        restart_requester=(
            services.runtime_restart_command.request_after_response
            if services.runtime_restart_command is not None
            else None
        ),
    )
    # Retain the finalizer with its admitted request after caller cancellation.
    bind_http_update_admission(app, update_admission)
    # Diagnostics observe caller cancellation without owning effects or cleanup.
    app.add_middleware(
        HttpShutdownDiagnosticsMiddleware,
        request_drain_signal=services.request_drain_signal,
    )
    return app


def _requires_no_store(path: str) -> bool:
    protected_paths = (
        "/api/v1/agent-runs",
        "/api/v1/agent-sessions",
        "/api/v1/agent-run-composition-presets",
        "/api/v1/agent-run-sequential-composition-presets",
        "/api/v1/agent-run-sequential-function-tool-composition-presets",
        "/api/v1/agent-run-policy",
        "/api/v1/computer-delegation-policy",
        "/api/v1/channels/setup",
        "/api/v1/response-construction-selection",
        "/api/v1/agent-run-sequential-function-tool-options",
        "/api/v1/artifact-imports",
        "/api/v1/computer-execution-challenges",
        "/api/v1/computer-executions",
        "/api/v1/computer-resources",
        "/api/v1/connections",
        "/api/v1/connection-defaults",
        "/api/v1/domain-records",
        "/api/v1/domain-record-authorities",
        "/api/v1/domain-record-types",
        "/api/v1/model-provider-options",
        "/api/v1/model-token-usage",
        "/api/v1/model-embedding-target-presets",
        "/api/v1/memory/items",
        "/api/v1/onboarding",
        "/api/v1/operational-status",
        "/api/v1/operational-failures",
        "/api/v1/notifications",
        "/api/v1/background-work",
        "/api/v1/plugin-registries",
        "/api/v1/plugin-settings",
        "/api/v1/plugins",
        "/api/v1/plugin-view-assets",
        "/api/v1/plugin-view-types",
        "/api/v1/relevance-federations",
        "/api/v1/secrets",
        "/api/v1/shell/presenter-sessions",
        "/api/v1/shell/session-reattachments",
        "/api/v1/spatial-semantic-neighborhoods",
        "/api/v2/shell/browser-bindings",
    )
    return any(path == prefix or path.startswith(f"{prefix}/") for prefix in protected_paths)


def _sensitive_surface_unavailable_detail(
    path: str, *, policy_mutation_dispatched: bool = False
) -> str:
    if path == "/api/v1/channels/setup" or path.startswith("/api/v1/channels/setup/"):
        return "Channel setup is unavailable. Inspect before trying an action again."
    if policy_mutation_dispatched:
        policy_paths = {
            "/api/v1/agent-run-policy": "agent_run_policy_outcome_unknown",
            "/api/v1/computer-delegation-policy": "computer_delegation_policy_outcome_unknown",
        }
        if path in policy_paths:
            return policy_paths[path]
    if path == "/api/v1/agent-run-policy":
        return "agent_run_policy_unavailable"
    if path == "/api/v1/computer-delegation-policy":
        return "computer_delegation_policy_unavailable"
    if path == "/api/v1/response-construction-selection":
        return "response_construction_selection_unavailable"
    if path == "/api/v1/model-token-usage" or path.startswith("/api/v1/model-token-usage/"):
        return "Token usage is unavailable."
    if path == "/api/v1/operational-status" or path.startswith("/api/v1/operational-failures/"):
        return "Operational status is unavailable; inspect before another recovery request."
    if path in {"/api/v1/notifications", "/api/v1/background-work"} or path.startswith(
        "/api/v1/notifications/"
    ):
        return "Notification Center is unavailable."
    if any(
        path == prefix or path.startswith(f"{prefix}/")
        for prefix in (
            "/api/v1/agent-run-sequential-function-tool-composition-presets",
            "/api/v1/agent-run-sequential-function-tool-options",
        )
    ):
        return "Function tool profile endpoint is unavailable."
    if path == "/api/v1/agent-runs/sequential" or path.startswith("/api/v1/agent-runs/sequential/"):
        return "Sequential agent Run endpoint is unavailable."
    if path == "/api/v1/agent-sessions" or path.startswith("/api/v1/agent-sessions/"):
        return "Durable Agentic session endpoint is unavailable."
    if path == "/api/v1/agent-run-composition-presets" or path.startswith(
        "/api/v1/agent-run-composition-presets/"
    ):
        return "Agent Run composition preset endpoint is unavailable."
    if path == "/api/v1/agent-run-sequential-composition-presets" or path.startswith(
        "/api/v1/agent-run-sequential-composition-presets/"
    ):
        return "Sequential Agent Run composition preset endpoint is unavailable."
    if path == "/api/v1/artifact-imports":
        return "Artifact import endpoint is unavailable."
    if any(
        path == prefix or path.startswith(f"{prefix}/")
        for prefix in (
            "/api/v1/computer-execution-challenges",
            "/api/v1/computer-executions",
            "/api/v1/computer-resources",
        )
    ):
        return "Computer execution endpoint is unavailable."
    if path == "/api/v1/agent-runs/memory-aware" or path.startswith(
        "/api/v1/agent-runs/memory-aware/"
    ):
        return "Memory-aware agent run endpoint is unavailable."
    if path == "/api/v1/domain-record-types" or path.startswith("/api/v1/domain-records/"):
        return "Domain-record endpoint is unavailable."
    if path == "/api/v1/domain-record-authorities" or path.startswith(
        "/api/v1/domain-record-authorities/"
    ):
        return "Domain-record authority endpoint is unavailable."
    if path == "/api/v1/agent-runs" or path.startswith("/api/v1/agent-runs/"):
        return "Agent run endpoint is unavailable."
    if path == "/api/v1/shell/presenter-sessions":
        return "Web Shell presenter bootstrap is unavailable."
    if path == "/api/v1/shell/session-reattachments" or path.startswith(
        "/api/v1/shell/session-reattachments/"
    ):
        return "Shell reattachment is unavailable."
    if path == "/api/v1/spatial-semantic-neighborhoods" or path.startswith(
        "/api/v1/spatial-semantic-neighborhoods/"
    ):
        return "Spatial semantic-neighborhood endpoint is unavailable."
    if path == "/api/v1/onboarding":
        return "Onboarding status is unavailable."
    if path == "/api/v1/memory/items" or path.startswith("/api/v1/memory/items/"):
        return "Memory manager is unavailable."
    if path == "/api/v1/model-embedding-target-presets" or path.startswith(
        "/api/v1/model-embedding-target-presets/"
    ):
        return "Model embedding target preset endpoint is unavailable."
    if path == "/api/v1/connections" or path.startswith("/api/v1/connections/"):
        return "Connection endpoint is unavailable."
    if path == "/api/v1/connection-defaults" or path.startswith("/api/v1/connection-defaults/"):
        return "Connection default endpoint is unavailable."
    if path == "/api/v1/secrets" or path.startswith("/api/v1/secrets/"):
        return "Secret endpoint is unavailable."
    if path == "/api/v1/plugin-settings" or path.startswith("/api/v1/plugin-settings/"):
        return "Plugin settings endpoint is unavailable."
    if path == "/api/v1/plugin-registries" or path.startswith("/api/v1/plugin-registries/"):
        return "Plugin registry source endpoint is unavailable."
    if path == "/api/v1/plugins/runtime" or path.startswith("/api/v1/plugins/runtime/"):
        return "Plugin runtime inspection endpoint is unavailable."
    if path == "/api/v1/plugin-view-types" or path.startswith("/api/v1/plugin-view-assets/"):
        return "Plugin view endpoint is unavailable."
    if path == "/api/v1/relevance-federations/authorizations" or path.startswith(
        "/api/v1/relevance-federations/authorizations/"
    ):
        return "Relevance authorization service is unavailable."
    if path == "/api/v1/relevance-federations" or path.startswith("/api/v1/relevance-federations/"):
        return "Relevance-federation query service is unavailable."
    if path == "/api/v1/plugins" or path.startswith("/api/v1/plugins/"):
        return "Plugin management endpoint is unavailable."
    return "Model provider options endpoint is unavailable."


@asynccontextmanager
async def branespace_lifespan(
    lifespan_startup_service: LifespanStartupService | None,
    *,
    update_admission: HttpUpdateAdmission | None = None,
) -> AsyncIterator[None]:
    try:
        if lifespan_startup_service is not None:
            await lifespan_startup_service.start()
        yield
    finally:
        if update_admission is not None:
            update_admission.close()
        if lifespan_startup_service is not None:
            await lifespan_startup_service.stop()
