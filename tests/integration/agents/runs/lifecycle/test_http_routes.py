from __future__ import annotations

import asyncio
import tempfile
import threading
import unittest
from contextlib import closing, suppress
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from branespace.app.server.features.agents.agent_runs.composition import AppAgentRunCommand
from branespace.app.services.extensions.management.lifecycle.admission import (
    PluginLifecycleAdmission,
    PluginLifecycleAgentActivity,
)
from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.extensions.runtime.store import read_jobs
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
)
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.agent_runs.model_profiles.contracts import (
    AgentRunCommandProjection,
)
from tests.support.http.fakes import StaticStatusService
from tests.support.http.local_server import create_server_app_with_local_secret
from tests.support.plugins.lifecycle import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    MODEL_ID,
    MODEL_PLUGIN_ID,
    MODEL_PROVIDER_ID,
    grant_model_authority,
    initialized_home,
    install_enable_activate_plugin,
    write_agent_plugin,
    write_fixture_plugins,
)

PATH = "/api/v1/agent-runs"
MODEL_AUTHORITY_PATH = "/api/v1/agent-runs/model-authority"
AUTHORIZATION = {"Authorization": "Bearer local-secret"}
IDEMPOTENCY = {"Idempotency-Key": "agent-http-request-1"}
PRIVATE_GOAL = "PRIVATE_HTTP_ROUTE_AGENT_GOAL"
PRIVATE_EXTRA = "PRIVATE_CALLER_SPOOF_VALUE"
PRIVATE_OUTPUT = "leaf model output"


