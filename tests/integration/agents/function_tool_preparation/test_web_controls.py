"""Real HTTP function-tool workflow plus rejection-before-input boundary checks."""

from __future__ import annotations

import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.application.lifespan import AppServerLifespan
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.features.agent_sessions import function_tool_routes as routes
from branespace.surfaces.http.features.agent_sessions.function_tool_contracts import (
    FunctionToolWebEndpointConflict,
    FunctionToolWebEndpointUnavailable,
)
from branespace.surfaces.http.features.agent_sessions.schemas import (
    AgentSessionTurnSubmissionResponse,
)
from tests.integration.agents.function_tool_preparation import test_submission as endpoint_fixture
from tests.integration.agents.function_tools.test_http_presets import AUTHORIZATION, services
from tests.support.http.fakes import FakeAuthorityVerifier
from tests.system.computer.executions import test_server_lifespan_shutdown as lifespan_fixture


class FunctionToolWebHttpWorkerTests(endpoint_fixture.FunctionToolHostedWebEndpointTests):
    """Run the same worker scenario through the actual ASGI surface and schemas."""

    def setUp(self):
        super().setUp()
        self.client = TestClient(
            create_asgi_app(
                services=replace(
                    services(
                        None,
                        verifier=FakeAuthorityVerifier(
                            authority_scope=self.surface["authority_scope"]
                        ),
                    ),
                    function_tool_web_endpoint=self.endpoint,
                )
            )
        )
        self.addCleanup(self.client.close)
        self.endpoint = _HttpControls(self, self.client)


class _HttpControls:
    def __init__(self, case, client):
        self.case, self.client = case, client

    def submit(self, **command):
        headers = self.headers(command, mutation=True)
        session = command.pop("session_id")
        command["goal"] = [{"type": "text", "text": text} for text in command.pop("text_blocks")]
        value = self.request(
            "POST",
            f"/api/v1/agent-sessions/{session}/function-tool-turns",
            headers=headers,
            json=command,
        )
        return AgentSessionTurnSubmissionResponse.model_validate(value)

    def initial(self, **query):
        headers = self.headers(query)
        session, turn = query.pop("session_id"), query.pop("turn_id")
        return self.request(
            "GET",
            f"/api/v1/agent-sessions/{session}/function-tool-turns/{turn}/initial-consent",
            headers=headers,
            params=query,
        )

    def decide_initial(self, **command):
        headers = self.headers(command, mutation=True)
        session, turn = command.pop("session_id"), command.pop("turn_id")
        challenge, decision = command.pop("challenge_id"), command.pop("decision")
        return self.request(
            "POST",
            f"/api/v1/agent-sessions/{session}/function-tool-turns/{turn}/initial-consent/{challenge}/{decision}",
            headers=headers,
            json=command,
        )

    def tool_session(self, **command):
        headers = self.headers(command, mutation=True)
        job = command.pop("job_id")
        return self.request(
            "POST",
            f"/api/v1/agent-runs/{job}/function-tool-operation-approval/presenter-session",
            headers=headers,
            json=command,
        )

    def tool_approval(self, **query):
        headers = self.headers(query)
        job = query.pop("job_id")
        return self.request(
            "GET",
            f"/api/v1/agent-runs/{job}/function-tool-operation-approval",
            headers=headers,
            params=query,
        )

    def decide_tool(self, **command):
        headers = self.headers(command, mutation=True)
        job, approval, decision = (
            command.pop("job_id"),
            command.pop("approval_id"),
            command.pop("decision"),
        )
        return self.request(
            "POST",
            f"/api/v1/agent-runs/{job}/function-tool-operation-approval/{approval}/{decision}",
            headers=headers,
            json=command,
        )

    def headers(self, command, *, mutation=False):
        command.pop("authority_scope")
        origin = command.pop("shell_origin")
        headers = dict(
            AUTHORIZATION,
            **{"Branespace-Presenter-Session-Id": command.pop("presenter_session_id")},
        )
        if mutation:
            headers["Origin"] = origin
        if "idempotency_key" in command:
            headers["Idempotency-Key"] = command.pop("idempotency_key")
        return headers

    def request(self, method, path, **values):
        response = self.client.request(method, path, **values)
        self.case.assertEqual(response.headers.get("cache-control"), "no-store")
        if response.status_code == 409:
            raise FunctionToolWebEndpointConflict()
        if response.status_code == 503:
            raise FunctionToolWebEndpointUnavailable()
        self.case.assertIn(response.status_code, (200, 202), response.text)
        return response.json()


