from __future__ import annotations

import copy
import hashlib
import unittest

from branespace.app.services.relevance.query.federation import (
    RelevanceFederationDiscoveryFailure,
    RelevanceFederationLaneOutcome,
    RelevanceFederationRoute,
    federate_relevance_lanes,
    include_relevance_discovery_failures,
)
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.domain.relevance.query_v1 import RelevanceQueryResponse
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.relevance.relevance_federation.contracts import (
    RelevanceAuthorizationListProjection,
    RelevanceAuthorizationRouteProjection,
    RelevanceFederationEndpointProjection,
    RelevanceMaintenanceAuthorizationListProjection,
    RelevanceMaintenanceAuthorizationRouteProjection,
)
from tests.contract.relevance._query_v1_test_support import _response
from tests.support.http.fakes import SimpleAuthorityVerifier as _AuthorityVerifier
from tests.support.http.fakes import StaticStatusService
from tests.support.http.local_server import LocalHttpTestCase

PATH = "/api/v1/relevance-federations/query"
AUTHORIZATIONS_PATH = "/api/v1/relevance-federations/authorizations"
GRANT_PATH = f"{AUTHORIZATIONS_PATH}/grant"
REVOKE_PATH = f"{AUTHORIZATIONS_PATH}/revoke"
MAINTENANCE_AUTHORIZATIONS_PATH = "/api/v1/relevance-federations/maintenance-authorizations"
MAINTENANCE_GRANT_PATH = f"{MAINTENANCE_AUTHORIZATIONS_PATH}/grant"
MAINTENANCE_REVOKE_PATH = f"{MAINTENANCE_AUTHORIZATIONS_PATH}/revoke"
AUTHORIZATION = {"Authorization": "Bearer relevance-test"}
FOCUS_SESSION_ID = "00000000-0000-4000-8000-000000000001"


class HttpRelevanceFederationTests(LocalHttpTestCase):
    def test_source_subset_is_bounded_unique_and_forwarded_without_expanding_authority(self):
        endpoint = _Endpoint(_projection())
        client = self.client(_route_app(endpoint))
        sources = ["ai.example.records", "ai.example.other_records"]
        response = client.post(
            PATH,
            headers=AUTHORIZATION,
            json={
                "focus_session_id": FOCUS_SESSION_ID,
                "source_plugin_ids": sources,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(endpoint.calls[-1]["source_plugin_ids"], tuple(sources))
        response = client.post(
            PATH,
            headers=AUTHORIZATION,
            json={
                "focus_session_id": FOCUS_SESSION_ID,
                "source_plugin_ids": [
                    f"example.source_{index:02d}" + "a" * 238 for index in range(64)
                ],
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        count = len(endpoint.calls)
        for invalid in (
            [],
            None,
            [sources[0], sources[0]],
            ["INVALID"],
            [f"example.source_{index}" for index in range(65)],
            "example.source",
        ):
            with self.subTest(invalid=invalid):
                response = client.post(
                    PATH,
                    headers=AUTHORIZATION,
                    json={
                        "focus_session_id": FOCUS_SESSION_ID,
                        "source_plugin_ids": invalid,
                    },
                )
                self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(len(endpoint.calls), count)

    def _projection_queries(self, initial: RelevanceFederationEndpointProjection):
        endpoint = _Endpoint(initial)
        client = self.client(_route_app(endpoint))

        def post(projection: RelevanceFederationEndpointProjection):
            endpoint._projection = projection
            endpoint.calls.clear()
            response = client.post(
                PATH,
                headers=AUTHORIZATION,
                json={"focus_session_id": FOCUS_SESSION_ID, "max_results": 4},
            )
            self.assertEqual(len(endpoint.calls), 1)
            return response

        return post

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
        projection = _projection()
        query = self._projection_queries(projection)
        for case, mutation in cases:
            with self.subTest(case=case):
                payload = copy.deepcopy(to_json_compatible(projection.payload))
                payload["routes"]["participating"][0].update(mutation)
                response = query(RelevanceFederationEndpointProjection(payload=payload))
                self.assertEqual(response.status_code, 503, response.text)

    def test_local_http_authority_precedes_body_parsing(self) -> None:
        endpoint = _Endpoint(_projection())
        response = self.client(_route_app(endpoint, allowed=False)).post(
            PATH,
            headers=AUTHORIZATION,
            content='{"private-sentinel":"raw"}',
        )

        self.assertEqual(response.status_code, 401, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("private-sentinel", response.text)
        self.assertEqual(endpoint.calls, [])


class HttpRelevanceAuthorizationTests(LocalHttpTestCase):
    def _projection_reader(self):
        endpoint = _AuthorizationEndpoint(RelevanceAuthorizationListProjection(routes=()))
        client = self.client(_route_app(endpoint))

        def inspect(projection: RelevanceAuthorizationListProjection):
            endpoint._projection = projection
            endpoint.calls.clear()
            response = client.get(
                AUTHORIZATIONS_PATH,
                headers=AUTHORIZATION,
                params={"focus_session_id": FOCUS_SESSION_ID},
            )
            self.assertEqual([operation for operation, _ in endpoint.calls], ["inspect"])
            return response

        return inspect

    def test_closed_inactive_and_unavailable_route_states_remain_presentable(self) -> None:
        inspect = self._projection_reader()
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
                response = inspect(projection)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")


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


class _Endpoint:
    def __init__(self, projection: RelevanceFederationEndpointProjection) -> None:
        self._projection = projection
        self.calls: list[dict[str, object]] = []

    def query(self, **kwargs: object) -> RelevanceFederationEndpointProjection:
        self.calls.append(kwargs)
        return self._projection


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
