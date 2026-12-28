"""Fresh HTTP owners on a byte-restored fixture; no production monkeypatches."""

import asyncio
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from time import monotonic, sleep
from types import SimpleNamespace
from unittest import TestCase

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_runs.composition import AppAgentRunCommand
from branespace.app.server.features.agents.agent_sessions import (
    AgentSessionWorker,
    AppAgentSessionEndpoint,
)
from branespace.app.server.features.agents.agent_sessions.function_tools import (
    AppFunctionToolWebEndpoint,
)
from branespace.app.server.features.agents.agent_sessions.routing import AppRoutingSessionEndpoint
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.app.services.agents.sessions.personal.storage import (
    personal_execution_storage_from_selection,
)
from branespace.app.services.computer_executions.custody.gates import ComputerExecutionProcessGates
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.kernel.domain.agents.sessions.session_turns import new_worker_generation_id
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.features.agents.agent_sessions.schemas import (
    AgentSessionTurnSubmissionResponse,
)
from tests.integration.agents.function_tool_preparation.submissions.test_web_controls import (
    _HttpControls,
)
from tests.integration.agents.function_tools.profiles.test_http_presets import AUTHORIZATION
from tests.support.http.agent_presets import services
from tests.support.http.fakes import FakeAuthorityVerifier


@contextmanager
def compose(work, metadata, *, mounted=None, catalog=None, queued=False):
    from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tools import (
        AppFunctionToolPresetEndpoint,
    )

    work = Path(work)
    home, roots = work / metadata["home"], (work / "plugins",)
    with ExitStack() as stack:
        if mounted is None:
            mounted = mount_plugin_runtime(
                home=home,
                source_roots=roots,
                loading_result=load_plugin_runtime_providers(home=home, plugin_source_roots=roots),
            )
            stack.callback(lambda: asyncio.run(mounted.stop()))
        runtime = mounted.loading_result
        provider = runtime._publication_metadata.storage_provider
        scope, origin = f"app_home:{home}", "http://127.0.0.1:18873"
        registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=mounted.computer_resources.host_generation_id,
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=scope,
        )
        stack.callback(registry.close)
        presenter = registry.redeem(
            bootstrap=WebShellPresenterBootstrap(registry.handoff_code),
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=scope,
            host_generation_id=mounted.computer_resources.host_generation_id,
        )
        surface = dict(
            authority_scope=scope,
            shell_origin=origin,
            presenter_session_id=presenter.presenter_session_id,
        )
        profiles = AppFunctionToolPresetEndpoint(
            storage_provider=provider,
            app_home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted,
            presenter_registry=registry,
            shell_origin=origin,
        )
        stack.callback(profiles.close)
        if catalog is None:
            # Match server composition: preparation, refresh and execution use
            # the same mounted catalog owner and its ephemeral observations.
            catalog = profiles.remote_tools.catalog
            from .fixture import fixture_vault

            catalog._vault = fixture_vault(work)
        service = AgentSessionService(
            app_home=home,
            plugin_source_roots=roots,
            storage_provider=provider,
            execution_storage=(
                personal_execution_storage_from_selection(runtime._owned_storage)
                if queued
                else None
            ),
        )
        stack.callback(service.close)
        command = AppAgentRunCommand(
            app_home=home,
            plugin_source_roots=roots,
            runtime_loading_result=runtime,
            storage_provider=provider,
        )
        worker = AgentSessionWorker(
            service=service,
            command=command,
            authority_scope=scope,
            generation_id=new_worker_generation_id(),
        )
        sessions = AppAgentSessionEndpoint(service=service, worker=worker)
        gates = ComputerExecutionProcessGates()
        stack.callback(gates.finish_shutdown, timeout_seconds=2)
        stack.callback(gates.begin_shutdown)
        tools = AppFunctionToolWebEndpoint(
            storage_provider=provider,
            app_home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted,
            remote_catalog=catalog,
            presenter_registry=registry,
            shell_origin=origin,
            computer_process_gates=gates,
        )
        stack.callback(tools.close)
        routing = AppRoutingSessionEndpoint(
            app_home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted,
            session_endpoint=sessions,
            function_tool_endpoint=tools,
            remote_catalog=catalog,
            execution=service._execution,
        )
        stack.callback(routing.close)
        lifecycle = None
        if queued:
            from .queued import QueuedWorkers

            lifecycle = QueuedWorkers(
                provider=provider,
                home=home,
                sessions=sessions,
                tools=tools,
                routing=routing,
                worker=worker,
            )
        routes = replace(
            services(profiles, verifier=FakeAuthorityVerifier(authority_scope=scope)),
            remote_tool_endpoint=profiles.remote_tools,
            function_tool_web_endpoint=tools,
            agent_session_endpoint=sessions,
            routing_submission_endpoint=routing,
            pending_input_endpoint=None if lifecycle is None else lifecycle.pending,
            lifespan_startup_service=lifecycle,
        )
        client = TestClient(create_asgi_app(services=routes))
        if queued:
            stack.enter_context(client)
        else:
            stack.callback(client.close)
        controls = _HttpControls(TestCase(), client)
        yield SimpleNamespace(
            home=home,
            provider=provider,
            mounted=mounted,
            catalog=catalog,
            registry=registry,
            session=presenter,
            surface=surface,
            service=service,
            worker=worker,
            tools=tools,
            routing=routing,
            client=client,
            controls=controls,
            lifecycle=lifecycle,
        )


