"""HTTP review of the exact maintenance authorization scope."""

import unittest
from dataclasses import replace

from fastapi.testclient import TestClient

from tests.integration.relevance.federation.test_http import (
    AUTHORIZATION,
    FOCUS_SESSION_ID,
    MAINTENANCE_AUTHORIZATIONS_PATH,
    MAINTENANCE_GRANT_PATH,
    MAINTENANCE_REVOKE_PATH,
    _digest,
    _maintenance_authorization_projection,
    _MaintenanceAuthorizationEndpoint,
    _route_app,
)


class HttpRelevanceMaintenanceAuthorizationTests(unittest.TestCase):
    def test_scoped_inspection_rejects_ambiguous_queries_before_calling_owner(self) -> None:
        endpoint = _MaintenanceAuthorizationEndpoint(_maintenance_authorization_projection())
        client = TestClient(_route_app(endpoint))
        source = "ai.branespace.crm.simple"
        response = client.get(
            MAINTENANCE_AUTHORIZATIONS_PATH,
            headers=AUTHORIZATION,
            params={"source_plugin_id": source},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            endpoint.calls,
            [("inspect", {"caller_coordinate": "local-node:test", "source_plugin_id": source})],
        )
        for query in (
            [("source_plugin_id", source), ("source_plugin_id", source)],
            {"source_plugin_id": "INVALID"},
            {"source_plugin_id": ""},
            {"source_plugin_id": "example." + "a" * 256},
            {"source_plugin_id": source, "unexpected": "value"},
        ):
            with self.subTest(query=query):
                response = client.get(
                    MAINTENANCE_AUTHORIZATIONS_PATH, headers=AUTHORIZATION, params=query
                )
                self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(len(endpoint.calls), 1)

    def test_scoped_response_cannot_expand_to_another_source(self) -> None:
        projection = _maintenance_authorization_projection()
        route = projection.routes[0]
        projection = replace(
            projection,
            routes=(
                replace(
                    route,
                    source_plugin_id="example.other",
                    authority_id=f"example.other/{route.authority_mode_id}",
                ),
            ),
        )
        client = TestClient(_route_app(_MaintenanceAuthorizationEndpoint(projection)))
        response = client.get(
            MAINTENANCE_AUTHORIZATIONS_PATH,
            headers=AUTHORIZATION,
            params={"source_plugin_id": "ai.branespace.crm.simple"},
        )
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_focus_free_inspection_is_authenticated_closed_and_no_store(self) -> None:
        endpoint = _MaintenanceAuthorizationEndpoint(_maintenance_authorization_projection())
        client = TestClient(_route_app(endpoint))

        response = client.get(
            MAINTENANCE_AUTHORIZATIONS_PATH,
            headers=AUTHORIZATION,
        )
        denied = client.get(MAINTENANCE_AUTHORIZATIONS_PATH)

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        route = response.json()["routes"][0]
        self.assertEqual(route["authority_scope_digest"], _digest("maintenance-scope"))
        self.assertEqual(route["embedding_data_egress_class"], "external_provider")
        self.assertNotIn("authority_scope", route)
        self.assertEqual(denied.status_code, 401, denied.text)
        self.assertEqual(
            endpoint.calls,
            [("inspect", {"caller_coordinate": "local-node:test"})],
        )

    def test_grant_and_revoke_accept_only_the_exact_focus_free_coordinate(self) -> None:
        endpoint = _MaintenanceAuthorizationEndpoint(_maintenance_authorization_projection())
        client = TestClient(_route_app(endpoint))
        common = {
            "source_plugin_id": "ai.branespace.crm.simple",
            "authority_scope_digest": _digest("maintenance-scope"),
        }

        for path, confirmation_field in (
            (MAINTENANCE_GRANT_PATH, "authorize_exact_scope"),
            (MAINTENANCE_REVOKE_PATH, "revoke_exact_scope"),
        ):
            refused = client.post(
                path,
                headers=AUTHORIZATION,
                json={**common, confirmation_field: False},
            )
            accepted = client.post(
                path,
                headers=AUTHORIZATION,
                json={**common, confirmation_field: True},
            )
            widened = client.post(
                path,
                headers=AUTHORIZATION,
                json={
                    **common,
                    confirmation_field: True,
                    "focus_session_id": FOCUS_SESSION_ID,
                },
            )
            self.assertEqual(refused.status_code, 422, refused.text)
            self.assertEqual(accepted.status_code, 200, accepted.text)
            self.assertEqual(widened.status_code, 422, widened.text)

        self.assertEqual(
            endpoint.calls,
            [
                (
                    "grant",
                    {
                        **common,
                        "authorize_exact_scope": True,
                        "caller_coordinate": "local-node:test",
                    },
                ),
                (
                    "revoke",
                    {
                        **common,
                        "revoke_exact_scope": True,
                        "caller_coordinate": "local-node:test",
                    },
                ),
            ],
        )