class HttpAgentRunTests(unittest.TestCase):
    def test_server_command_forwards_its_sealed_startup_runtime_generation(self) -> None:
        runtime_generation = PluginRuntimeLoadingResult.empty()
        command = AppAgentRunCommand(
            storage_provider=object(),
            app_home=Path("/tmp/agent-run-home"),
            plugin_source_roots=(Path("/tmp/plugins"),),
            runtime_loading_result=runtime_generation,
        )
        projection = object()

        with (
            patch(
                "branespace.app.server.features.agents.agent_runs.composition.invoke_agent_run_from_local_http",
                return_value=object(),
            ) as invoke,
            patch(
                "branespace.app.server.features.agents.agent_runs.composition.agent_run_command_projection_from_result",
                return_value=projection,
            ),
        ):
            result = command.invoke(
                authority_scope="local",
                idempotency_key="request-1",
                agent_provider_id=AGENT_PROVIDER_ID,
                model_provider_id=MODEL_PROVIDER_ID,
                model_id=MODEL_ID,
                request_payload={"schema_version": 1, "goal": [{"type": "text", "text": "x"}]},
            )

        self.assertIs(result, projection)
        self.assertIs(invoke.call_args.kwargs["runtime_loading_result"], runtime_generation)

    def test_authority_is_required_before_body_parsing_or_home_work(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            app = create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(KernelStatus(checks=())),
                    local_http_command_authority_verifier=_AllowingVerifier(),
                    agent_run_command=AppAgentRunCommand(
                        app_home=app_home,
                        plugin_source_roots=(),
                        runtime_loading_result=PluginRuntimeLoadingResult.empty(),
                        storage_provider=object(),
                    ),
                )
            )

            response = TestClient(app).post(PATH, content="not-json")

            self.assertEqual(response.status_code, 401)
            self.assertFalse(app_home.exists())
            self.assertNotIn("not-json", response.text)

    def test_update_pause_rejects_before_any_command_reservation_or_provider_work(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "plugins"
            write_fixture_plugins(source, behavior="success")
            home = initialized_home(root)
            activate_direct_plugins(home, source)
            grant_model_authority(home, source)
            client = TestClient(
                create_server_app_with_local_secret(app_home=home, plugin_source_roots=(source,))
            )
            gate = client.app.state.services.agent_run_command._lifecycle_admission
            hold = gate.try_pause_for_update()
            self.assertIsNotNone(hold)
            before = command_idempotency_count(home)
            rejected = client.post(
                PATH, headers={**AUTHORIZATION, **IDEMPOTENCY}, json=request_body(goal=PRIVATE_GOAL)
            )
            self.assertEqual(rejected.status_code, 503)
            self.assertEqual(
                rejected.json()["detail"],
                "Branespace is preparing an update. This run was not started.",
            )
            self.assertEqual(rejected.headers["cache-control"], "no-store")
            self.assertNotIn(PRIVATE_GOAL, rejected.text)
            self.assertEqual(command_idempotency_count(home), before)
            gate.resume_after_update(hold)
            accepted = client.post(
                PATH, headers={**AUTHORIZATION, **IDEMPOTENCY}, json=request_body(goal=PRIVATE_GOAL)
            )
            self.assertEqual(accepted.status_code, 200)
            self.assertEqual(command_idempotency_count(home), before + 1)

    def test_typed_request_completes_once_and_duplicate_omits_transient_response(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_direct_plugins(app_home, source_root)
            grant_model_authority(app_home, source_root)
            client = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(source_root,),
                )
            )

            services = client.app.state.services
            provider = services.agent_run_command._storage_provider
            self.assertIs(services.agent_run_model_authority_endpoint._storage_provider, provider)
            self.assertIs(services.agent_session_endpoint._service._execution.provider, provider)
            self.assertTrue(services.agent_session_endpoint._service._execution._legacy_allowed)
            self.assertIs(
                services.agent_run_command._runtime_loading_result.loading_result._publication_metadata.storage_provider,
                provider,
            )

            first = client.post(
                PATH,
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json=request_body(goal=PRIVATE_GOAL),
            )
            duplicate = client.post(
                PATH,
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json=request_body(goal=PRIVATE_GOAL),
            )
            conflict = client.post(
                PATH,
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json=request_body(goal="different goal"),
            )

            self.assertEqual(first.status_code, 200, first.text)
            first_body = first.json()
            self.assertEqual(first_body["result_state"], "completed")
            self.assertEqual(first_body["invocation_state"], "succeeded")
            self.assertEqual(first_body["command_origin"], "local.http")
            self.assertEqual(first_body["initiator_kind"], "local_operator")
            self.assertEqual(first_body["initiator_id"], "local.node.operator")
            self.assertNotIn("caller_plugin_id", first_body)
            self.assertEqual(first_body["response"]["output"][0]["text"], PRIVATE_OUTPUT)

            self.assertEqual(duplicate.status_code, 200)
            duplicate_body = duplicate.json()
            self.assertEqual(duplicate_body["result_state"], "duplicate_completed")
            self.assertEqual(
                duplicate_body["agent_run_invocation_id"],
                first_body["agent_run_invocation_id"],
            )
            self.assertIsNone(duplicate_body["response"])
            self.assertIsNone(duplicate_body["invocation_state"])

            self.assertEqual(conflict.status_code, 409)
            self.assertEqual(conflict.json()["result_state"], "idempotency_conflict")
            self.assertEqual(len(read_jobs(database_path(app_home), limit=20)), 1)

            traces_response = client.get("/api/v1/capability-invocations/traces")
            self.assertEqual(traces_response.status_code, 200, traces_response.text)
            traces = traces_response.json()["traces"]
            outer_trace = next(
                trace
                for trace in traces
                if trace["invocation_id"] == first_body["agent_run_invocation_id"]
            )
            self.assertEqual(outer_trace["schema_version"], 2)
            self.assertNotIn("caller_plugin_id", outer_trace)
            self.assertEqual(outer_trace["initiator"]["kind"], "local_operator")

            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()
                idempotency_rows = connection.execute(
                    "SELECT * FROM command_idempotency"
                ).fetchall()

        durable = repr((tuple(dict(row) for row in idempotency_rows), events))
        self.assertNotIn(PRIVATE_GOAL, durable)
        self.assertNotIn(PRIVATE_OUTPUT, durable)

    def test_server_generation_ignores_plugin_source_mutation_after_mount(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_direct_plugins(app_home, source_root)
            grant_model_authority(app_home, source_root)
            app = create_server_app_with_local_secret(
                app_home=app_home,
                plugin_source_roots=(source_root,),
            )

            write_agent_plugin(source_root, behavior="raise")
            response = TestClient(app).post(
                PATH,
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json=request_body(goal=PRIVATE_GOAL),
            )

            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["result_state"], "completed", response.text)

    def test_caller_and_command_spoof_fields_are_rejected_without_echo_or_effect(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_direct_plugins(app_home, source_root)
            grant_model_authority(app_home, source_root)
            body = request_body(goal=PRIVATE_GOAL)
            body.update(
                {
                    "caller_plugin_id": PRIVATE_EXTRA,
                    "command_origin": "local.cli",
                    "idempotency_key": "body-key",
                }
            )

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(source_root,),
                )
            ).post(
                PATH,
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json=body,
            )

            self.assertEqual(response.status_code, 422)
            self.assertNotIn(PRIVATE_EXTRA, response.text)
            self.assertNotIn(PRIVATE_GOAL, response.text)
            self.assertEqual(read_jobs(database_path(app_home), limit=20), ())
            self.assertEqual(command_idempotency_count(app_home), 0)

    def test_transport_rejects_schema_coercion_before_command_execution(self) -> None:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        app = create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(status),
                local_http_command_authority_verifier=_AllowingVerifier(),
                agent_run_command=_FailIfInvokedCommand(),
            )
        )
        body = request_body(goal="goal")
        body["request"]["schema_version"] = True  # type: ignore[index]

        response = TestClient(app).post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=body,
        )

        self.assertEqual(response.status_code, 422)

    def test_blocking_agent_provider_does_not_block_other_http_requests(self) -> None:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        command = _BlockingAgentRunCommand()
        app = create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(status),
                local_http_command_authority_verifier=_AllowingVerifier(),
                agent_run_command=command,
            )
        )

        async def exercise() -> tuple[int, float]:
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                started_at = asyncio.get_running_loop().time()
                agent_request = asyncio.create_task(
                    client.post(
                        PATH,
                        headers={**AUTHORIZATION, **IDEMPOTENCY},
                        json=request_body(goal="goal"),
                    )
                )
                try:
                    while not command.started.is_set():
                        if agent_request.done():
                            early_response = await agent_request
                            self.fail(
                                "agent command did not reach the blocking provider: "
                                f"{early_response.status_code} {early_response.text}"
                            )
                        if asyncio.get_running_loop().time() - started_at > 1.0:
                            self.fail("agent command did not start within one second.")
                        await asyncio.sleep(0.01)
                    status_response = await client.get("/api/v1/status")
                    elapsed = asyncio.get_running_loop().time() - started_at
                finally:
                    command.release.set()
                agent_response = await agent_request
                self.assertEqual(agent_response.status_code, 200)
                return status_response.status_code, elapsed

        status_code, elapsed = asyncio.run(exercise())

        self.assertEqual(status_code, 200)
        self.assertLess(elapsed, 1.0)

    def test_http_task_cancellation_does_not_stop_or_redispatch_model_only_work(
        self,
    ) -> None:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        command = _BlockingAgentRunCommand()
        gate = PluginLifecycleAdmission()
        mutation = Mock()
        host_command = AppAgentRunCommand(
            storage_provider=object(),
            app_home=Path("/tmp/agent-run-home"),
            plugin_source_roots=(),
            runtime_loading_result=PluginRuntimeLoadingResult.empty(),
            lifecycle_admission=gate,
        )
        app = create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(status),
                local_http_command_authority_verifier=_AllowingVerifier(),
                agent_run_command=host_command,
            )
        )

        async def exercise() -> None:
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                request = asyncio.create_task(
                    client.post(
                        PATH,
                        headers={**AUTHORIZATION, **IDEMPOTENCY},
                        json=request_body(goal="goal"),
                    )
                )
                started_at = asyncio.get_running_loop().time()
                try:
                    while not command.started.is_set():
                        if request.done():
                            self.fail("model-only command ended before cancellation")
                        if asyncio.get_running_loop().time() - started_at > 1.0:
                            self.fail("model-only command did not start within one second")
                        await asyncio.sleep(0.01)
                    request.cancel()
                    await asyncio.sleep(0)
                    self.assertFalse(command.completed.is_set())
                    self.assertIsNone(gate.try_pause_for_update())
                    with self.assertRaises(PluginLifecycleAgentActivity):
                        gate.change_plugin(mutation)
                    mutation.assert_not_called()
                finally:
                    command.release.set()

                with suppress(asyncio.CancelledError):
                    await request

                completed = await asyncio.to_thread(command.completed.wait, 1.0)
                self.assertTrue(completed)

        with (
            patch(
                "branespace.app.server.features.agents.agent_runs.composition.invoke_agent_run_from_local_http",
                side_effect=command.invoke,
            ),
            patch(
                "branespace.app.server.features.agents.agent_runs.composition.agent_run_command_projection_from_result",
                side_effect=lambda result: result,
            ),
        ):
            asyncio.run(exercise())
        gate.change_plugin(mutation)
        mutation.assert_called_once_with()

        self.assertEqual(command.invocation_count, 1)

    def test_missing_model_grant_denies_before_idempotency_or_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_direct_plugins(app_home, source_root)

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(source_root,),
                )
            ).post(
                PATH,
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json=request_body(goal=PRIVATE_GOAL),
            )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["result_state"], "admission_denied")
            self.assertIsNone(body["idempotency_state"])
            self.assertIsNone(body["agent_run_invocation_id"])
            self.assertNotIn(PRIVATE_GOAL, response.text)
            self.assertEqual(read_jobs(database_path(app_home), limit=20), ())
            self.assertEqual(command_idempotency_count(app_home), 0)

    def test_trusted_shell_explicitly_grants_and_revokes_the_exact_model_authority(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_direct_plugins(app_home, source_root)
            client = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(source_root,),
                )
            )

            missing = client.get(
                MODEL_AUTHORITY_PATH,
                headers=AUTHORIZATION,
                params=model_authority_selection(),
            )
            denied = client.post(
                PATH,
                headers={**AUTHORIZATION, "Idempotency-Key": "before-authority"},
                json=request_body(goal=PRIVATE_GOAL),
            )
            granted = client.put(
                MODEL_AUTHORITY_PATH,
                headers=AUTHORIZATION,
                json=model_authority_selection(),
            )

            self.assertEqual(missing.status_code, 200, missing.text)
            self.assertEqual(missing.json()["state"], "missing")
            self.assertEqual(denied.status_code, 200, denied.text)
            self.assertEqual(denied.json()["result_state"], "admission_denied")
            self.assertEqual(granted.status_code, 200, granted.text)
            self.assertEqual(granted.json()["state"], "active")
            self.assertEqual(granted.json()["caller_plugin_id"], AGENT_PLUGIN_ID)
            self.assertEqual(granted.json()["model_id"], MODEL_ID)
            self.assertEqual(read_jobs(database_path(app_home), limit=20), ())

            completed = client.post(
                PATH,
                headers={**AUTHORIZATION, "Idempotency-Key": "after-authority"},
                json=request_body(goal=PRIVATE_GOAL),
            )
            revoked = client.request(
                "DELETE",
                MODEL_AUTHORITY_PATH,
                headers=AUTHORIZATION,
                json=model_authority_selection(),
            )
            denied_again = client.post(
                PATH,
                headers={**AUTHORIZATION, "Idempotency-Key": "after-revoke"},
                json=request_body(goal=PRIVATE_GOAL),
            )

            self.assertEqual(completed.status_code, 200, completed.text)
            self.assertEqual(completed.json()["result_state"], "completed")
            self.assertEqual(revoked.status_code, 200, revoked.text)
            self.assertEqual(revoked.json()["state"], "revoked")
            self.assertEqual(denied_again.status_code, 200, denied_again.text)
            self.assertEqual(denied_again.json()["result_state"], "admission_denied")
            with closing(connect_database(database_path(app_home))) as connection:
                authority_events = [
                    event
                    for event in SQLiteEventStore(connection).list_events()
                    if event.event_type
                    in {
                        "kernel.permission.scoped_granted",
                        "kernel.permission.scoped_revoked",
                    }
                ]

        self.assertEqual(len(authority_events), 2)
        self.assertEqual(
            [event.actor_id for event in authority_events],
            ["local.node.operator", "local.node.operator"],
        )
        self.assertNotIn(PRIVATE_GOAL, repr(authority_events))
        self.assertNotIn(PRIVATE_OUTPUT, repr(authority_events))

    def test_exact_model_authority_validates_trust_before_input_and_rejects_drift(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_direct_plugins(app_home, source_root)
            client = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(source_root,),
                )
            )

            untrusted_query = client.get(f"{MODEL_AUTHORITY_PATH}?unsupported=PRIVATE_QUERY_VALUE")
            untrusted_body = client.put(
                MODEL_AUTHORITY_PATH,
                content="PRIVATE_MALFORMED_BODY",
            )
            with_idempotency = client.put(
                MODEL_AUTHORITY_PATH,
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json=model_authority_selection(),
            )
            drifted = model_authority_selection()
            drifted["expected_model_provider_plugin_id"] = "ai.example.replaced_owner"
            rejected = client.put(
                MODEL_AUTHORITY_PATH,
                headers=AUTHORIZATION,
                json=drifted,
            )

            self.assertEqual(untrusted_query.status_code, 401)
            self.assertEqual(untrusted_body.status_code, 401)
            self.assertNotIn("PRIVATE_QUERY_VALUE", untrusted_query.text)
            self.assertNotIn("PRIVATE_MALFORMED_BODY", untrusted_body.text)
            self.assertEqual(with_idempotency.status_code, 422)
            self.assertEqual(rejected.status_code, 422, rejected.text)
            inspected = client.get(
                MODEL_AUTHORITY_PATH,
                headers=AUTHORIZATION,
                params=model_authority_selection(),
            )
            self.assertEqual(inspected.status_code, 200)
            self.assertEqual(inspected.json()["state"], "missing")

    def test_malformed_json_and_missing_idempotency_are_bounded(self) -> None:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        app = create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(status),
                local_http_command_authority_verifier=_AllowingVerifier(),
                agent_run_command=_FailIfInvokedCommand(),
            )
        )
        client = TestClient(app)

        missing_key = client.post(PATH, headers=AUTHORIZATION, json=request_body(goal="goal"))
        malformed = client.post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            content="not-json",
        )
        duplicate_authority = client.post(
            PATH,
            headers=[
                ("Authorization", "Bearer local-secret"),
                ("Authorization", "Bearer wrong"),
                ("Idempotency-Key", "agent-http-request-1"),
            ],
            json=request_body(goal="goal"),
        )
        duplicate_idempotency = client.post(
            PATH,
            headers=[
                ("Authorization", "Bearer local-secret"),
                ("Idempotency-Key", "agent-http-request-1"),
                ("Idempotency-Key", "agent-http-request-2"),
            ],
            json=request_body(goal="goal"),
        )
        authority_collision = client.post(
            PATH,
            headers={
                **AUTHORIZATION,
                "Idempotency-Key": "local-secret",
            },
            json=request_body(goal="goal"),
        )
        oversized = client.post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            content=b"{" + (b" " * 65_536),
        )

        self.assertEqual(missing_key.status_code, 422)
        self.assertEqual(malformed.status_code, 400)
        self.assertEqual(duplicate_authority.status_code, 401)
        self.assertEqual(duplicate_idempotency.status_code, 422)
        self.assertEqual(authority_collision.status_code, 422)
        self.assertEqual(oversized.status_code, 413)
        for response in (
            missing_key,
            malformed,
            duplicate_authority,
            duplicate_idempotency,
            authority_collision,
            oversized,
        ):
            self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("not-json", malformed.text)

    def test_generic_capability_endpoint_still_rejects_agent_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(source_root,),
                )
            ).post(
                "/api/v1/capability-invocations",
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json={
                    "caller_plugin_id": AGENT_PLUGIN_ID,
                    "capability_name": AGENT_RUN_CAPABILITY_NAME,
                    "provider_id": AGENT_PROVIDER_ID,
                    "payload": {},
                },
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["result_state"], "command_denied")
            self.assertEqual(command_idempotency_count(app_home), 0)

    def test_unconfigured_agent_command_returns_503(self) -> None:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        response = TestClient(
            create_asgi_app(services=HttpServices(status_service=StaticStatusService(status)))
        ).post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=request_body(goal="goal"),
        )

        self.assertEqual(response.status_code, 503)


