"""Expired catalog reviews are recoverable without weakening uncertain effects."""

from __future__ import annotations

import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tools import (
    AppFunctionToolPresetEndpoint,
)
from branespace.app.services.governance.authorizations.lifecycle import refresh
from branespace.app.services.governance.connections.catalog.authority import (
    RemoteCatalogAuthorityOutcomeUnknown,
)
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscoveryOutcomeUnknown,
)
from tests.integration.extensions.authorization.catalog import test_oauth_mcp as oauth_fixture
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.mcp_gateway import fault_server, reply, tool
from tests.support.substrate.home import sqlite_storage_provider

from . import test_http_catalog_grants as grant_fixture
from . import test_http_client_selection as http_fixture


class CatalogReviewExpiryHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        grant_fixture.RemoteCatalogGrantHttpTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        grant_fixture.RemoteCatalogGrantHttpTests.tearDownClass()

    def test_expired_review_conflicts_before_any_catalog_or_network_effect(self):
        f = grant_fixture.RemoteCatalogGrantHttpTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        with patch("socket.getaddrinfo", side_effect=AssertionError("setup did DNS")):
            granted = f.client.put(f.base + "/catalog-authority", json=f.command(f.review()))
            self.assertEqual(granted.status_code, 200, granted.text)
            review = f.review()
        command = f.command(review)
        before = last_event_sequence(f.f.home)
        authority = f.endpoint._authority
        deadline = authority._requirements[review["authority_requirement_id"]].deadline
        with (
            patch.object(authority, "_clock", return_value=deadline),
            patch(
                "socket.getaddrinfo", side_effect=AssertionError("expired review did DNS")
            ) as dns,
            patch.object(
                f.endpoint.catalog,
                "_write",
                side_effect=AssertionError("expired review wrote a catalog operation"),
            ) as write,
            patch.object(
                refresh,
                "refresh_oauth_authorization",
                side_effect=AssertionError("expired review refreshed OAuth"),
            ) as oauth_refresh,
        ):
            refused = f.client.post(f.base + "/catalog-operations", json=command)
            latest = f.client.get(f.base + "/catalog-operations", params=f.query)
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(
            refused.json(),
            {"detail": "Remote tool settings changed; inspect the current choice and grant."},
        )
        self.assertEqual(refused.headers["cache-control"], "no-store")
        self.assertEqual(latest.status_code, 200, latest.text)
        self.assertIsNone(latest.json()["operation"])
        self.assertEqual(last_event_sequence(f.f.home), before)
        dns.assert_not_called()
        write.assert_not_called()
        oauth_refresh.assert_not_called()

    def test_initial_gate_keeps_unknown_distinct_from_safe_rejection(self):
        f = grant_fixture.RemoteCatalogGrantHttpTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        with patch("socket.getaddrinfo", side_effect=AssertionError("setup did DNS")):
            granted = f.client.put(f.base + "/catalog-authority", json=f.command(f.review()))
            self.assertEqual(granted.status_code, 200, granted.text)
            command = f.command(f.review())
        before = last_event_sequence(f.f.home)
        for failure, status, detail in (
            (
                RuntimeError("fixture-private-gate-failure"),
                409,
                "Remote tool settings changed; inspect the current choice and grant.",
            ),
            (
                RemoteCatalogDiscoveryOutcomeUnknown("fixture-private-unknown"),
                503,
                "Remote tool command outcome is unknown; inspect its source, operation, "
                "saved choice or grant before continuing.",
            ),
            (
                RemoteCatalogAuthorityOutcomeUnknown("fixture-private-authority-unknown"),
                503,
                "Remote tool setup is unavailable.",
            ),
        ):
            with (
                self.subTest(failure=type(failure).__name__),
                patch.object(f.endpoint._authority, "_require_current", side_effect=failure),
                patch(
                    "socket.getaddrinfo", side_effect=AssertionError("gate failure did DNS")
                ) as dns,
                patch.object(
                    f.endpoint.catalog,
                    "_write",
                    side_effect=AssertionError("gate failure wrote a catalog operation"),
                ) as write,
                patch.object(
                    refresh,
                    "refresh_oauth_authorization",
                    side_effect=AssertionError("gate failure refreshed OAuth"),
                ) as oauth_refresh,
            ):
                refused = f.client.post(f.base + "/catalog-operations", json=command)
                latest = f.client.get(f.base + "/catalog-operations", params=f.query)
                self.assertEqual(refused.status_code, status, refused.text)
                self.assertEqual(refused.json(), {"detail": detail})
                self.assertNotIn("fixture-private", refused.text)
                self.assertEqual(latest.status_code, 200, latest.text)
                self.assertIsNone(latest.json()["operation"])
                self.assertEqual(last_event_sequence(f.f.home), before)
                dns.assert_not_called()
                write.assert_not_called()
                oauth_refresh.assert_not_called()


class CatalogOAuthFailureHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        oauth_fixture.OAuthMcpCatalogTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        oauth_fixture.OAuthMcpCatalogTests.doClassCleanups()

    def _refresh_handoff(self, *, expire_review=False, response=None, continue_review=False):
        f = oauth_fixture.OAuthMcpCatalogTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.setup_catalog(expires_in=110, allow_refresh=True)
        profiles = AppFunctionToolPresetEndpoint(
            storage_provider=sqlite_storage_provider(f.home),
            app_home=f.home,
            plugin_source_roots=f.roots,
            mounted_runtime=f.commands._mounted,
        )
        self.addCleanup(profiles.close)
        endpoint = profiles.remote_tools
        endpoint.catalog._vault = f.vault
        client = http_fixture.RemoteClientHttpTests.http(self, profiles)
        base = "/api/v1/agent-tool-remote-sources/" + f.exchange_source.source_brane_id
        query = {"connection_id": f.connection.connection_id}
        review_response = client.get(base + "/catalog-authority", params=query)
        self.assertEqual(review_response.status_code, 200, review_response.text)
        review = review_response.json()
        command = dict(
            query,
            authority_requirement_id=review["authority_requirement_id"],
            expected_selection_revision=review["selection_revision"],
            expected_grant_revision=review["grant_revision"],
            idempotency_key=str(uuid4()),
        )
        original_refresh = refresh.refresh_oauth_authorization
        completed = []
        clock = endpoint._authority._clock
        deadline = endpoint._authority._requirements[review["authority_requirement_id"]].deadline

        def after_refresh(**values):
            result = original_refresh(**values)
            completed.append(result.lifecycle.state)
            return result

        def observed_clock():
            return deadline if expire_review and completed else clock()

        with (
            f.network(
                (
                    response
                    if response is not None
                    else {
                        "access_token": "handoff.rotated.private.fixture",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
            patch.object(refresh, "refresh_oauth_authorization", side_effect=after_refresh),
            patch.object(endpoint._authority, "_clock", side_effect=observed_clock),
            patch.object(endpoint._authority._options, "_clock", side_effect=observed_clock),
            fault_server(
                f.http, lambda body, _: reply(body, {"tools": [tool("echo")]})
            ) as requests,
        ):
            result = client.post(base + "/catalog-operations", json=command)
            if continue_review:
                self.assertEqual(result.status_code, 409, result.text)
                renewed = client.get(base + "/catalog-authority", params=query)
                self.assertEqual(renewed.status_code, 200, renewed.text)
                current = renewed.json()
                self.assertEqual(current["grant_revision"], review["grant_revision"])
                self.assertEqual(current["selection_revision"], review["selection_revision"])
                self.assertNotEqual(
                    current["authority_requirement_id"], review["authority_requirement_id"]
                )
                f.continuation = client.post(
                    base + "/catalog-operations",
                    json=command
                    | {
                        "authority_requirement_id": current["authority_requirement_id"],
                        "idempotency_key": str(uuid4()),
                    },
                )
        latest = client.get(base + "/catalog-operations", params=query)
        self.assertEqual(latest.status_code, 200, latest.text)
        self.assertEqual(len(f.sockets), 1)
        self.assertNotIn("private.fixture", result.text)
        self.assertEqual(result.headers["cache-control"], "no-store")
        return result, latest.json()["operation"], completed, len(requests), f

    def test_real_oauth_refresh_then_fresh_review_reaches_catalog_once(self):
        result, latest, completed, calls, f = self._refresh_handoff()
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(latest["status"], "observed")
        self.assertEqual(completed, ["ready"])
        self.assertEqual(calls, 1)
        self.assertEqual(f.inspect().binding, f.authorization.binding)

    def test_real_successful_refresh_then_expired_review_is_known_catalog_conflict(self):
        result, latest, completed, calls, f = self._refresh_handoff(expire_review=True)
        self.assertEqual(completed, ["ready"])
        self.assertEqual(f.inspect().pointer["bundle_revision"], 2)
        self.assertEqual(f.inspect().binding, f.authorization.binding)
        self.assertIsNone(latest)
        self.assertEqual(calls, 0)
        self.assertEqual(result.status_code, 409, result.text)
        self.assertEqual(result.json(), {"detail": "remote_catalog_review_expired_after_refresh"})

    def test_real_uncertain_refresh_remains_unknown_without_catalog_dispatch(self):
        result, latest, completed, calls, f = self._refresh_handoff(response={})
        self.assertEqual(completed, ["outcome_unknown"])
        self.assertTrue(f.inspect().lease.unresolved)
        self.assertIsNone(latest)
        self.assertEqual(calls, 0)
        self.assertEqual(result.status_code, 503, result.text)
        self.assertEqual(result.json(), {"detail": "remote_catalog_oauth_recovery_required"})

    def test_new_review_after_confirmed_renewal_completes_first_catalog_without_refresh_replay(
        self,
    ):
        _, latest, completed, calls, f = self._refresh_handoff(
            expire_review=True, continue_review=True
        )
        self.assertEqual(f.continuation.status_code, 200, f.continuation.text)
        self.assertEqual(latest["status"], "observed")
        self.assertEqual(completed, ["ready"])
        self.assertEqual(calls, 1)
        self.assertEqual(f.inspect().pointer["bundle_revision"], 2)

    def test_real_scope_change_requires_reauthorization_without_catalog_dispatch(self):
        result, latest, completed, calls, f = self._refresh_handoff(
            response={
                "access_token": "handoff.reduced.private.fixture",
                "token_type": "Bearer",
                "expires_in": 3600,
                "scope": "",
            }
        )
        self.assertEqual(completed, ["action_required"])
        self.assertEqual(f.inspect().pointer, f.authorization.pointer)
        self.assertIsNone(latest)
        self.assertEqual(calls, 0)
        self.assertEqual(result.status_code, 409, result.text)
        self.assertEqual(result.json(), {"detail": "remote_oauth_reauthorization_required"})

    def test_real_short_renewal_is_known_unready_without_catalog_dispatch(self):
        result, latest, completed, calls, _ = self._refresh_handoff(
            response={
                "access_token": "handoff.short.private.fixture",
                "token_type": "Bearer",
                "expires_in": 110,
            }
        )
        self.assertEqual(completed, ["ready"])
        self.assertIsNone(latest)
        self.assertEqual(calls, 0)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(
            (result.json()["status"], result.json()["dispatch_status"]),
            ("unavailable", "not_started"),
        )

    def test_oauth_refresh_failure_before_catalog_reservation_remains_unavailable(self):
        self._failed_refresh_before_catalog_reservation(
            refresh.OAuthRefreshUnavailable, "Remote tool setup is unavailable."
        )

    def test_unknown_refresh_reports_oauth_recovery_without_catalog_reservation(self):
        self._failed_refresh_before_catalog_reservation(
            refresh.OAuthRefreshOutcomeUnknown, "remote_catalog_oauth_recovery_required"
        )

    def _failed_refresh_before_catalog_reservation(self, failure_type, detail):
        f = oauth_fixture.OAuthMcpCatalogTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        # The fixture uses synthetic token responses and an in-memory vault.
        # A short credential enters the actual proactive refresh gate.
        f.setup_catalog(expires_in=110, allow_refresh=True)
        profiles = AppFunctionToolPresetEndpoint(
            storage_provider=sqlite_storage_provider(f.home),
            app_home=f.home,
            plugin_source_roots=f.roots,
            mounted_runtime=f.commands._mounted,
        )
        self.addCleanup(profiles.close)
        client = http_fixture.RemoteClientHttpTests.http(self, profiles)
        base = "/api/v1/agent-tool-remote-sources/" + f.exchange_source.source_brane_id
        query = {"connection_id": f.connection.connection_id}
        with patch("socket.getaddrinfo", side_effect=AssertionError("review did DNS")):
            reviewed = client.get(base + "/catalog-authority", params=query)
        self.assertEqual(reviewed.status_code, 200, reviewed.text)
        review = reviewed.json()
        command = dict(
            query,
            authority_requirement_id=review["authority_requirement_id"],
            expected_selection_revision=review["selection_revision"],
            expected_grant_revision=review["grant_revision"],
            idempotency_key=str(uuid4()),
        )
        before = last_event_sequence(f.home)
        authority = profiles.remote_tools._authority
        require_current = authority._require_current
        maintenance_reads = []

        def read_current(requirement, **values):
            if not values.get("maintenance"):
                return require_current(requirement, **values)
            with patch.object(
                refresh,
                "refresh_oauth_authorization",
                side_effect=AssertionError("initial currentness read refreshed OAuth"),
            ) as read_refresh:
                result = require_current(requirement, **values)
            read_refresh.assert_not_called()
            maintenance_reads.append(requirement.identity)
            return result

        with (
            patch.object(authority, "_require_current", side_effect=read_current),
            patch.object(
                refresh, "refresh_oauth_authorization", side_effect=failure_type
            ) as oauth_refresh,
            patch(
                "socket.getaddrinfo", side_effect=AssertionError("failed refresh did DNS")
            ) as dns,
            patch.object(
                profiles.remote_tools.catalog,
                "_write",
                side_effect=AssertionError("failed refresh reserved a catalog operation"),
            ) as write,
        ):
            refused = client.post(base + "/catalog-operations", json=command)
            latest = client.get(base + "/catalog-operations", params=query)
        self.assertEqual(refused.status_code, 503, refused.text)
        self.assertEqual(refused.json(), {"detail": detail})
        self.assertEqual(refused.headers["cache-control"], "no-store")
        self.assertEqual(latest.status_code, 200, latest.text)
        self.assertIsNone(latest.json()["operation"])
        self.assertEqual(last_event_sequence(f.home), before)
        self.assertEqual(maintenance_reads, [command["authority_requirement_id"]])
        oauth_refresh.assert_called_once()
        self.assertEqual(oauth_refresh.call_args.kwargs["connection_id"], query["connection_id"])
        dns.assert_not_called()
        write.assert_not_called()