def execute(fixture, metadata, *, scenario, timer=None, prompt_ordinal=0, approval_delay=0):
    """Submit actual ASGI commands; wait on owners and long-poll existing controls."""
    from tools.development.prompt_visit_rehearsal import approve_tool

    session_id = metadata["conversation_id"]
    path = f"/api/v1/agent-sessions/{session_id}"
    headers = dict(
        AUTHORIZATION,
        Origin=fixture.surface["shell_origin"],
        **{
            "Branespace-Presenter-Session-Id": fixture.surface["presenter_session_id"],
            "Idempotency-Key": f"measured-fixed-prompt-{prompt_ordinal}",
        },
    )
    from .preparation import prepare_send

    if timer is not None:
        timer.mark("send_preparation_started")
    prepare_send(fixture, metadata, scenario=scenario, headers=headers)
    if timer is not None:
        timer.mark("send_preparation_completed")
        timer.mark("request_received")
    if fixture.lifecycle is not None:
        from .queued import submit

        turn_id = submit(fixture, metadata, scenario=scenario, headers=headers)
    elif scenario.startswith("routed_"):
        route = metadata["scenarios"][scenario]
        response = fixture.client.post(
            path + "/routing-turns",
            headers=headers,
            json=dict(
                router_profile_id=route["profile_id"],
                expected_revision=route["revision"],
                goal=[{"type": "text", "text": "Reply READY."}],
                computer_allowance=1,
                delegation_lifetime_seconds=600,
            ),
        )
        _require_response(response, 202)
        with fixture.routing._lock:
            owners = tuple(fixture.routing._owners.values())
        for _, thread, _ in owners:
            thread.join(90)
            if thread.is_alive():
                raise RuntimeError("Synthetic routing owner did not settle.")
        response = fixture.client.get(path + "/routing-turns/submission", headers=headers)
        _require_response(response, 200)
        body = response.json()
        if body["state"] != "submitted":
            raise RuntimeError("Synthetic routing did not submit: " + str(body))
        submitted = AgentSessionTurnSubmissionResponse.model_validate(body["submission"])
    elif scenario == "fixed_basic":
        response = fixture.client.post(
            path + "/turns",
            headers={
                key: value
                for key, value in headers.items()
                if key != "Branespace-Presenter-Session-Id"
            },
            json=dict(
                preset_id=metadata["preset_id"],
                preset_revision=metadata["preset_revision"],
                goal=[{"type": "text", "text": "Reply READY."}],
            ),
        )
        _require_response(response, 202)
        submitted = AgentSessionTurnSubmissionResponse.model_validate(response.json())
    elif scenario == "fixed_tools":
        submitted = fixture.controls.submit(
            **fixture.surface,
            session_id=session_id,
            preset_id=metadata["scenarios"]["tool_preset_id"],
            expected_revision=metadata["scenarios"]["tool_revision"],
            text_blocks=("Reply READY.",),
            computer_allowance=1,
            delegation_lifetime_seconds=600,
            idempotency_key=f"measured-fixed-prompt-{prompt_ordinal}",
        )
    else:
        raise ValueError("Unknown hosted fixture scenario.")
    if fixture.lifecycle is None:
        turn_id = submitted.turn.turn_id
    if scenario in ("fixed_basic", "routed_plain"):

        async def run_basic():
            claimed = await asyncio.to_thread(
                fixture.service.claim_next_turn, generation_id=fixture.worker._generation_id
            )
            if claimed is None or claimed.turn_id != turn_id:
                raise RuntimeError("Routing did not offer its sole Basic turn.")
            await fixture.worker._execute_claim(claimed)

        if fixture.lifecycle is None:
            asyncio.run(run_basic())
        else:
            deadline = monotonic() + 90
            while fixture.service.get_turn(session_id=session_id, turn_id=turn_id).state in {
                "queued",
                "running",
                "waiting",
            }:
                if monotonic() >= deadline:
                    raise RuntimeError("Synthetic queued Basic turn did not settle.")
                sleep(0.5)
    else:
        current, approved = None, False
        for _ in range(30):
            current = fixture.controls.initial(
                **fixture.surface,
                session_id=session_id,
                turn_id=turn_id,
                after_revision=0 if current is None else current["revision"],
                wait_ms=30_000,
            )
            if current["state"] not in ("preparing", "running"):
                break
            if scenario == "routed_mcp" and current.get("tool_presenter_ready") and not approved:

                def before_decision():
                    if approval_delay:
                        requested = (
                            None if timer is None else timer._marks.get("approval_requested")
                        )
                        delay = (
                            approval_delay
                            if requested is None
                            else (approval_delay - (timer._clock() - requested) / 1e9)
                        )
                        if delay > 0:
                            sleep(delay)
                    if timer is not None:
                        timer.mark("approval_submitted")

                approved = approve_tool(
                    SimpleNamespace(
                        endpoint=fixture.controls,
                        surface=fixture.surface,
                        f=SimpleNamespace(session=fixture.session),
                    ),
                    current,
                    before_decision=before_decision,
                )
        if current["state"] != "finished" or scenario == "routed_mcp" and not approved:
            raise RuntimeError("Synthetic tool turn did not settle: " + str(current))
    turn = fixture.service.get_turn(session_id=session_id, turn_id=turn_id)
    if turn.state != "completed":
        raise RuntimeError("Synthetic hosted turn failed: " + str(turn.reason_code))
    if timer is not None:
        timer.mark("final_answer")
    return turn


def _require_response(response, status):
    if response.status_code != status:
        raise RuntimeError(f"Synthetic HTTP status {response.status_code}: {response.text}")
