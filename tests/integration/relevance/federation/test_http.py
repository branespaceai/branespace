from __future__ import annotations

import copy
import hashlib
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.services.relevance.query.federation import (
    RelevanceFederationDiscoveryFailure,
    RelevanceFederationLaneOutcome,
    RelevanceFederationRoute,
    federate_relevance_lanes,
    include_relevance_discovery_failures,
)
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.relevance.query_v1 import RelevanceQueryResponse
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.relevance.relevance_federation.contracts import (
    RelevanceAuthorizationEndpointConflict,
    RelevanceAuthorizationEndpointNotFound,
    RelevanceAuthorizationEndpointRejected,
    RelevanceAuthorizationEndpointUnavailable,
    RelevanceAuthorizationListProjection,
    RelevanceAuthorizationRouteProjection,
    RelevanceFederationEndpointNoEnabledRoutes,
    RelevanceFederationEndpointPermissionNeeded,
    RelevanceFederationEndpointProjection,
    RelevanceFederationEndpointUnavailable,
    RelevanceMaintenanceAuthorizationListProjection,
    RelevanceMaintenanceAuthorizationRouteProjection,
)
from branespace.surfaces.http.features.relevance.relevance_federation.routes import (
    MAX_RELEVANCE_FEDERATION_QUERY_REQUEST_BYTES,
)
from tests.contract.relevance._query_v1_test_support import _response
from tests.support.http.fakes import StaticStatusService

PATH = "/api/v1/relevance-federations/query"
AUTHORIZATIONS_PATH = "/api/v1/relevance-federations/authorizations"
GRANT_PATH = f"{AUTHORIZATIONS_PATH}/grant"
REVOKE_PATH = f"{AUTHORIZATIONS_PATH}/revoke"
MAINTENANCE_AUTHORIZATIONS_PATH = "/api/v1/relevance-federations/maintenance-authorizations"
MAINTENANCE_GRANT_PATH = f"{MAINTENANCE_AUTHORIZATIONS_PATH}/grant"
MAINTENANCE_REVOKE_PATH = f"{MAINTENANCE_AUTHORIZATIONS_PATH}/revoke"
AUTHORIZATION = {"Authorization": "Bearer relevance-test"}
FOCUS_SESSION_ID = "00000000-0000-4000-8000-000000000001"
FOCUS_TURN_ID = "00000000-0000-4000-8000-000000000002"


