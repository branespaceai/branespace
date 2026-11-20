"""Compose conversation admission, routing, queued inputs and scheduled inputs."""

from branespace.app.services.agents import sessions as agent_sessions

from ..routing_profiles import AppRoutingProfilesEndpoint
from ..scheduling.endpoint import AppSchedulerEndpoint
from .composition import AppAgentSessionEndpoint
from .pending_inputs import AppPendingInputEndpoint
from .polling import AgentWorkPolling
from .routing import AppRoutingSessionEndpoint
from .worker import AgentSessionWorker


def compose_session_endpoints(
    *,
    app_home,
    source_roots,
    storage_provider,
    mounted_runtime,
    database_is_current,
    service,
    command,
    sequential_runner,
    agent_run_endpoints,
    activity_hub,
    authority_scope,
    lifecycle_admission,
    presenter_registry,
    shell_origin,
    relevance_maintenance=None,
):
    function_tool_endpoint = agent_run_endpoints["function_tool_web_endpoint"]
    remote_tools = agent_run_endpoints["remote_tool_endpoint"]
    polling = AgentWorkPolling(service._execution.provider) if database_is_current else None
    if polling is not None and relevance_maintenance is not None:
        relevance_maintenance.worker.bind_work_observations(polling.subscribe_relevance)
    worker = (
        AgentSessionWorker(
            service=service,
            command=command,
            sequential_runner=sequential_runner,
            authority_scope=authority_scope,
            generation_id=mounted_runtime.computer_resources.host_generation_id,
            activity_hub=activity_hub,
            work_poll=polling.subscribe("queued"),
        )
        if database_is_current
        else None
    )
    runtime = mounted_runtime.loading_result
    publication = None if runtime is None else runtime._publication_metadata
    session = AppAgentSessionEndpoint(
        service=service,
        worker=worker,
        sequential_control=sequential_runner,
        function_tool_control=function_tool_endpoint,
        activity_hub=activity_hub,
        provider_failure_code_reader=agent_sessions.AgentSessionProviderFailureCodeReader(
            storage_provider=storage_provider,
            expected_history=None if publication is None else publication.history,
        ),
        lifecycle_admission=lifecycle_admission,
    )
    profiles = AppRoutingProfilesEndpoint(
        home=app_home,
        plugin_source_roots=source_roots,
        mounted_runtime=mounted_runtime,
        presenter_registry=presenter_registry,
        shell_origin=shell_origin,
        storage_provider=storage_provider,
    )
    routing = (
        AppRoutingSessionEndpoint(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            session_endpoint=session,
            function_tool_endpoint=function_tool_endpoint,
            remote_catalog=None if remote_tools is None else remote_tools.catalog,
            execution=service._execution,
            lifecycle_admission=lifecycle_admission,
        )
        if database_is_current
        else None
    )

    pending_inputs = (
        AppPendingInputEndpoint(
            home=app_home,
            session=session,
            function_tools=function_tool_endpoint,
            routing=routing,
            execution=service._execution,
            work_poll=polling.subscribe("pending"),
        )
        if database_is_current
        else None
    )

    if pending_inputs is not None:
        service.terminal_turn_listener = pending_inputs.offer_terminal_turn
    if worker is not None:
        worker.pending_input_owner = pending_inputs

    scheduler = (
        AppSchedulerEndpoint(
            home=app_home,
            roots=source_roots,
            mounted=mounted_runtime,
            sessions=session,
            tools=function_tool_endpoint,
            routing=routing,
            work_poll=polling.subscribe(),
        )
        if database_is_current and shell_origin is not None
        else None
    )

    def close():
        if polling is not None:
            polling.stop()
        if pending_inputs is not None:
            pending_inputs.close()
        if routing is not None:
            routing.close()
        profiles.close()

    return (
        worker,
        polling,
        {
            "agent_session_endpoint": session,
            "pending_input_endpoint": pending_inputs,
            "routing_profiles_endpoint": profiles,
            "routing_submission_endpoint": routing,
            "scheduler_endpoint": scheduler,
        },
        close,
    )
