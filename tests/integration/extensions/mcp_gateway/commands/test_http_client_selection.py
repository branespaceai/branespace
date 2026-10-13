"""Real authenticated HTTP client-choice commands on one mounted setup owner."""

from __future__ import annotations

import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tools import (
    AppFunctionToolPresetEndpoint,
)
from branespace.app.services.governance.connections.catalog.client_options import (
    RemoteToolClientSelectionOutcomeUnknown,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.extensions.mcp_gateway.clients import test_client_options as fixture
from tests.support.connections.fixtures import last_event_sequence
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService
from tests.support.substrate.home import sqlite_storage_provider

AUTHORIZATION = {"Authorization": "Bearer fixture-local-authority"}
ROUTES = "branespace.surfaces.http.features.governance.connections.remote_tool_routes"


class RemoteClientHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.RemoteClientOptionsTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        fixture.RemoteClientOptionsTests.tearDownClass()

    def setUp(self):
        self.f = fixture.RemoteClientOptionsTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.profiles = self.profile_endpoint()
        self.endpoint = self.profiles.remote_tools
        self.client = self.http(self.profiles)
        self.base = "/api/v1/agent-tool-remote-sources/" + self.f.query["source_id"]
        self.query = {"connection_id": self.f.query["connection_id"]}

    def profile_endpoint(self):
        profiles = AppFunctionToolPresetEndpoint(
            storage_provider=sqlite_storage_provider(self.f.home),
            app_home=self.f.home,
            plugin_source_roots=self.f.roots,
            mounted_runtime=self.f.mounted,
        )
        self.addCleanup(profiles.close)
        return profiles

    def http(self, profiles, *, allowed=True):
        services = HttpServices(
            status_service=StaticStatusService(
                KernelStatus(
                    checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
                )
            ),
            local_http_command_authority_verifier=FakeAuthorityVerifier(allowed=allowed),
            function_tool_preset_endpoint=profiles,
            remote_tool_endpoint=profiles.remote_tools,
        )
        client = TestClient(create_asgi_app(services=services), headers=AUTHORIZATION)
        self.addCleanup(client.close)
        return client

    def options(self):
        response = self.client.get(self.base + "/remote-client-options", params=self.query)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def save_body(self, options):
        return dict(
            self.query,
            remote_client_options_snapshot_id=options["remote_client_options_snapshot_id"],
            option_id=options["options"][0]["option_id"],
            expected_revision=options["selection_revision"],
            idempotency_key=str(uuid4()),
        )

    def test_http_options_save_inspect_clear_and_duplicate_share_one_durable_choice(self):
        before = last_event_sequence(self.f.home)
        with patch("socket.getaddrinfo", side_effect=AssertionError("client setup did DNS")):
            options = self.options()
            self.assertEqual(options["selection_revision"], 0)
            self.assertEqual(last_event_sequence(self.f.home), before)
            self.assertNotIn(fixture.ENDPOINT, str(options))
            self.assertIs(self.profiles._service._catalog._remote_catalog, self.endpoint.catalog)
            body = self.save_body(options)
            selected = self.client.put(self.base + "/remote-client-binding", json=body)
            self.assertEqual(selected.status_code, 200, selected.text)
            self.assertEqual(selected.json()["selection"]["state"], "selected")
            self.assertEqual(last_event_sequence(self.f.home), before + 1)
            inspected = self.client.get(self.base + "/remote-client-binding", params=self.query)
            self.assertEqual(inspected.json(), selected.json()["selection"])
            cleared = self.client.request(
                "DELETE",
                self.base + "/remote-client-binding",
                json=dict(self.query, expected_revision=1, idempotency_key=str(uuid4())),
            )
            self.assertEqual(cleared.status_code, 200, cleared.text)
            self.assertEqual(cleared.json()["selection"]["state"], "cleared")
            repeated = self.client.put(self.base + "/remote-client-binding", json=body)
            self.assertTrue(repeated.json()["duplicate"])
            self.assertEqual(repeated.json()["selection"], cleared.json()["selection"])
            self.assertEqual(last_event_sequence(self.f.home), before + 2)
            for response in (selected, inspected, cleared, repeated):
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn(fixture.ENDPOINT, response.text)

    def test_new_host_reads_saved_intent_but_rejects_old_options_and_stale_revision(self):
        body = self.save_body(self.options())
        selected = self.client.put(self.base + "/remote-client-binding", json=body)
        self.assertEqual(selected.status_code, 200, selected.text)
        conflict = self.client.put(
            self.base + "/remote-client-binding", json=body | {"idempotency_key": str(uuid4())}
        )
        self.assertEqual(conflict.status_code, 409)
        self.profiles.close()
        renewed = self.http(self.profile_endpoint())
        self.assertEqual(
            renewed.get(self.base + "/remote-client-binding", params=self.query).json(),
            selected.json()["selection"],
        )
        before = last_event_sequence(self.f.home)
        stale = renewed.put(
            self.base + "/remote-client-binding",
            json=body | {"expected_revision": 1, "idempotency_key": str(uuid4())},
        )
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(last_event_sequence(self.f.home), before)

    def test_authority_precedes_body_and_closed_inputs_reject_before_any_command(self):
        denied = self.http(self.profiles, allowed=False)
        for method, path in (
            ("GET", "/remote-client-options"),
            ("GET", "/remote-client-binding"),
            ("PUT", "/remote-client-binding"),
            ("DELETE", "/remote-client-binding"),
        ):
            with patch(ROUTES + ".parse_bounded_json_body") as parser:
                response = denied.request(
                    method,
                    self.base + path + "?unknown=fixture-private",
                    content="{fixture-private",
                )
                self.assertEqual(response.status_code, 401, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("fixture-private", response.text)
                parser.assert_not_called()
        body = self.save_body(self.options())
        before = last_event_sequence(self.f.home)
        with patch.object(
            self.endpoint,
            "save_client_selection",
            side_effect=AssertionError("invalid request reached command"),
        ):
            for change in (
                {"endpoint": "fixture-private"},
                {"command_origin": "local.cli"},
                {"risk_class": "low"},
                {"expected_revision": True},
                {"option_id": "fixture.client"},
                {"idempotency_key": "x" * 5000},
            ):
                response = self.client.put(self.base + "/remote-client-binding", json=body | change)
                self.assertIn(response.status_code, (413, 422), response.text)
                self.assertNotIn("fixture-private", response.text)
            duplicate_json = (
                '{"connection_id":"'
                + self.query["connection_id"]
                + '","connection_id":"fixture-private"}'
            )
            response = self.client.put(
                self.base + "/remote-client-binding",
                content=duplicate_json,
                headers={"Content-Type": "application/json"},
            )
            self.assertEqual(response.status_code, 400, response.text)
        repeated = self.client.get(
            self.base + "/remote-client-options",
            params=[("connection_id", self.query["connection_id"])] * 2,
        )
        self.assertEqual(repeated.status_code, 422)
        self.assertEqual(last_event_sequence(self.f.home), before)

    def test_uncertain_command_has_a_fixed_inspection_message_without_provider_contents(self):
        body = self.save_body(self.options())
        with patch.object(
            self.endpoint._authority,
            "save_client_selection",
            side_effect=RemoteToolClientSelectionOutcomeUnknown("fixture-private"),
        ):
            response = self.client.put(self.base + "/remote-client-binding", json=body)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertIn("outcome is unknown", response.text)
        self.assertNotIn("fixture-private", response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