class _BoundaryEndpoint:
    def __init__(self):
        self.calls = []
        self.revoked = False

    def require_surface(self, **surface):
        self.calls.append("surface")
        if self.revoked:
            raise FunctionToolWebEndpointUnavailable()
        return surface

    def __getattr__(self, name):
        def unavailable(**inputs):
            self.calls.append(name)
            raise AssertionError("An invalid request reached the application command.")

        return unavailable


class FunctionToolWebHttpBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.endpoint = _BoundaryEndpoint()
        self.verifier = FakeAuthorityVerifier()
        self.client = TestClient(
            create_asgi_app(
                services=replace(
                    services(None, verifier=self.verifier), function_tool_web_endpoint=self.endpoint
                )
            )
        )
        self.addCleanup(self.client.close)
        self.session, self.turn, self.job, self.approval = (str(uuid4()) for _ in range(4))
        self.headers = dict(
            AUTHORIZATION,
            **{
                "Origin": "http://127.0.0.1:18873",
                "Branespace-Presenter-Session-Id": str(uuid4()),
                "Idempotency-Key": str(uuid4()),
            },
        )
        self.turn_path = f"/api/v1/agent-sessions/{self.session}/function-tool-turns"
        self.initial_path = f"{self.turn_path}/{self.turn}/initial-consent"
        self.tool_path = f"/api/v1/agent-runs/{self.job}/function-tool-operation-approval"

    def test_authority_origin_and_presenter_loss_reject_before_reading_command_bodies(self):
        commands = (
            self.turn_path,
            f"{self.initial_path}/{self.approval}/approve",
            f"{self.tool_path}/presenter-session",
            f"{self.tool_path}/{self.approval}/deny",
        )
        with patch.object(
            routes, "parse_bounded_json_body", side_effect=AssertionError("body read")
        ) as body:
            for failure in ("authority", "origin", "presenter", "revoked"):
                for path in commands:
                    with self.subTest(failure=failure, path=path):
                        self.verifier.allowed = failure != "authority"
                        self.endpoint.revoked = failure == "revoked"
                        headers = dict(self.headers)
                        if failure == "origin":
                            headers.pop("Origin")
                        if failure == "presenter":
                            headers.pop("Branespace-Presenter-Session-Id")
                        response = self.client.post(
                            path, headers=headers, content="invalid private body"
                        )
                        self.assertIn(response.status_code, (401, 422, 503))
                        self.assertEqual(response.headers.get("cache-control"), "no-store")
                        self.assertNotIn("private", response.text)
            body.assert_not_called()
        self.assertEqual(set(self.endpoint.calls), {"surface"})

    def test_duplicate_unbounded_and_foreign_controls_never_reach_the_owner(self):
        for query in (
            "after_revision=0&after_revision=1",
            "after_revision=-1",
            "wait_ms=30001",
            "wait_ms=true",
            "after_revision=9223372036854775808",
            "run_id=foreign",
        ):
            with self.subTest(query=query):
                response = self.client.get(self.initial_path + "?" + query, headers=self.headers)
                self.assertEqual(response.status_code, 422, response.text)
        for content, expected in (
            ('{"approved":true}', 422),
            ('{"preset_id":"a","preset_id":"b"}', 400),
            ("x" * 2_000_001, 413),
        ):
            response = self.client.post(self.turn_path, headers=self.headers, content=content)
            self.assertEqual(response.status_code, expected, response.text)
        self.assertEqual(set(self.endpoint.calls), {"surface"})


class FunctionToolWebShutdownTests(unittest.IsolatedAsyncioTestCase):
    async def test_unsettled_host_prevents_catalog_and_presenter_teardown_until_retry(self):
        events = []

        def close_runs():
            events.append("runs.close")
            if events.count("runs.close") == 1:
                raise FunctionToolWebEndpointUnavailable()

        lifespan = AppServerLifespan(
            mounted_runtime=lifespan_fixture._LifecycleRuntime(events),
            memory_wake_worker=None,
            computer_executions=lifespan_fixture._LifecycleComputerExecution(events),
            function_tool_runs_close=close_runs,
            function_tool_presets_close=lambda: events.append("catalog.close"),
        )
        await lifespan.start()
        with self.assertRaises(FunctionToolWebEndpointUnavailable):
            await lifespan.stop()
        self.assertNotIn("catalog.close", events)
        self.assertNotIn("runtime.stop", events)
        await lifespan.stop()
        await lifespan.stop()
        self.assertEqual(events.count("runs.close"), 2)
        self.assertEqual(events.count("catalog.close"), 1)
        self.assertLess(events.index("runs.close"), events.index("catalog.close"))
        self.assertLess(events.index("catalog.close"), events.index("runtime.stop"))
