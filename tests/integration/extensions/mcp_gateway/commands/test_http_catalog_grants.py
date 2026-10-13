"""Authenticated HTTP grant reviews and commands use canonical currentness."""

from __future__ import annotations

import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tools import (
    AppFunctionToolPresetEndpoint,
)
from branespace.app.services.governance.connections import update_connection
from branespace.app.services.governance.connections.catalog.authority import (
    RemoteCatalogAuthorityOutcomeUnknown,
    RemoteCatalogAuthorityUnavailable,
    RemoteCatalogOAuthReauthorizationRequired,
)
from branespace.app.services.governance.connections.catalog.sources import (
    create_custom_remote_source,
    update_custom_remote_source,
)
from branespace.kernel.domain.tools.remote.sources import CUSTOM_REMOTE_SOURCE_SCHEMA_ID
from tests.integration.extensions.mcp_gateway.catalog import test_catalog_authority as fixture
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.mcp_gateway import save_client_selection
from tests.support.substrate.home import sqlite_storage_provider

from . import test_http_client_selection as http_fixture


class RemoteCatalogGrantHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.RemoteCatalogAuthorityTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        fixture.RemoteCatalogAuthorityTests.tearDownClass()

    def setUp(self):
        self.f = fixture.RemoteCatalogAuthorityTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.profiles = AppFunctionToolPresetEndpoint(
            storage_provider=sqlite_storage_provider(self.f.home),
            app_home=self.f.home,
            plugin_source_roots=self.f.roots,
            mounted_runtime=self.f.mounted,
        )
        self.addCleanup(self.profiles.close)
        self.endpoint = self.profiles.remote_tools
        self.client = self.http()
        self.base = "/api/v1/agent-tool-remote-sources/" + self.f.query["source_id"]
        self.query = {"connection_id": self.f.query["connection_id"]}

    def http(self, *, allowed=True):
        return http_fixture.RemoteClientHttpTests.http(self, self.profiles, allowed=allowed)

    def review(self, identity=None):
        path = self.base + "/catalog-authority" + ("/" + identity if identity else "")
        response = self.client.get(path, params=self.query)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()

    def command(self, review):
        return dict(
            self.query,
            authority_requirement_id=review["authority_requirement_id"],
            expected_selection_revision=review["selection_revision"],
            expected_grant_revision=review["grant_revision"],
            idempotency_key=str(uuid4()),
        )

    def test_review_authorize_inspect_revoke_and_retry_do_not_dispatch_or_restore_authority(self):
        before = last_event_sequence(self.f.home)
        with patch("socket.getaddrinfo", side_effect=AssertionError("grant did DNS")):
            review = self.review()
            self.assertEqual(last_event_sequence(self.f.home), before)
            self.assertEqual(review["endpoint"], fixture.ENDPOINT)
            self.assertEqual(review["capability_name"], "mcp.catalog.read")
            self.assertEqual(review["risk_class"], "high")
            self.assertEqual(review["grant_status"], "missing")
            self.assertEqual(review["authentication_class"], "none")
            self.assertNotIn("authority_scope", review)
            body = self.command(review)
            granted = self.client.put(self.base + "/catalog-authority", json=body)
            self.assertEqual(granted.status_code, 200, granted.text)
            self.assertFalse(granted.json()["duplicate"])
            self.assertEqual(granted.json()["action"], "authorize")
            active = self.review(review["authority_requirement_id"])
            self.assertEqual(active["grant_status"], "active")
            revoked = self.client.request(
                "DELETE", self.base + "/catalog-authority", json=self.command(active)
            )
            self.assertEqual(revoked.status_code, 200, revoked.text)
            repeated = self.client.put(self.base + "/catalog-authority", json=body)
            self.assertEqual(repeated.status_code, 200, repeated.text)
            self.assertTrue(repeated.json()["duplicate"])
            self.assertEqual(
                self.review(review["authority_requirement_id"])["grant_status"], "revoked"
            )
            self.assertEqual(last_event_sequence(self.f.home), before + 2)
            for response in (granted, revoked, repeated):
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn(fixture.ENDPOINT, response.text)

    def test_stale_reviews_and_foreign_selectors_refuse_without_writing_another_grant(self):
        review = self.review()
        body = self.command(review)
        granted = self.client.put(self.base + "/catalog-authority", json=body)
        self.assertEqual(granted.status_code, 200, granted.text)
        before = last_event_sequence(self.f.home)
        for changes in (
            {"idempotency_key": str(uuid4())},
            {"expected_selection_revision": 2},
            {"connection_id": "conn_" + "0" * 32},
        ):
            response = self.client.put(self.base + "/catalog-authority", json=body | changes)
            self.assertEqual(response.status_code, 409, response.text)
        foreign = self.client.get(
            self.base + "/catalog-authority/" + review["authority_requirement_id"],
            params={"connection_id": "conn_" + "0" * 32},
        )
        self.assertEqual(foreign.status_code, 409, foreign.text)
        self.assertNotIn(fixture.ENDPOINT, foreign.text)
        self.assertEqual(last_event_sequence(self.f.home), before)

    def test_authority_precedes_parsing_and_grant_intent_has_closed_required_fields(self):
        denied = self.http(allowed=False)
        path = self.base + "/catalog-authority"
        for method, url in (
            ("GET", path),
            ("GET", path + "/fixture-private"),
            ("PUT", path),
            ("DELETE", path),
        ):
            with patch(http_fixture.ROUTES + ".parse_bounded_json_body") as parser:
                response = denied.request(method, url + "?private=fixture-private", content="{")
                self.assertEqual(response.status_code, 401, response.text)
                parser.assert_not_called()
        body = self.command(self.review())
        before = last_event_sequence(self.f.home)
        with patch.object(
            self.endpoint, "authorize_catalog", side_effect=AssertionError("invalid grant called")
        ):
            for changes in (
                {"command_origin": "local.cli"},
                {"risk_class": "low"},
                {"expected_grant_revision": True},
                {"expected_selection_revision": 0},
                {"authority_scope_digest": "fixture-private"},
                {"endpoint": "fixture-private"},
                {"idempotency_key": ""},
            ):
                response = self.client.put(path, json=body | changes)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertNotIn("fixture-private", response.text)
            for name in body:
                response = self.client.put(path, json={k: v for k, v in body.items() if k != name})
                self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(last_event_sequence(self.f.home), before)

    def test_unknown_grant_acknowledgement_is_fixed_metadata_without_error_contents(self):
        body = self.command(self.review())
        with patch.object(
            self.endpoint._authority,
            "authorize",
            side_effect=RemoteCatalogAuthorityOutcomeUnknown("fixture-private"),
        ):
            response = self.client.put(self.base + "/catalog-authority", json=body)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertIn("outcome is unknown", response.text)
        self.assertIn("inspect", response.text)
        self.assertNotIn("fixture-private", response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_only_proven_oauth_parent_drift_produces_reauthorization_recovery_code(self):
        for failure, expected_status, expected_detail in (
            (
                RemoteCatalogOAuthReauthorizationRequired("fixture-private"),
                409,
                "remote_oauth_reauthorization_required",
            ),
            (
                RemoteCatalogAuthorityUnavailable("fixture-private"),
                503,
                "Remote tool setup is unavailable.",
            ),
        ):
            with (
                self.subTest(failure=type(failure).__name__),
                patch.object(self.endpoint._authority, "inspect_saved", side_effect=failure),
            ):
                response = self.client.get(self.base + "/catalog-authority", params=self.query)
            self.assertEqual(response.status_code, expected_status, response.text)
            self.assertEqual(response.json(), {"detail": expected_detail})
            self.assertNotIn("fixture-private", response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")

    def test_renaming_connection_requires_explicit_client_review_without_rebinding(self):
        self.review()
        update_connection(
            storage_provider=sqlite_storage_provider(self.f.home),
            home=self.f.home,
            plugin_source_roots=self.f.roots,
            connection_id=self.f.connection.connection_id,
            display_name="Renamed connection",
            settings={"endpoint": fixture.ENDPOINT},
            secret_refs={},
            command_origin="local.cli",
        )
        self._assert_explicit_client_review_recovers()

    def test_changed_custom_source_requires_explicit_client_review_without_rebinding(self):
        declared = next(
            facet
            for owner in self.f.runtime.function_tool_contributions
            for facet in owner.remote_sources
            if facet.payload["authentication_class"] == "none"
        )
        content = {key: value for key, value in declared.payload.items() if key != "source_id"} | {
            "schema_id": CUSTOM_REMOTE_SOURCE_SCHEMA_ID
        }
        command = {
            "storage_provider": sqlite_storage_provider(self.f.home),
            "home": self.f.home,
            "plugin_source_roots": self.f.roots,
            "connection_id": self.f.connection.connection_id,
            "command_origin": "local.cli",
        }
        source = create_custom_remote_source(**command, content=content)
        query = dict(self.f.query, source_id=source.source_brane_id)
        authority = self.endpoint._authority
        save_client_selection(authority, query=query, options=authority.client_options(**query))
        self.base = "/api/v1/agent-tool-remote-sources/" + source.source_brane_id
        self.review()
        update_custom_remote_source(
            **command,
            source_brane_id=source.source_brane_id,
            expected_revision=source.revision,
            content=content | {"public_name": "Reviewed source name changed"},
        )
        self._assert_explicit_client_review_recovers()

    def _assert_explicit_client_review_recovers(self):
        before = last_event_sequence(self.f.home)
        with patch("socket.getaddrinfo", side_effect=AssertionError("review did DNS")):
            for _ in range(2):
                blocked = self.client.get(self.base + "/catalog-authority", params=self.query)
                self.assertEqual(blocked.status_code, 409, blocked.text)
                self.assertEqual(blocked.json(), {"detail": "remote_client_selection_required"})
                self.assertEqual(blocked.headers["cache-control"], "no-store")
            options = self.client.get(self.base + "/remote-client-options", params=self.query)
            self.assertEqual(options.status_code, 200, options.text)
            self.assertEqual(last_event_sequence(self.f.home), before)
            values = options.json()
            selected = self.client.put(
                self.base + "/remote-client-binding",
                json=dict(
                    self.query,
                    remote_client_options_snapshot_id=values["remote_client_options_snapshot_id"],
                    option_id=values["options"][0]["option_id"],
                    expected_revision=values["selection_revision"],
                    idempotency_key=str(uuid4()),
                ),
            )
            self.assertEqual(selected.status_code, 200, selected.text)
            self.assertEqual(last_event_sequence(self.f.home), before + 1)
            self.assertEqual(self.review()["grant_status"], "missing")
            self.assertEqual(last_event_sequence(self.f.home), before + 1)
