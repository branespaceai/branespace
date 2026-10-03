"""Disposable real router/classifier through HTTP to ordinary canonical turn acceptance."""

import unittest
from dataclasses import replace
from types import SimpleNamespace

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions.composition import AppAgentSessionEndpoint
from branespace.app.server.features.agents.agent_sessions.routing import AppRoutingSessionEndpoint
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.routing.runtime_fixture import ROUTER_AVAILABLE, RuntimeFixture
from tests.integration.agents.sessions.http_session_fixtures import route_services


@unittest.skipUnless(ROUTER_AVAILABLE, "standalone profile.router source not supplied")
class MountedRoutingHandoffTests(unittest.TestCase):
    def test_real_mounted_route_http_acceptance_and_duplicate_do_not_classify_twice(self):
        fixture = RuntimeFixture()
        self.addCleanup(fixture.close)
        profile = fixture.create_profile()
        service = AgentSessionService(app_home=fixture.home, plugin_source_roots=(fixture.root,))
        scope = f"app_home:{fixture.home}"
        session = service.create_session(
            command_origin="local.http", authority_scope=scope, idempotency_key="new-session"
        ).session.session_id
        endpoint = AppAgentSessionEndpoint(service=service, worker=None)
        routing = AppRoutingSessionEndpoint(
            app_home=fixture.home,
            plugin_source_roots=(fixture.root,),
            mounted_runtime=fixture.mounted,
            session_endpoint=endpoint,
            function_tool_endpoint=SimpleNamespace(require_surface=lambda **surface: surface),
        )
        self.addCleanup(routing.close)
        services = replace(route_services(endpoint), routing_submission_endpoint=routing)
        with TestClient(create_asgi_app(services=services)) as client:
            headers = {
                "Authorization": "Bearer local-secret",
                "Origin": "http://127.0.0.1:5173",
                "Branespace-Presenter-Session-Id": "00000000-0000-4000-8000-000000000148",
                "Idempotency-Key": "one-routing-submission",
            }
            path = f"/api/v1/agent-sessions/{session}/routing-turns"
            body = {
                "router_profile_id": profile.profile_id,
                "expected_revision": profile.revision,
                "goal": [{"type": "text", "text": "Please act on this request."}],
                "computer_allowance": 1,
                "delegation_lifetime_seconds": 60,
            }
            accepted = client.post(path, headers=headers, json=body)
            self.assertEqual(202, accepted.status_code, accepted.text)
            with routing._lock:
                owners = tuple(routing._owners.values())
            for _, thread, _ in owners:
                thread.join(10)
                self.assertFalse(thread.is_alive())
            final = client.get(path + "/submission", headers=headers)
            self.assertEqual(200, final.status_code, final.text)
            self.assertEqual("submitted", final.json()["state"], final.text)
            self.assertEqual("act", final.json()["selected_target"]["alias"])
            replay = client.post(path, headers=headers, json=body)
            self.assertEqual(202, replay.status_code, replay.text)
            self.assertEqual(final.json()["submission"], replay.json()["submission"])
            self.assertEqual(1, len(fixture.model_calls()))
            self.assertEqual(1, len(service.get_session(session_id=session).turns))
