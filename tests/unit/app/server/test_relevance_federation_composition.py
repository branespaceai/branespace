from __future__ import annotations

import hashlib
import unittest

from branespace.app.server.features.relevance_federation import (
    AppRelevanceFederationEndpoint,
)
from branespace.app.services.relevance.maintenance.authorization_ceremony import (
    RelevanceMaintenanceAuthorizationInspection,
)
from branespace.app.services.relevance.query.coordinator import (
    RelevanceCoordinatedLane,
    RelevanceCoordinationLaneState,
    RelevanceCoordinationResult,
)
from branespace.app.services.relevance.query.federation import (
    RelevanceFederationLaneOutcome,
    RelevanceFederationRoute,
    federate_relevance_lanes,
)
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.domain.relevance.query_v1 import (
    RelevanceQueryRequest,
    RelevanceQueryResponse,
)
from branespace.surfaces.http.features.relevance.relevance_federation.contracts import (
    RelevanceAuthorizationEndpointUnavailable,
    RelevanceFederationEndpointUnavailable,
)
from tests.contract.relevance._query_v1_test_support import (
    _authority_query_request,
    _response,
)

_SOURCE_PLUGIN_ID = "ai.branespace.crm.simple"
_AUTHORITY_ID = "ai.branespace.crm.simple/supabase"


class AppRelevanceFederationEndpointTests(unittest.TestCase):
    def test_absent_or_invalid_service_is_explicitly_unavailable(self) -> None:
        endpoint = AppRelevanceFederationEndpoint(query_service=None)
        with self.assertRaises(RelevanceFederationEndpointUnavailable):
            _query(endpoint)

        for result in (object(), RuntimeError("private provider detail")):
            with self.subTest(result=type(result).__name__):
                service = _QueryService(result)
                with self.assertRaises(RelevanceFederationEndpointUnavailable):
                    _query(AppRelevanceFederationEndpoint(query_service=service))
                self.assertEqual(len(service.calls), 1)


class AppRelevanceMaintenanceAuthorizationEndpointTests(unittest.TestCase):
    def test_missing_or_crashed_maintenance_ceremony_fails_closed(self) -> None:
        with self.assertRaises(RelevanceAuthorizationEndpointUnavailable):
            AppRelevanceFederationEndpoint(
                query_service=None,
            ).inspect_maintenance_authorizations(caller_coordinate="local-node:test")
        with self.assertRaises(RelevanceAuthorizationEndpointUnavailable) as raised:
            AppRelevanceFederationEndpoint(
                query_service=None,
                maintenance_authorization_ceremony=_MaintenanceAuthorizationCeremony(
                    RuntimeError("private-maintenance-sentinel")
                ),
            ).inspect_maintenance_authorizations(caller_coordinate="local-node:test")
        self.assertNotIn("private-maintenance-sentinel", str(raised.exception))


class _MaintenanceAuthorizationCeremony:
    def __init__(
        self,
        result: RelevanceMaintenanceAuthorizationInspection | Exception,
    ) -> None:
        self._result = result
        self.calls: list[tuple[str, dict[str, object]]] = []

    def inspect(self, **kwargs: object) -> RelevanceMaintenanceAuthorizationInspection:
        return self._call("inspect", kwargs)

    def grant(self, **kwargs: object) -> RelevanceMaintenanceAuthorizationInspection:
        return self._call("grant", kwargs)

    def revoke(self, **kwargs: object) -> RelevanceMaintenanceAuthorizationInspection:
        return self._call("revoke", kwargs)

    def _call(
        self,
        operation: str,
        kwargs: dict[str, object],
    ) -> RelevanceMaintenanceAuthorizationInspection:
        self.calls.append((operation, kwargs))
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


class _QueryService:
    def __init__(self, result: object) -> None:
        self._result = result
        self.calls: list[dict[str, object]] = []

    def query(self, **kwargs: object) -> RelevanceCoordinationResult:
        self.calls.append(kwargs)
        if isinstance(self._result, Exception):
            raise self._result
        return self._result  # type: ignore[return-value]


def _query(endpoint: AppRelevanceFederationEndpoint) -> object:
    return endpoint.query(
        focus_session_id="00000000-0000-4000-8000-000000000001",
        focus_turn_id=None,
        max_results=4,
        caller_coordinate="local-node:test",
    )


def _accepted_result() -> RelevanceCoordinationResult:
    request = RelevanceQueryRequest.from_payload(_authority_query_request(max_results=4))
    response = RelevanceQueryResponse.from_payload(_response())
    route = _route(request_route_digest=response.payload["route_digest"])
    return RelevanceCoordinationResult(
        lanes=(
            RelevanceCoordinatedLane(
                source_plugin_id=_SOURCE_PLUGIN_ID,
                authority_id=_AUTHORITY_ID,
                authority_mode_id="supabase",
                route_kind=RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER,
                state=RelevanceCoordinationLaneState.RESPONSE_ACCEPTED,
                request=request,
                response=response,
            ),
        ),
        federation=federate_relevance_lanes(
            (RelevanceFederationLaneOutcome(route=route, response=response),),
            max_results=4,
        ),
    )


def _route(
    *,
    route_kind: RelevanceRouteKind = RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER,
    request_route_digest: str | None = None,
) -> RelevanceFederationRoute:
    return RelevanceFederationRoute(
        source_plugin_id=_SOURCE_PLUGIN_ID,
        authority_id=_AUTHORITY_ID,
        authority_mode_id="supabase",
        route_kind=route_kind,
        route_coordinate_digest=_digest("coordinate"),
        request_route_digest=request_route_digest,
    )


def _digest(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("ascii")).hexdigest()


if __name__ == "__main__":
    unittest.main()
