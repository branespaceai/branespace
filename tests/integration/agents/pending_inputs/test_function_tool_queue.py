"""Queue admission and HTTP receipt recovery retain the real MCP approval ceremony."""

import unittest
from dataclasses import replace
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions.composition import AppAgentSessionEndpoint
from branespace.app.server.features.agents.agent_sessions.pending_inputs import (
    AppPendingInputEndpoint,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.features.agents.agent_sessions.schemas import (
    AgentSessionTurnSubmissionResponse,
)
from tests.integration.agents.function_tool_preparation.submissions import test_submission as worker
from tests.integration.agents.function_tool_preparation.submissions.test_web_controls import (
    _HttpControls,
)
from tests.integration.agents.function_tools.profiles.test_http_presets import services
from tests.integration.agents.routing import test_web_handoff as routing_fixture
from tests.support.agents.inputs.routing import persist_synthetic_router
from tests.support.http.fakes import FakeAuthorityVerifier


class QueuedFunctionToolHttpTests(unittest.TestCase):
    def test_routed_queue_receipt_is_readable_but_its_key_cannot_submit_or_cancel(self):
        f = routing_fixture.RoutingHttpTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        persist_synthetic_router(f.f.service, f.f.profile)
        queue = AppPendingInputEndpoint(
            home=f.f.service.app_home,
            session=f.f.sessions,
            function_tools=f.f.tools,
            routing=f.f.owner,
        )
        self.addCleanup(queue.close)
        input_id = str(uuid4())
        queue.enqueue(
            session_id=f.f.session,
            input_id=input_id,
            mode="queue",
            family="routing",
            submission=f.body,
            target_turn_id=None,
            surface=f.f.surface,
        )
        queue._dispatch(queue.service.claim(f.f.session))
        self.assertTrue(f.f.started.wait(5))
        f.f.release.set()
        with f.f.owner._lock:
            threads = [thread for _, thread, _ in f.f.owner._owners.values()]
        for thread in threads:
            thread.join(5)
            self.assertFalse(thread.is_alive())
        final = f.f.owner.read_submission(
            session_id=f.f.session,
            idempotency_key="pending-input-" + input_id,
            **f.f.surface,
        )
        headers = f.headers | {"Idempotency-Key": "pending-input-" + input_id}
        read = f.client.get(f.path + "/submission", headers=headers)
        self.assertEqual(read.status_code, 200, read.text)
        self.assertEqual(read.headers["cache-control"], "no-store")
        self.assertEqual(
            read.json()["submission"]["turn"]["turn_id"], final["submission"].turn.turn_id
        )
        self.assertEqual(f.client.post(f.path, headers=headers, json=f.body).status_code, 422)
        cancel = f.client.post(f.path + "/" + final["attempt_id"] + "/cancel", headers=headers)
        self.assertEqual(cancel.status_code, 422)
        self.assertEqual(len(f.f.calls), 1)

    def test_queue_to_receipt_to_signed_mcp_approval_and_completed_turn(self):
        f = worker.FunctionToolHostedWebEndpointTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        original_tools = f.endpoint
        session = AppAgentSessionEndpoint(service=f.f.f.sessions, worker=None)
        queue = AppPendingInputEndpoint(
            home=f.h.home, session=session, function_tools=original_tools, routing=None
        )
        self.addCleanup(queue.close)
        client = TestClient(
            create_asgi_app(
                services=replace(
                    services(
                        None,
                        verifier=FakeAuthorityVerifier(
                            authority_scope=f.surface["authority_scope"]
                        ),
                    ),
                    function_tool_web_endpoint=original_tools,
                    agent_session_endpoint=session,
                    pending_input_endpoint=queue,
                )
            )
        )
        self.addCleanup(client.close)
        controls = _HttpControls(f, client)
        f.endpoint = controls
        input_id = str(uuid4())
        path = f"/api/v1/agent-sessions/{f.f.f.session_id}"
        headers = controls.headers(dict(f.surface), mutation=True)
        receipt_headers = headers | {"Idempotency-Key": "pending-input-" + input_id}

        def submit(**changes):
            command = (
                dict(
                    preset_id=f.f.roles.profile.record.preset_id,
                    expected_revision=f.f.roles.profile.record.revision,
                    computer_allowance=1,
                    delegation_lifetime_seconds=600,
                    goal=[
                        dict(type="text", text=text)
                        for text in changes.pop(
                            "text_blocks", ("Use the selected tool, then answer.",)
                        )
                    ],
                )
                | changes
            )
            blocked = client.post(
                path + "/function-tool-turns", headers=receipt_headers, json=command
            )
            self.assertEqual(blocked.status_code, 422)
            controls.request(
                "POST",
                path + "/inputs",
                headers=headers,
                json=dict(
                    input_id=input_id,
                    mode="queue",
                    family="function_tools",
                    submission=command,
                ),
            )
            if item := queue.service.claim(f.f.f.session_id):
                queue._dispatch(item)
            snapshot = controls.request("GET", path + "/inputs", headers=headers)
            self.assertEqual(snapshot["items"][0]["state"], "running")
            receipt = controls.request(
                "GET", path + "/function-tool-turns/submission", headers=receipt_headers
            )
            self.assertEqual(receipt["state"], "accepted")
            self.assertEqual(
                snapshot["items"][0]["turn_id"], receipt["submission"]["turn"]["turn_id"]
            )
            # A matching queue identity alone cannot borrow another presenter's owner.
            rejected = client.get(
                path + "/function-tool-turns/submission",
                headers=receipt_headers
                | {
                    "Branespace-Presenter-Session-Id": str(uuid4()),
                },
            )
            self.assertEqual(rejected.status_code, 503)
            return AgentSessionTurnSubmissionResponse.model_validate(receipt["submission"])

        f.submit = submit
        # This drives the actual model/tool/model worker and local MCP server.
        # Its assertions prove zero MCP calls before explicit signed consent,
        # one afterwards, exact proof binding, and a completed canonical turn.
        f.exercise_hosted_tool_worker(retire=False)
        self.assertEqual(queue.snapshot(session_id=f.f.f.session_id)["items"], [])
        self.assertEqual(
            f.f.f.sessions.get_session(session_id=f.f.f.session_id).summary.turn_count, 1
        )