class HttpRelevanceFederationTests(unittest.TestCase):
    def test_source_subset_is_bounded_unique_and_forwarded_without_expanding_authority(self):
        endpoint = _Endpoint(_projection())
        client = TestClient(_route_app(endpoint))
        sources = ["ai.example.records", "ai.example.other_records"]
        response = client.post(PATH, headers=AUTHORIZATION, json={
            "focus_session_id": FOCUS_SESSION_ID, "source_plugin_ids": sources,
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(endpoint.calls[-1]["source_plugin_ids"], tuple(sources))
        response = client.post(PATH, headers=AUTHORIZATION, json={
            "focus_session_id": FOCUS_SESSION_ID,
            "source_plugin_ids": [f"example.source_{index:02d}" + "a" * 238 for index in range(64)],
        })
        self.assertEqual(response.status_code, 200, response.text)
        count = len(endpoint.calls)
        for invalid in ([], None, [sources[0], sources[0]], ["INVALID"],
                        [f"example.source_{index}" for index in range(65)], "example.source"):
            with self.subTest(invalid=invalid):
                response = client.post(PATH, headers=AUTHORIZATION, json={
                    "focus_session_id": FOCUS_SESSION_ID, "source_plugin_ids": invalid,
                })
                self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(len(endpoint.calls), count)

    def test_query_returns_closed_no_store_federation_without_merged_scores(self) -> None:
        endpoint = _Endpoint(_projection())
        response = TestClient(_route_app(endpoint)).post(
            PATH,
            headers=AUTHORIZATION,
            json={
                "focus_session_id": FOCUS_SESSION_ID,
                "focus_turn_id": FOCUS_TURN_ID,
                "max_results": 4,
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            endpoint.calls,
            [
                {
                    "focus_session_id": FOCUS_SESSION_ID,
                    "focus_turn_id": FOCUS_TURN_ID,
                    "max_results": 4,
                    "caller_coordinate": "local-node:test",
                }
            ],
        )
        body = response.json()
        self.assertEqual(body["schema_id"], "relevance.federation.v1")
        self.assertEqual(body["algorithm"]["score_policy"], "provider_scores_not_compared")
        self.assertEqual(body["results"][0]["rank"], 1)
        self.assertNotIn("score", body["results"][0])
        self.assertNotIn("score", body["results"][0]["contributions"][0])
        details = body["results"][0]["contributions"][0]["score_details"]
        for key, value in _response()["claims"][0]["score"].items():
            self.assertEqual(details[key], value)
        self.assertIsNone(details.get("metric"))

    def test_failed_routes_are_exactly_resolved_or_coordinate_free_discovery(self) -> None:
        projection = _projection(discovery_failure=True)
        client = TestClient(_route_app(_Endpoint(projection)))
        response = client.post(
            PATH,
            headers=AUTHORIZATION,
            json={"focus_session_id": FOCUS_SESSION_ID, "max_results": 4},
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["state"], "partial")
        self.assertEqual(
            response.json()["routes"]["failed"],
            [
                {
                    "source_plugin_id": "example.unresolved",
                    "failure_code": "relevance.route_unavailable",
                }
            ],
        )

        resolved = copy.deepcopy(to_json_compatible(projection.payload))
        resolved["routes"]["failed"].append(
            {
                "source_plugin_id": "example.failed",
                "authority_id": "example.failed/local",
                "authority_mode_id": "local",
                "route_kind": "host_local_projection",
                "route_coordinate_digest": _digest("failed"),
                "failure_code": "relevance.provider_unavailable",
            }
        )
        resolved_response = TestClient(
            _route_app(_Endpoint(RelevanceFederationEndpointProjection(payload=resolved)))
        ).post(
            PATH,
            headers=AUTHORIZATION,
            json={"focus_session_id": FOCUS_SESSION_ID, "max_results": 4},
        )
        self.assertEqual(resolved_response.status_code, 200, resolved_response.text)

        for invalid in (
            "partial_coordinates",
            "duplicate_source",
            "complete_with_discovery_failure",
            "aggregate_route_overflow",
            "omitted_incomplete_route",
            "mismatched_authority_coordinate",
        ):
            with self.subTest(invalid=invalid):
                payload = copy.deepcopy(to_json_compatible(projection.payload))
                if invalid == "partial_coordinates":
                    payload["routes"]["failed"][0]["authority_id"] = "example.unresolved/local"
                elif invalid == "duplicate_source":
                    payload["routes"]["failed"][0]["source_plugin_id"] = "ai.branespace.crm.simple"
                elif invalid == "aggregate_route_overflow":
                    payload["routes"]["failed"] = [
                        {
                            "source_plugin_id": f"example.unresolved_{index}",
                            "failure_code": "relevance.route_unavailable",
                        }
                        for index in range(64)
                    ]
                elif invalid == "omitted_incomplete_route":
                    payload["routes"]["failed"] = []
                    payload["routes"]["participating"][0].update(
                        {
                            "state": "degraded",
                            "coverage": "partial",
                            "freshness": "indeterminate",
                        }
                    )
                    payload["state"] = "complete"
                    payload["results"] = []
                elif invalid == "mismatched_authority_coordinate":
                    payload["routes"]["participating"][0]["authority_id"] = "example.other/local"
                else:
                    payload["state"] = "complete"
                rejected = TestClient(
                    _route_app(_Endpoint(RelevanceFederationEndpointProjection(payload=payload)))
                ).post(
                    PATH,
                    headers=AUTHORIZATION,
                    json={"focus_session_id": FOCUS_SESSION_ID, "max_results": 4},
                )
                self.assertEqual(rejected.status_code, 503, rejected.text)

    def test_surface_rejects_impossible_participating_route_facts(self) -> None:
        cases = (
            ("indexed beyond corpus", {"indexed_through_revision": 13}),
            ("incomplete complete coverage", {"indexed_through_revision": 8}),
            (
                "caught-up lagging coverage",
                {"coverage": "lagging", "freshness": "stale"},
            ),
            (
                "current partial coverage",
                {"coverage": "partial", "freshness": "current"},
            ),
            (
                "indexing with claims",
                {
                    "state": "indexing",
                    "coverage": "partial",
                    "freshness": "indeterminate",
                },
            ),
            ("unavailable complete coverage", {"state": "unavailable"}),
        )
        for case, mutation in cases:
            with self.subTest(case=case):
                payload = copy.deepcopy(to_json_compatible(_projection().payload))
                payload["routes"]["participating"][0].update(mutation)
                response = TestClient(
                    _route_app(_Endpoint(RelevanceFederationEndpointProjection(payload=payload)))
                ).post(
                    PATH,
                    headers=AUTHORIZATION,
                    json={"focus_session_id": FOCUS_SESSION_ID, "max_results": 4},
                )
                self.assertEqual(response.status_code, 503, response.text)

    def test_local_http_authority_precedes_body_parsing(self) -> None:
        endpoint = _Endpoint(_projection())
        response = TestClient(_route_app(endpoint, allowed=False)).post(
            PATH,
            headers=AUTHORIZATION,
            content='{"private-sentinel":"raw"}',
        )

        self.assertEqual(response.status_code, 401, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("private-sentinel", response.text)
        self.assertEqual(endpoint.calls, [])

    def test_request_is_bounded_and_cannot_select_routes_providers_or_grants(self) -> None:
        endpoint = _Endpoint(_projection())
        client = TestClient(_route_app(endpoint))
        for forbidden_field in ("provider_id", "route", "grant", "query"):
            with self.subTest(forbidden_field=forbidden_field):
                response = client.post(
                    PATH,
                    headers=AUTHORIZATION,
                    json={
                        "focus_session_id": FOCUS_SESSION_ID,
                        forbidden_field: "private-sentinel",
                    },
                )
                self.assertEqual(response.status_code, 422, response.text)
                self.assertNotIn("private-sentinel", response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
        duplicate = client.post(
            PATH,
            headers=AUTHORIZATION,
            content=(
                '{"focus_session_id":"'
                + FOCUS_SESSION_ID
                + '","focus_session_id":"'
                + FOCUS_SESSION_ID
                + '"}'
            ),
        )
        oversized = client.post(
            PATH,
            headers=AUTHORIZATION,
            content="{" + " " * MAX_RELEVANCE_FEDERATION_QUERY_REQUEST_BYTES,
        )

        self.assertEqual(duplicate.status_code, 400, duplicate.text)
        self.assertEqual(oversized.status_code, 413, oversized.text)
        self.assertEqual(endpoint.calls, [])

    def test_no_routes_denial_and_unavailability_are_distinct_sanitized_failures(self) -> None:
        cases = (
            (
                RelevanceFederationEndpointNoEnabledRoutes,
                409,
                "No relevance-federation routes are enabled.",
            ),
            (
                RelevanceFederationEndpointPermissionNeeded,
                403,
                "Relevance-federation query permission is needed.",
            ),
            (
                RelevanceFederationEndpointUnavailable,
                503,
                "Relevance-federation query service is unavailable.",
            ),
        )
        for error_type, status_code, detail in cases:
            with self.subTest(error_type=error_type):
                response = TestClient(_route_app(_FailingEndpoint(error_type))).post(
                    PATH,
                    headers=AUTHORIZATION,
                    json={"focus_session_id": FOCUS_SESSION_ID},
                )
                self.assertEqual(response.status_code, status_code, response.text)
                self.assertEqual(response.json(), {"detail": detail})
                self.assertEqual(response.headers["cache-control"], "no-store")

        unexpected = TestClient(_route_app(_FailingEndpoint(RuntimeError))).post(
            PATH,
            headers=AUTHORIZATION,
            json={"focus_session_id": FOCUS_SESSION_ID},
        )
        self.assertEqual(unexpected.status_code, 503, unexpected.text)
        self.assertEqual(
            unexpected.json(),
            {"detail": "Relevance-federation query service is unavailable."},
        )
        self.assertEqual(unexpected.headers["cache-control"], "no-store")

    def test_surface_rejects_a_forged_raw_score_in_federation_output(self) -> None:
        payload = copy.deepcopy(to_json_compatible(_projection().payload))
        payload["results"][0]["score"] = "0.999"
        response = TestClient(
            _route_app(_Endpoint(RelevanceFederationEndpointProjection(payload=payload)))
        ).post(
            PATH,
            headers=AUTHORIZATION,
            json={"focus_session_id": FOCUS_SESSION_ID},
        )

        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(
            response.json(),
            {"detail": "Relevance-federation query service is unavailable."},
        )
        self.assertNotIn("0.999", response.text)

    def test_surface_fails_closed_when_serialized_projection_exceeds_its_byte_bound(self) -> None:
        with patch(
            "branespace.surfaces.http.features.relevance.relevance_federation.routes."
            "MAX_RELEVANCE_FEDERATION_HTTP_RESPONSE_BYTES",
            1,
        ):
            response = TestClient(_route_app(_Endpoint(_projection()))).post(
                PATH,
                headers=AUTHORIZATION,
                json={"focus_session_id": FOCUS_SESSION_ID},
            )

        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(
            response.json(),
            {"detail": "Relevance-federation query service is unavailable."},
        )


class HttpRelevanceAuthorizationTests(unittest.TestCase):
    def test_inspection_is_authenticated_closed_and_no_store(self) -> None:
        endpoint = _AuthorizationEndpoint(_authorization_projection())
        response = TestClient(_route_app(endpoint)).get(
            AUTHORIZATIONS_PATH,
            headers=AUTHORIZATION,
            params={
                "focus_session_id": FOCUS_SESSION_ID,
                "focus_turn_id": FOCUS_TURN_ID,
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            endpoint.calls,
            [
                (
                    "inspect",
                    {
                        "focus_session_id": FOCUS_SESSION_ID,
                        "focus_turn_id": FOCUS_TURN_ID,
                        "caller_coordinate": "local-node:test",
                    },
                )
            ],
        )
        route = response.json()["routes"][0]
        self.assertEqual(route["authority_scope_digest"], _digest("authority-scope"))
        self.assertEqual(route["disclosure_class"], "query_content")
        self.assertEqual(route["data_egress_class"], "user_owned_remote")
        self.assertNotIn("authority_scope", route)
        self.assertNotIn("privacy_scope_digest", route)
        self.assertNotIn("tenant_scope_digest", route)
        self.assertNotIn("private-sentinel", response.text)

    def test_inspection_requires_exactly_one_local_authority_header(self) -> None:
        endpoint = _AuthorizationEndpoint(_authorization_projection())
        client = TestClient(_route_app(endpoint))
        missing = client.get(
            AUTHORIZATIONS_PATH,
            params={"focus_session_id": FOCUS_SESSION_ID},
        )
        duplicate = client.get(
            AUTHORIZATIONS_PATH,
            headers=(
                ("Authorization", "Bearer relevance-test"),
                ("Authorization", "Bearer second-token"),
            ),
            params={"focus_session_id": FOCUS_SESSION_ID},
        )

        for response in (missing, duplicate):
            self.assertEqual(response.status_code, 401, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(endpoint.calls, [])

    def test_closed_inactive_and_unavailable_route_states_remain_presentable(self) -> None:
        absent_facts = {
            "authority_id": None,
            "authority_mode_id": None,
            "route_kind": None,
            "reason_code": None,
            "authority_scope_digest": None,
            "disclosure_class": None,
            "destination_id": None,
            "data_egress_class": None,
        }
        cases = (
            {**_authorization_route_values(), **absent_facts, "state": "not_declared"},
            {
                **_authorization_route_values(),
                "route_kind": "not_participating",
                "state": "not_participating",
                "reason_code": None,
                "authority_scope_digest": None,
                "disclosure_class": None,
                "destination_id": None,
                "data_egress_class": None,
            },
            {
                **_authorization_route_values(),
                **absent_facts,
                "state": "unavailable",
                "reason_code": "relevance.route_unavailable",
            },
            {
                **_authorization_route_values(),
                "state": "unavailable",
                "reason_code": "relevance.grant_store_unavailable",
            },
        )

        for values in cases:
            with self.subTest(state=values["state"], reason=values["reason_code"]):
                projection = RelevanceAuthorizationListProjection(
                    routes=(RelevanceAuthorizationRouteProjection(**values),)
                )
                response = TestClient(_route_app(_AuthorizationEndpoint(projection))).get(
                    AUTHORIZATIONS_PATH,
                    headers=AUTHORIZATION,
                    params={"focus_session_id": FOCUS_SESSION_ID},
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")

    def test_grant_and_revoke_require_literal_true_and_forward_only_exact_coordinates(
        self,
    ) -> None:
        projection = _authorization_projection()
        endpoint = _AuthorizationEndpoint(projection)
        client = TestClient(_route_app(endpoint))
        common = {
            "focus_session_id": FOCUS_SESSION_ID,
            "focus_turn_id": FOCUS_TURN_ID,
            "source_plugin_id": "ai.branespace.crm.simple",
            "authority_scope_digest": _digest("authority-scope"),
        }

        for path, confirmation_field in (
            (GRANT_PATH, "authorize_exact_scope"),
            (REVOKE_PATH, "revoke_exact_scope"),
        ):
            invalid_cases = (
                ("omitted", False, None),
                ("null", True, None),
                ("false", True, False),
                ("integer", True, 1),
                ("float", True, 1.0),
                ("string", True, "true"),
            )
            for label, include, invalid in invalid_cases:
                with self.subTest(path=path, invalid=label):
                    request = dict(common)
                    if include:
                        request[confirmation_field] = invalid
                    response = client.post(path, headers=AUTHORIZATION, json=request)
                    self.assertEqual(response.status_code, 422, response.text)
                    self.assertEqual(response.headers["cache-control"], "no-store")

            accepted = {**common, confirmation_field: True}
            response = client.post(path, headers=AUTHORIZATION, json=accepted)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")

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

    def test_mutation_body_cannot_supply_or_widen_authority_scope(self) -> None:
        endpoint = _AuthorizationEndpoint(_authorization_projection())
        client = TestClient(_route_app(endpoint))
        base = {
            "focus_session_id": FOCUS_SESSION_ID,
            "source_plugin_id": "ai.branespace.crm.simple",
            "authority_scope_digest": _digest("authority-scope"),
            "authorize_exact_scope": True,
        }
        forbidden_values = {
            "authority_scope": {"private-sentinel": "widened"},
            "privacy_scope_digest": _digest("forged-privacy"),
            "tenant_scope_digest": _digest("forged-tenant"),
            "destination_id": "attacker.destination",
            "data_egress_class": "unrestricted",
            "caller_coordinate": "attacker:authority",
        }

        for field, value in forbidden_values.items():
            with self.subTest(field=field):
                response = client.post(
                    GRANT_PATH,
                    headers=AUTHORIZATION,
                    json={**base, field: value},
                )
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("private-sentinel", response.text)

        self.assertEqual(endpoint.calls, [])

    def test_mutation_auth_precedes_bounded_duplicate_safe_body_parsing(self) -> None:
        endpoint = _AuthorizationEndpoint(_authorization_projection())
        denied = TestClient(_route_app(endpoint, allowed=False)).post(
            GRANT_PATH,
            headers=AUTHORIZATION,
            content='{"private-sentinel":"raw"}',
        )
        self.assertEqual(denied.status_code, 401, denied.text)
        self.assertEqual(denied.headers["cache-control"], "no-store")
        self.assertNotIn("private-sentinel", denied.text)

        client = TestClient(_route_app(endpoint))
        digest = _digest("authority-scope")
        duplicate = client.post(
            GRANT_PATH,
            headers=AUTHORIZATION,
            content=(
                '{"focus_session_id":"'
                + FOCUS_SESSION_ID
                + '","source_plugin_id":"ai.branespace.crm.simple",'
                + '"authority_scope_digest":"'
                + digest
                + '","authority_scope_digest":"'
                + digest
                + '","authorize_exact_scope":true}'
            ),
        )
        oversized = client.post(
            GRANT_PATH,
            headers=AUTHORIZATION,
            content="{" + " " * 3_000,
        )

        self.assertEqual(duplicate.status_code, 400, duplicate.text)
        self.assertEqual(duplicate.headers["cache-control"], "no-store")
        self.assertEqual(oversized.status_code, 413, oversized.text)
        self.assertEqual(oversized.headers["cache-control"], "no-store")
        self.assertEqual(endpoint.calls, [])

    def test_authorization_failures_have_distinct_sanitized_http_mappings(self) -> None:
        cases = (
            (
                RelevanceAuthorizationEndpointNotFound,
                404,
                "Relevance source was not found.",
            ),
            (
                RelevanceAuthorizationEndpointRejected,
                422,
                "Relevance authorization command was rejected.",
            ),
            (
                RelevanceAuthorizationEndpointConflict,
                409,
                "Relevance authorization scope is no longer current.",
            ),
            (
                RelevanceAuthorizationEndpointUnavailable,
                503,
                "Relevance authorization service is unavailable.",
            ),
        )
        request = {
            "focus_session_id": FOCUS_SESSION_ID,
            "source_plugin_id": "ai.branespace.crm.simple",
            "authority_scope_digest": _digest("authority-scope"),
            "authorize_exact_scope": True,
        }

        for error_type, status, detail in cases:
            with self.subTest(error_type=error_type):
                endpoint = _FailingAuthorizationEndpoint(error_type("private-sentinel"))
                response = TestClient(_route_app(endpoint)).post(
                    GRANT_PATH,
                    headers=AUTHORIZATION,
                    json=request,
                )
                self.assertEqual(response.status_code, status, response.text)
                self.assertEqual(response.json(), {"detail": detail})
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("private-sentinel", response.text)

        unexpected = TestClient(
            _route_app(_FailingAuthorizationEndpoint(RuntimeError("private-sentinel")))
        ).post(
            GRANT_PATH,
            headers=AUTHORIZATION,
            json=request,
        )
        self.assertEqual(unexpected.status_code, 503, unexpected.text)
        self.assertEqual(
            unexpected.json(),
            {"detail": "Relevance authorization service is unavailable."},
        )
        self.assertEqual(unexpected.headers["cache-control"], "no-store")
        self.assertNotIn("private-sentinel", unexpected.text)

    def test_invalid_or_oversized_authorization_projection_fails_closed(self) -> None:
        for invalid_values in (
            {
                **_authorization_route_values(),
                "disclosure_class": "private-sentinel",
            },
            {
                **_authorization_route_values(),
                "data_egress_class": "private-sentinel",
            },
            {
                **_authorization_route_values(),
                "authority_scope_digest": None,
            },
            {
                **_authorization_route_values(),
                "authority_id": "ai.branespace.erp.simple/supabase",
            },
            {
                **_authorization_route_values(),
                "authority_id": None,
                "authority_mode_id": None,
                "route_kind": None,
                "state": "unavailable",
                "reason_code": "relevance.route_unavailable",
            },
        ):
            with self.subTest(invalid_values=invalid_values):
                invalid = RelevanceAuthorizationListProjection(
                    routes=(RelevanceAuthorizationRouteProjection(**invalid_values),)
                )
                invalid_response = TestClient(_route_app(_AuthorizationEndpoint(invalid))).get(
                    AUTHORIZATIONS_PATH,
                    headers=AUTHORIZATION,
                    params={"focus_session_id": FOCUS_SESSION_ID},
                )
                self.assertEqual(invalid_response.status_code, 503, invalid_response.text)
                self.assertEqual(invalid_response.headers["cache-control"], "no-store")
                self.assertNotIn("private-sentinel", invalid_response.text)

        duplicate_route = RelevanceAuthorizationRouteProjection(**_authorization_route_values())
        duplicate_response = TestClient(
            _route_app(
                _AuthorizationEndpoint(
                    RelevanceAuthorizationListProjection(routes=(duplicate_route, duplicate_route))
                )
            )
        ).get(
            AUTHORIZATIONS_PATH,
            headers=AUTHORIZATION,
            params={"focus_session_id": FOCUS_SESSION_ID},
        )
        self.assertEqual(duplicate_response.status_code, 503, duplicate_response.text)
        self.assertEqual(duplicate_response.headers["cache-control"], "no-store")

        with patch(
            "branespace.surfaces.http.features.relevance.relevance_federation.routes."
            "MAX_RELEVANCE_FEDERATION_HTTP_RESPONSE_BYTES",
            1,
        ):
            oversized_response = TestClient(
                _route_app(_AuthorizationEndpoint(_authorization_projection()))
            ).get(
                AUTHORIZATIONS_PATH,
                headers=AUTHORIZATION,
                params={"focus_session_id": FOCUS_SESSION_ID},
            )
        self.assertEqual(oversized_response.status_code, 503, oversized_response.text)
        self.assertEqual(oversized_response.headers["cache-control"], "no-store")


class HttpRelevanceMaintenanceAuthorizationTests(unittest.TestCase):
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


def _projection(
    *,
    discovery_failure: bool = False,
) -> RelevanceFederationEndpointProjection:
    response = RelevanceQueryResponse.from_payload(_response())
    route = RelevanceFederationRoute(
        source_plugin_id="ai.branespace.crm.simple",
        authority_id="ai.branespace.crm.simple/supabase",
        authority_mode_id="supabase",
        route_kind=RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER,
        route_coordinate_digest=_digest("coordinate"),
        request_route_digest=response.payload["route_digest"],
    )
    federation = federate_relevance_lanes(
        (RelevanceFederationLaneOutcome(route=route, response=response),),
        max_results=4,
    )
    if discovery_failure:
        federation = include_relevance_discovery_failures(
            federation,
            (
                RelevanceFederationDiscoveryFailure(
                    source_plugin_id="example.unresolved",
                    failure_code="relevance.route_unavailable",
                ),
            ),
        )
    return RelevanceFederationEndpointProjection(payload=federation.payload)


def _route_app(endpoint: object, *, allowed: bool = True) -> object:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=_AuthorityVerifier(allowed),
            relevance_federation_endpoint=endpoint,
        )
    )


class _AuthorityVerifier:
    def __init__(self, allowed: bool) -> None:
        self._allowed = allowed

    def verify(
        self,
        *,
        authorization_header: str | None,
    ) -> LocalHttpCommandAuthorityDecision:
        return LocalHttpCommandAuthorityDecision(
            allowed=self._allowed,
            reason="allowed" if self._allowed else "authority rejected",
            authority_scope="local-node:test" if self._allowed else None,
        )


class _Endpoint:
    def __init__(self, projection: RelevanceFederationEndpointProjection) -> None:
        self._projection = projection
        self.calls: list[dict[str, object]] = []

    def query(self, **kwargs: object) -> RelevanceFederationEndpointProjection:
        self.calls.append(kwargs)
        return self._projection


class _FailingEndpoint:
    def __init__(self, error_type: type[Exception]) -> None:
        self._error_type = error_type

    def query(self, **_: object) -> RelevanceFederationEndpointProjection:
        raise self._error_type


class _AuthorizationEndpoint:
    def __init__(self, projection: RelevanceAuthorizationListProjection) -> None:
        self._projection = projection
        self.calls: list[tuple[str, dict[str, object]]] = []

    def inspect_authorizations(self, **kwargs: object) -> RelevanceAuthorizationListProjection:
        self.calls.append(("inspect", kwargs))
        return self._projection

    def grant_authorization(self, **kwargs: object) -> RelevanceAuthorizationListProjection:
        self.calls.append(("grant", kwargs))
        return self._projection

    def revoke_authorization(self, **kwargs: object) -> RelevanceAuthorizationListProjection:
        self.calls.append(("revoke", kwargs))
        return self._projection


class _FailingAuthorizationEndpoint:
    def __init__(self, error: Exception) -> None:
        self._error = error

    def grant_authorization(self, **_: object) -> RelevanceAuthorizationListProjection:
        raise self._error


class _MaintenanceAuthorizationEndpoint:
    def __init__(
        self,
        projection: RelevanceMaintenanceAuthorizationListProjection,
    ) -> None:
        self._projection = projection
        self.calls: list[tuple[str, dict[str, object]]] = []

    def inspect_maintenance_authorizations(
        self,
        **kwargs: object,
    ) -> RelevanceMaintenanceAuthorizationListProjection:
        self.calls.append(("inspect", kwargs))
        return self._projection

    def grant_maintenance_authorization(
        self,
        **kwargs: object,
    ) -> RelevanceMaintenanceAuthorizationListProjection:
        self.calls.append(("grant", kwargs))
        return self._projection

    def revoke_maintenance_authorization(
        self,
        **kwargs: object,
    ) -> RelevanceMaintenanceAuthorizationListProjection:
        self.calls.append(("revoke", kwargs))
        return self._projection


def _authorization_projection() -> RelevanceAuthorizationListProjection:
    return RelevanceAuthorizationListProjection(
        routes=(RelevanceAuthorizationRouteProjection(**_authorization_route_values()),)
    )


def _authorization_route_values() -> dict[str, str | None]:
    return {
        "source_plugin_id": "ai.branespace.crm.simple",
        "authority_id": "ai.branespace.crm.simple/supabase",
        "authority_mode_id": "supabase",
        "route_kind": "authority_local_provider",
        "state": "permission_needed",
        "reason_code": None,
        "authority_scope_digest": _digest("authority-scope"),
        "disclosure_class": "query_content",
        "destination_id": "ai.branespace.crm.simple.relevance",
        "data_egress_class": "user_owned_remote",
    }


def _maintenance_authorization_projection() -> RelevanceMaintenanceAuthorizationListProjection:
    return RelevanceMaintenanceAuthorizationListProjection(
        routes=(
            RelevanceMaintenanceAuthorizationRouteProjection(
                source_plugin_id="ai.branespace.crm.simple",
                state="permission_needed",
                reason_code=None,
                authority_id="ai.branespace.crm.simple/core_local",
                authority_mode_id="core_local",
                authority_scope_digest=_digest("maintenance-scope"),
                destination_id="ai.branespace.relevance.local_vector.query",
                data_egress_class="local_process",
                embedding_recipient_id="ai.branespace.models.openai",
                embedding_data_egress_class="external_provider",
                embedding_target_digest=_digest("embedding-target"),
                embedding_binding_digest=_digest("embedding-binding"),
            ),
        )
    )


def _digest(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("ascii")).hexdigest()


if __name__ == "__main__":
    unittest.main()
