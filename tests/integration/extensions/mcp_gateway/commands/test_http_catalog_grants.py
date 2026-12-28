"""Authenticated HTTP grant reviews and commands use canonical currentness."""

from __future__ import annotations

import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tools import (
    AppFunctionToolPresetEndpoint,
)
from branespace.app.services.governance.connections.catalog.authority import (
    RemoteCatalogAuthorityOutcomeUnknown,
    RemoteCatalogAuthorityUnavailable,
    RemoteCatalogOAuthReauthorizationRequired,
)
from tests.integration.extensions.mcp_gateway.catalog import test_catalog_authority as fixture
from tests.support.connections.fixtures import last_event_sequence
from tests.support.substrate.home import sqlite_storage_provider

from . import test_http_client_selection as http_fixture


class RemoteCatalogGrantHttpTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.authority_fixture(self)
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