def request_body(*, goal: str) -> dict[str, object]:
    return {
        "agent_provider_id": AGENT_PROVIDER_ID,
        "model_provider_id": MODEL_PROVIDER_ID,
        "model_id": MODEL_ID,
        "request": {
            "schema_version": 1,
            "goal": [{"type": "text", "text": goal}],
            "metadata": {},
        },
    }


def model_authority_selection() -> dict[str, str]:
    return {
        "agent_provider_id": AGENT_PROVIDER_ID,
        "expected_agent_provider_plugin_id": AGENT_PLUGIN_ID,
        "model_provider_id": MODEL_PROVIDER_ID,
        "expected_model_provider_plugin_id": MODEL_PLUGIN_ID,
        "model_id": MODEL_ID,
    }


def activate_direct_plugins(app_home: Path, source_root: Path) -> None:
    for plugin_id in (MODEL_PLUGIN_ID, AGENT_PLUGIN_ID):
        install_enable_activate_plugin(app_home, plugin_id, source_root)


def command_idempotency_count(app_home: Path) -> int:
    with closing(connect_database(database_path(app_home))) as connection:
        row = connection.execute("SELECT COUNT(*) AS count FROM command_idempotency").fetchone()
    assert row is not None
    return int(row["count"])


class _AllowingVerifier:
    @property
    def authority_scope(self) -> str:
        return "test"

    def verify(self, *, authorization_header: str | None):
        from branespace.kernel.domain.governance.http_command_authority import (
            LocalHttpCommandAuthorityDecision,
        )

        return LocalHttpCommandAuthorityDecision(
            allowed=True,
            reason="allowed",
            authority_scope="test",
        )

    def idempotency_key_collides_with_authority(self, *, idempotency_key: str) -> bool:
        return idempotency_key in {"local-secret", "Bearer local-secret"}


