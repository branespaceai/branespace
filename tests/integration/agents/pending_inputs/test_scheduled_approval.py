"""An unattended occurrence reaches the normal HTTP MCP approval ceremony."""

import time
import unittest
from contextlib import ExitStack
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions.composition import AppAgentSessionEndpoint
from branespace.app.server.features.agents.agent_sessions.routing import AppRoutingSessionEndpoint
from branespace.app.server.features.agents.scheduling.endpoint import AppSchedulerEndpoint
from branespace.app.services.agents.routing.invocation import RoutingInvocationResult
from branespace.app.services.agents.scheduling.service import ScheduledTasks
from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileCandidate
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.features.agents.agent_sessions.function_tool_contracts import (
    FunctionToolWebEndpointConflict,
)
from tests.integration.agents.function_tool_preparation.submissions import test_submission as worker
from tests.integration.agents.function_tool_preparation.submissions.test_web_controls import (
    _HttpControls,
)
from tests.integration.agents.function_tools.profiles.test_http_presets import services
from tests.integration.agents.pending_inputs.test_scheduled_tasks import Calendar
from tests.support.http.fakes import FakeAuthorityVerifier


class ScheduledApprovalTests(unittest.TestCase):
    def test_unattended_run_requires_signed_consent_and_has_one_durable_turn(self):
        self.exercise(routed=False)

    def test_routed_occurrence_links_acceptance_atomically_and_preserves_mcp_consent(self):
        self.exercise(routed=True)

    def exercise(self, *, routed):
        f = worker.FunctionToolHostedWebEndpointTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        tools = f.endpoint
        profile = SimpleNamespace(
            profile_id="preset_" + "e" * 32,
            revision="rev_" + "f" * 32,
            status="active",
            document=SimpleNamespace(
                router_provider_id="fixture.router",
                fallback_alias=None,
                candidates=(
                    RoutingProfileCandidate(
                        "agent",
                        "agent.run.composition_preset.sequential_function_tools_trusted_host.v1",
                        f.f.roles.profile.record.preset_id,
                        f.f.roles.profile.record.revision,
                        "Selected agent",
                    ),
                ),
            ),
        )
        stack = ExitStack()
        self.addCleanup(stack.close)
        if routed:
            stack.enter_context(
                patch.object(AppRoutingSessionEndpoint, "_profile", return_value=profile)
            )
            stack.enter_context(
                patch(
                    "branespace.app.server.features.agents.agent_sessions.routing.inspect_router_binding",
                    return_value=SimpleNamespace(classifier=None),
                )
            )
            stack.enter_context(
                patch(
                    "branespace.app.server.features.agents.agent_sessions.routing.routing_context",
                    return_value=((), None),
                )
            )
            stack.enter_context(
                patch(
                    "branespace.app.services.agents.routing_profiles.authority.require_routing_profile_authority",
                    return_value=(),
                )
            )
            stack.enter_context(
                patch(
                    "branespace.app.services.agents.routing.invocation.invoke_profile_route",
                    return_value=RoutingInvocationResult("selected", target_alias="agent"),
                )
            )
        scheduler = AppSchedulerEndpoint(
            home=f.h.home,
            roots=tools._configuration["plugin_source_roots"],
            mounted=tools._mounted,
            sessions=AppAgentSessionEndpoint(service=f.f.f.sessions, worker=None),
            tools=tools,
            routing=SimpleNamespace(
                _roots=tools._configuration["plugin_source_roots"],
                _mounted=tools._mounted,
                _vault=None,
                _catalog=f.f.f.f.catalog,
            ),
        )
        self.addCleanup(scheduler.stop)
        now = [datetime(2026, 10, 4, 8, tzinfo=UTC)]
        scheduler.service = ScheduledTasks(f.h.home, Calendar(), clock=lambda: now[0])
        client = TestClient(
            create_asgi_app(
                services=replace(
                    services(
                        None,
                        verifier=FakeAuthorityVerifier(
                            authority_scope=f.surface["authority_scope"]
                        ),
                    ),
                    function_tool_web_endpoint=tools,
                    agent_session_endpoint=scheduler.sessions,
                    scheduler_endpoint=scheduler,
                )
            )
        )
        self.addCleanup(client.close)
        f.endpoint = _HttpControls(f, client)
        headers = f.endpoint.headers(dict(f.surface), mutation=True)
        scheduler.start()
        cached = []

        def submit(**changes):
            if cached:
                if changes:
                    raise FunctionToolWebEndpointConflict()
                return cached[0]
            command = dict(
                schedule_id=str(uuid4()),
                expected_revision=0,
                active=True,
                definition=dict(
                    title="Scheduled MCP test",
                    provider_id="fixture.calendar",
                    conversation_mode="new",
                    family="routing" if routed else "function_tools",
                    rule=dict(
                        frequency="hourly",
                        timezone="UTC",
                        hour=0,
                        minute=0,
                        weekday=0,
                        monthday=1,
                        once_at="",
                    ),
                    submission=dict(
                        **(
                            dict(
                                router_profile_id=profile.profile_id,
                                expected_revision=profile.revision,
                            )
                            if routed
                            else dict(
                                preset_id=f.f.roles.profile.record.preset_id,
                                expected_revision=f.f.roles.profile.record.revision,
                            )
                        ),
                        goal=[dict(type="text", text="Use the selected tool, then answer.")],
                        computer_allowance=1,
                        delegation_lifetime_seconds=600,
                    ),
                ),
            )
            self.assertEqual(client.post("/api/v1/scheduled-tasks", json=command).status_code, 401)
            invalid = command | {"definition": command["definition"] | {"rule": {}}}
            self.assertEqual(
                client.post("/api/v1/scheduled-tasks", json=invalid, headers=headers).status_code,
                422,
            )
            created = client.post("/api/v1/scheduled-tasks", json=command, headers=headers)
            self.assertEqual(created.status_code, 200, created.text)
            normalized = command["definition"] | {
                "submission": command["definition"]["submission"]
                | {"attachments": [], "attachment_egress_confirmed": False, "read_requests": []}
            }
            self.assertEqual(created.json()["tasks"][0]["definition"], normalized)
            self.assertEqual(
                client.post("/api/v1/scheduled-tasks", json=command, headers=headers).status_code,
                409,
            )
            now[0] += timedelta(hours=1)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                with scheduler._lock:
                    executions = tuple(scheduler._executions.values())
                if executions and executions[0]._submitted is not None:
                    execution = executions[0]
                    break
                time.sleep(0.02)
            else:
                self.fail("The scheduled occurrence was not admitted by the host clock.")
            if routed:
                with scheduler.service.transaction() as store:
                    self.assertEqual(
                        store.occurrence(execution.occurrence.occurrence_id).state, "running"
                    )
            cached.append(execution._submitted)
            turn = cached[0].turn
            path = f"/api/v1/scheduled-tasks/presentation/{turn.session_id}/{turn.turn_id}"
            self.assertEqual(client.get(path).status_code, 401)
            self.assertEqual(
                client.get(
                    path, headers=headers | {"Branespace-Presenter-Session-Id": str(uuid4())}
                ).status_code,
                503,
            )
            response = client.get(path, headers=headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(
                response.json()["presenter"]["presenter_session_id"],
                execution._session.presenter_session_id,
            )
            # The occurrence identity can prove only this private run. It is not
            # admitted as an HTTP/browser session or a general submission grant.
            self.assertEqual(
                client.get(
                    path,
                    headers=headers
                    | {"Branespace-Presenter-Session-Id": execution._session.presenter_session_id},
                ).status_code,
                503,
            )
            f.f.session = execution._session
            f.f.registry = execution.presentation_registry
            f.f.f.session_id = turn.session_id
            return cached[0]

        f.submit = submit
        f.exercise_hosted_tool_worker(retire=False)
        scheduler.service.reconcile()
        self.assertEqual(scheduler.service.snapshot()[0]["occurrences"][0]["state"], "completed")
        task = client.get("/api/v1/scheduled-tasks", headers=headers).json()["tasks"][0]
        control = f"/api/v1/scheduled-tasks/{task['schedule_id']}/control"
        pause = {"expected_revision": task["revision"], "action": "pause"}
        paused = client.post(control, headers=headers, json=pause)
        self.assertEqual(paused.status_code, 200, paused.text)
        self.assertEqual(paused.json()["tasks"][0]["state"], "paused")
        self.assertEqual(client.post(control, headers=headers, json=pause).status_code, 409)
        deleted = client.post(
            control,
            headers=headers,
            json={
                "expected_revision": paused.json()["tasks"][0]["revision"],
                "action": "delete",
            },
        )
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(deleted.json()["tasks"], [])
