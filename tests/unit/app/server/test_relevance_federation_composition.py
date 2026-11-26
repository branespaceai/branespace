from __future__ import annotations

import hashlib
import unittest
from dataclasses import replace

from branespace.app.server.features.relevance_federation import (
    AppRelevanceFederationEndpoint,
)
from branespace.app.services.relevance.maintenance.authorization_ceremony import (
    RelevanceMaintenanceAuthorizationInspection,
    RelevanceMaintenanceAuthorizationRouteInspection,
    RelevanceMaintenanceAuthorizationState,
)
from branespace.app.services.relevance.query.authorization import (
    RelevanceAuthorizationCeremonyConflict,
    RelevanceAuthorizationCeremonyNotFound,
    RelevanceAuthorizationCeremonyRejected,
    RelevanceAuthorizationCeremonyUnavailable,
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
from branespace.app.services.relevance.query.preparation import (
    RelevanceAuthorizationInspection,
    RelevanceAuthorizationRouteInspection,
    RelevanceAuthorizationRouteState,
)
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.domain.relevance.query_v1 import (
    RelevanceQueryAuthorityScope,
    RelevanceQueryRequest,
    RelevanceQueryResponse,
)
from branespace.surfaces.http.features.relevance.relevance_federation.contracts import (
    RelevanceAuthorizationEndpointConflict,
    RelevanceAuthorizationEndpointNotFound,
    RelevanceAuthorizationEndpointRejected,
    RelevanceAuthorizationEndpointUnavailable,
    RelevanceFederationEndpointNoEnabledRoutes,
    RelevanceFederationEndpointPermissionNeeded,
    RelevanceFederationEndpointUnavailable,
)
from branespace.surfaces.http.features.relevance.relevance_federation.schemas import (
    RelevanceFederationResponse,
)
from tests.contract.relevance._query_v1_test_support import (
    _authority_query_request,
    _response,
)
from tests.unit.relevance.test_host_projection_maintenance_authority import (
    _scope as _maintenance_scope,
)

_SOURCE_PLUGIN_ID = "ai.branespace.crm.simple"
_AUTHORITY_ID = "ai.branespace.crm.simple/supabase"


class AppRelevanceFederationEndpointTests(unittest.TestCase):
    def test_explicit_source_subset_reaches_existing_query_admission(self) -> None:
        service = _QueryService(_accepted_result())
        endpoint = AppRelevanceFederationEndpoint(query_service=service)
        endpoint.query(
            focus_session_id="00000000-0000-4000-8000-000000000001",
            focus_turn_id=None,
            max_results=4,
            caller_coordinate="local-node:test",
            source_plugin_ids=(_SOURCE_PLUGIN_ID,),
        )
        self.assertEqual(service.calls[0]["source_plugin_ids"], (_SOURCE_PLUGIN_ID,))

    def test_injected_query_service_is_called_once_and_returns_coordinator_federation(self) -> None:
        coordinated = _accepted_result()
        service = _QueryService(coordinated)
        endpoint = AppRelevanceFederationEndpoint(query_service=service)

        projection = endpoint.query(
            focus_session_id="00000000-0000-4000-8000-000000000001",
            focus_turn_id="00000000-0000-4000-8000-000000000002",
            max_results=4,
            caller_coordinate="local-node:test",
        )

        self.assertEqual(projection.payload, coordinated.federation.payload)
        self.assertEqual(len(service.calls), 1)
        self.assertEqual(service.calls[0]["max_results"], 4)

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

    def test_empty_and_nonparticipating_route_sets_are_not_successful_empty_results(self) -> None:
        empty = RelevanceCoordinationResult(
            lanes=(),
            federation=federate_relevance_lanes((), max_results=4),
        )
        nonparticipating_route = _route(route_kind=RelevanceRouteKind.NOT_PARTICIPATING)
        nonparticipating = RelevanceCoordinationResult(
            lanes=(
                RelevanceCoordinatedLane(
                    source_plugin_id=_SOURCE_PLUGIN_ID,
                    authority_id=_AUTHORITY_ID,
                    authority_mode_id="supabase",
                    route_kind=RelevanceRouteKind.NOT_PARTICIPATING,
                    state=RelevanceCoordinationLaneState.NOT_PARTICIPATING,
                ),
            ),
            federation=federate_relevance_lanes(
                (RelevanceFederationLaneOutcome(route=nonparticipating_route),),
                max_results=4,
            ),
        )
        for result in (empty, nonparticipating):
            with (
                self.subTest(lanes=len(result.lanes)),
                self.assertRaises(RelevanceFederationEndpointNoEnabledRoutes),
            ):
                _query(AppRelevanceFederationEndpoint(query_service=_QueryService(result)))

    def test_all_enabled_routes_denied_is_distinct_from_provider_unavailability(self) -> None:
        denied = _failed_result(
            state=RelevanceCoordinationLaneState.PREPARATION_UNAVAILABLE,
            reason_code="relevance.scoped_grant_unavailable",
        )
        unavailable = _failed_result(
            state=RelevanceCoordinationLaneState.INVOCATION_FAILED,
            reason_code="relevance.invocation.provider_unavailable",
        )

        with self.assertRaises(RelevanceFederationEndpointPermissionNeeded):
            _query(AppRelevanceFederationEndpoint(query_service=_QueryService(denied)))
        with self.assertRaises(RelevanceFederationEndpointUnavailable):
            _query(AppRelevanceFederationEndpoint(query_service=_QueryService(unavailable)))

    def test_missing_local_index_preserves_each_known_prerequisite_without_results(self) -> None:
        for reason in (
            "relevance.ranking_unavailable",
            "relevance.scoped_grant_unavailable",
            "relevance.indexing_pending",
            "relevance.query_busy",
        ):
            with self.subTest(reason=reason):
                result = _index_prerequisite_result(reason)
                service = _QueryService(result)
                projection = _query(AppRelevanceFederationEndpoint(query_service=service))
                payload = RelevanceFederationResponse.from_projection(projection)
                self.assertEqual(payload.state, "unavailable")
                self.assertEqual(payload.results, [])
                self.assertIsNone(payload.focus_version_id)
                self.assertEqual(
                    [
                        (route.source_plugin_id, route.failure_code)
                        for route in payload.routes.failed
                    ],
                    [
                        (_SOURCE_PLUGIN_ID, "relevance.ranking_unavailable"),
                        ("example.other", reason),
                    ],
                )
                self.assertEqual(len(service.calls), 1)

    def test_index_prerequisite_does_not_hide_unknown_failed_or_external_work(self) -> None:
        preparation = RelevanceCoordinationLaneState.PREPARATION_UNAVAILABLE
        for reason, state in (
            ("relevance.preparation_unavailable", preparation),
            (
                "relevance.invocation.provider_failed",
                RelevanceCoordinationLaneState.INVOCATION_FAILED,
            ),
            (
                "relevance.invocation.outcome_unknown",
                RelevanceCoordinationLaneState.INVOCATION_FAILED,
            ),
            (
                "relevance.invocation.focus_archived",
                RelevanceCoordinationLaneState.INVOCATION_FAILED,
            ),
            ("relevance.ranking_unavailable", RelevanceCoordinationLaneState.INVOCATION_FAILED),
        ):
            with self.subTest(reason=reason, state=state):
                result = _index_prerequisite_result(reason, state=state)
                with self.assertRaises(RelevanceFederationEndpointUnavailable):
                    _query(AppRelevanceFederationEndpoint(query_service=_QueryService(result)))
        result = _index_prerequisite_result("relevance.ranking_unavailable")
        for lane in (
            replace(
                result.lanes[1],
                request=RelevanceQueryRequest.from_payload(_authority_query_request()),
            ),
            replace(result.lanes[1], route_kind=RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER),
            RelevanceCoordinatedLane(
                source_plugin_id="example.other",
                authority_id=None,
                authority_mode_id=None,
                route_kind=None,
                state=RelevanceCoordinationLaneState.DISCOVERY_UNAVAILABLE,
                reason_code="relevance.route_unavailable",
            ),
        ):
            with self.subTest(
                state=lane.state, route=lane.route_kind, request=lane.request is not None
            ):
                mixed = replace(result, lanes=(result.lanes[0], lane))
                with self.assertRaises(RelevanceFederationEndpointUnavailable):
                    _query(AppRelevanceFederationEndpoint(query_service=_QueryService(mixed)))
        mismatched = replace(result, federation=_accepted_result().federation)
        with self.assertRaises(RelevanceFederationEndpointUnavailable):
            _query(AppRelevanceFederationEndpoint(query_service=_QueryService(mismatched)))


class AppRelevanceAuthorizationEndpointTests(unittest.TestCase):
    def test_inspection_projects_only_public_route_facts(self) -> None:
        inspection = _authorization_inspection()
        ceremony = _AuthorizationCeremony(inspection)
        endpoint = AppRelevanceFederationEndpoint(
            query_service=None,
            authorization_ceremony=ceremony,
        )

        projection = endpoint.inspect_authorizations(
            focus_session_id="00000000-0000-4000-8000-000000000001",
            focus_turn_id="00000000-0000-4000-8000-000000000002",
            caller_coordinate="local-node:test",
        )

        self.assertEqual(len(projection.routes), 1)
        route = projection.routes[0]
        self.assertEqual(route.source_plugin_id, _SOURCE_PLUGIN_ID)
        self.assertEqual(route.authority_scope_digest, _scope().digest)
        self.assertEqual(route.disclosure_class, "query_content")
        self.assertEqual(route.data_egress_class, "user_owned_remote")
        self.assertFalse(hasattr(route, "authority_scope"))
        self.assertFalse(hasattr(route, "matching_active_grant"))
        self.assertEqual(
            ceremony.calls,
            [
                (
                    "inspect",
                    {
                        "focus_session_id": "00000000-0000-4000-8000-000000000001",
                        "focus_turn_id": "00000000-0000-4000-8000-000000000002",
                        "caller_coordinate": "local-node:test",
                    },
                )
            ],
        )

    def test_grant_and_revoke_forward_only_the_selected_exact_coordinate(self) -> None:
        inspection = _authorization_inspection()
        ceremony = _AuthorizationCeremony(inspection)
        endpoint = AppRelevanceFederationEndpoint(
            query_service=None,
            authorization_ceremony=ceremony,
        )
        common = {
            "focus_session_id": "00000000-0000-4000-8000-000000000001",
            "focus_turn_id": None,
            "source_plugin_id": _SOURCE_PLUGIN_ID,
            "authority_scope_digest": _scope().digest,
            "caller_coordinate": "local-node:test",
        }

        endpoint.grant_authorization(**common, authorize_exact_scope=True)
        endpoint.revoke_authorization(**common, revoke_exact_scope=True)

        self.assertEqual(
            ceremony.calls,
            [
                ("grant", {**common, "authorize_exact_scope": True}),
                ("revoke", {**common, "revoke_exact_scope": True}),
            ],
        )

    def test_absent_ceremony_and_ceremony_failures_are_closed_endpoint_errors(self) -> None:
        endpoint = AppRelevanceFederationEndpoint(
            query_service=None,
            authorization_ceremony=None,
        )
        with self.assertRaises(RelevanceAuthorizationEndpointUnavailable):
            endpoint.inspect_authorizations(
                focus_session_id="00000000-0000-4000-8000-000000000001",
                focus_turn_id=None,
                caller_coordinate="local-node:test",
            )

        cases = (
            (
                RelevanceAuthorizationCeremonyNotFound,
                RelevanceAuthorizationEndpointNotFound,
            ),
            (
                RelevanceAuthorizationCeremonyRejected,
                RelevanceAuthorizationEndpointRejected,
            ),
            (
                RelevanceAuthorizationCeremonyConflict,
                RelevanceAuthorizationEndpointConflict,
            ),
            (
                RelevanceAuthorizationCeremonyUnavailable,
                RelevanceAuthorizationEndpointUnavailable,
            ),
        )
        for ceremony_error, endpoint_error in cases:
            with (
                self.subTest(ceremony_error=ceremony_error),
                self.assertRaisesRegex(endpoint_error, "private-sentinel"),
            ):
                AppRelevanceFederationEndpoint(
                    query_service=None,
                    authorization_ceremony=_AuthorizationCeremony(
                        ceremony_error("private-sentinel")
                    ),
                ).inspect_authorizations(
                    focus_session_id="00000000-0000-4000-8000-000000000001",
                    focus_turn_id=None,
                    caller_coordinate="local-node:test",
                )

    def test_unexpected_authorization_failure_is_sanitized(self) -> None:
        endpoint = AppRelevanceFederationEndpoint(
            query_service=None,
            authorization_ceremony=_AuthorizationCeremony(
                RuntimeError("private-authorization-sentinel")
            ),
        )

        with self.assertRaises(RelevanceAuthorizationEndpointUnavailable) as raised:
            endpoint.inspect_authorizations(
                focus_session_id="00000000-0000-4000-8000-000000000001",
                focus_turn_id=None,
                caller_coordinate="local-node:test",
            )

        self.assertNotIn("private-authorization-sentinel", str(raised.exception))


class AppRelevanceMaintenanceAuthorizationEndpointTests(unittest.TestCase):
    def test_focus_free_inspection_and_mutations_project_only_public_exact_facts(
        self,
    ) -> None:
        inspection = _maintenance_authorization_inspection()
        ceremony = _MaintenanceAuthorizationCeremony(inspection)
        endpoint = AppRelevanceFederationEndpoint(
            query_service=None,
            maintenance_authorization_ceremony=ceremony,
        )

        projection = endpoint.inspect_maintenance_authorizations(
            caller_coordinate="local-node:test"
        )
        route = projection.routes[0]
        scope = _maintenance_scope()
        self.assertEqual(route.source_plugin_id, scope.source_plugin_id)
        self.assertEqual(route.authority_scope_digest, scope.digest)
        self.assertEqual(route.embedding_recipient_id, scope.embedding_provider_id)
        self.assertEqual(
            route.embedding_data_egress_class,
            scope.embedding_data_egress_class,
        )
        self.assertFalse(hasattr(route, "authority_scope"))
        self.assertFalse(hasattr(route, "matching_active_grant"))

        common = {
            "source_plugin_id": scope.source_plugin_id,
            "authority_scope_digest": scope.digest,
            "caller_coordinate": "local-node:test",
        }
        endpoint.grant_maintenance_authorization(
            **common,
            authorize_exact_scope=True,
        )
        endpoint.revoke_maintenance_authorization(
            **common,
            revoke_exact_scope=True,
        )
        self.assertEqual(
            ceremony.calls,
            [
                ("inspect", {}),
                (
                    "grant",
                    {
                        "source_plugin_id": scope.source_plugin_id,
                        "authority_scope_digest": scope.digest,
                        "authorize_exact_scope": True,
                    },
                ),
                (
                    "revoke",
                    {
                        "source_plugin_id": scope.source_plugin_id,
                        "authority_scope_digest": scope.digest,
                        "revoke_exact_scope": True,
                    },
                ),
            ],
        )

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


class _AuthorizationCeremony:
    def __init__(self, result: RelevanceAuthorizationInspection | Exception) -> None:
        self._result = result
        self.calls: list[tuple[str, dict[str, object]]] = []

    def inspect(self, **kwargs: object) -> RelevanceAuthorizationInspection:
        return self._call("inspect", kwargs)

    def grant(self, **kwargs: object) -> RelevanceAuthorizationInspection:
        return self._call("grant", kwargs)

    def revoke(self, **kwargs: object) -> RelevanceAuthorizationInspection:
        return self._call("revoke", kwargs)

    def _call(
        self,
        operation: str,
        kwargs: dict[str, object],
    ) -> RelevanceAuthorizationInspection:
        self.calls.append((operation, kwargs))
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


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


def _authorization_inspection() -> RelevanceAuthorizationInspection:
    scope = _scope()
    return RelevanceAuthorizationInspection(
        routes=(
            RelevanceAuthorizationRouteInspection(
                source_plugin_id=_SOURCE_PLUGIN_ID,
                authority_id=_AUTHORITY_ID,
                authority_mode_id="supabase",
                route_kind=RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER,
                state=RelevanceAuthorizationRouteState.PERMISSION_NEEDED,
                authority_scope=scope,
                authority_scope_digest=scope.digest,
                disclosure_class=scope.disclosure_class,
                destination_id=scope.payload["destination"]["destination_id"],
                data_egress_class=scope.payload["destination"]["egress_class"],
            ),
        )
    )


def _maintenance_authorization_inspection() -> RelevanceMaintenanceAuthorizationInspection:
    scope = _maintenance_scope()
    return RelevanceMaintenanceAuthorizationInspection(
        routes=(
            RelevanceMaintenanceAuthorizationRouteInspection(
                source_plugin_id=scope.source_plugin_id,
                state=RelevanceMaintenanceAuthorizationState.PERMISSION_NEEDED,
                authority_id=f"{scope.source_plugin_id}/core_local",
                authority_mode_id="core_local",
                authority_scope=scope,
            ),
        )
    )


def _scope() -> RelevanceQueryAuthorityScope:
    return RelevanceQueryAuthorityScope.from_payload(_authority_query_request()["authority_scope"])


def _failed_result(
    *,
    state: RelevanceCoordinationLaneState,
    reason_code: str,
) -> RelevanceCoordinationResult:
    route = _route()
    return RelevanceCoordinationResult(
        lanes=(
            RelevanceCoordinatedLane(
                source_plugin_id=_SOURCE_PLUGIN_ID,
                authority_id=_AUTHORITY_ID,
                authority_mode_id="supabase",
                route_kind=RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER,
                state=state,
                reason_code=reason_code,
            ),
        ),
        federation=federate_relevance_lanes(
            (RelevanceFederationLaneOutcome(route=route, failure_code=reason_code),),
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


def _index_prerequisite_result(
    reason: str,
    *,
    state: RelevanceCoordinationLaneState = RelevanceCoordinationLaneState.PREPARATION_UNAVAILABLE,
) -> RelevanceCoordinationResult:
    route = _route(route_kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION)
    other = replace(route, source_plugin_id="example.other", authority_id="example.other/supabase")
    return RelevanceCoordinationResult(
        lanes=tuple(
            RelevanceCoordinatedLane(
                source_plugin_id=item.source_plugin_id,
                authority_id=item.authority_id,
                authority_mode_id=item.authority_mode_id,
                route_kind=item.route_kind,
                state=lane_state,
                reason_code=code,
            )
            for item, code, lane_state in (
                (
                    route,
                    "relevance.ranking_unavailable",
                    RelevanceCoordinationLaneState.PREPARATION_UNAVAILABLE,
                ),
                (other, reason, state),
            )
        ),
        federation=federate_relevance_lanes(
            (
                RelevanceFederationLaneOutcome(
                    route=route, failure_code="relevance.ranking_unavailable"
                ),
                RelevanceFederationLaneOutcome(route=other, failure_code=reason),
            ),
            max_results=4,
        ),
    )


def _digest(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("ascii")).hexdigest()


if __name__ == "__main__":
    unittest.main()