class _FailIfInvokedCommand:
    def invoke(self, **kwargs):
        raise AssertionError("command must not be invoked")


class _BlockingAgentRunCommand:
    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self.completed = threading.Event()
        self.invocation_count = 0

    def invoke(self, **kwargs) -> AgentRunCommandProjection:
        self.invocation_count += 1
        self.started.set()
        self.release.wait(timeout=2.0)
        self.completed.set()
        return AgentRunCommandProjection(
            command_name="kernel.agent_runs.invoke",
            command_origin="local.http",
            initiator_kind="local_operator",
            initiator_id="local.node.operator",
            capability_name="agent.run",
            requested_agent_provider_id=AGENT_PROVIDER_ID,
            requested_model_provider_id=MODEL_PROVIDER_ID,
            selected_model_id=MODEL_ID,
            result_state="completed",
            result_reason="agent run completed.",
            idempotency_state="reserved",
            idempotency_reason="reserved",
            idempotency_record_state="completed",
            idempotency_failure_category=None,
            idempotency_failure_reason=None,
            invocation_state="succeeded",
            invocation_reason="agent run completed.",
            agent_run_invocation_id="invocation-1",
            job_id=None,
            run_id=None,
            move_id=None,
            child_model_invocation_id=None,
            response_payload=None,
            trace_event_id=None,
            trace_event_sequence=None,
        )


if __name__ == "__main__":
    unittest.main()
