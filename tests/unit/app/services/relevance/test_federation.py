from __future__ import annotations

import copy
import hashlib
import unittest

from branespace.app.services.relevance.query.federation import (
    MAX_RELEVANCE_FEDERATION_LANES,
    RELEVANCE_FEDERATION_ALGORITHM_DIGEST,
    RELEVANCE_FEDERATION_ALGORITHM_ID,
    RelevanceFederationDiscoveryFailure,
    RelevanceFederationError,
    RelevanceFederationLaneKind,
    RelevanceFederationLaneOutcome,
    RelevanceFederationRoute,
    RelevanceFederationState,
    federate_relevance_lanes,
    include_relevance_discovery_failures,
)
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.domain.relevance.query_v1 import RelevanceQueryResponse
from tests.contract.relevance._query_v1_test_support import (
    _claim,
    _response,
)


def _route(
    ordinal: int,
    *,
    route_kind: RelevanceRouteKind = RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER,
    request_route: bool = True,
) -> RelevanceFederationRoute:
    coordinate_digest = (
        "sha256:" + hashlib.sha256(f"coordinate:{ordinal}".encode("ascii")).hexdigest()
    )
    request_route_digest = (
        "sha256:" + hashlib.sha256(f"request:{ordinal}".encode("ascii")).hexdigest()
    )
    return RelevanceFederationRoute(
        source_plugin_id=f"example.source_{ordinal}",
        authority_id=f"example.source_{ordinal}/local",
        authority_mode_id="local",
        route_kind=route_kind,
        route_coordinate_digest=coordinate_digest,
        request_route_digest=(
            request_route_digest
            if request_route and route_kind is not RelevanceRouteKind.NOT_PARTICIPATING
            else None
        ),
    )


def _validated_response(
    route: RelevanceFederationRoute,
    *,
    targets: tuple[int, ...] = (8,),
    scores: tuple[str, ...] | None = None,
    facet_ids: tuple[str, ...] | None = None,
    shared_presentable_target: int | None = None,
    state: str = "ready",
    coverage: str = "complete",
    freshness: str = "current",
    corpus_revision: int = 9,
    indexed_through_revision: int = 9,
) -> RelevanceQueryResponse:
    payload = copy.deepcopy(_response(claims=[]))
    payload["route_digest"] = route.request_route_digest
    payload["state"] = state
    payload["coverage"] = coverage
    payload["freshness"] = freshness
    payload["corpus_revision"] = corpus_revision
    payload["indexed_through_revision"] = indexed_through_revision
    provider_id = f"example.provider_{route.source_plugin_id.rsplit('_', maxsplit=1)[1]}"
    payload["provider_trace"]["provider_id"] = provider_id
    claims: list[dict[str, object]] = []
    for rank, stable in enumerate(targets, start=1):
        claim = _claim(rank=rank, stable=stable, version=stable + 100)
        presentable_stable = (
            stable + 1_000 if shared_presentable_target is None else shared_presentable_target
        )
        presentable = copy.deepcopy(
            _claim(stable=presentable_stable, version=presentable_stable + 100)["target"]
        )
        claim["presentable_parent"] = presentable
        claim["source_lineage"][0]["source"] = copy.deepcopy(presentable)
        if facet_ids is not None:
            claim["facet"]["facet_id"] = facet_ids[rank - 1]
            claim["facet"]["facet_declaration_digest"] = (
                "sha256:" + hashlib.sha256(facet_ids[rank - 1].encode("ascii")).hexdigest()
            )
        claim["basis"]["provider_id"] = provider_id
        claim["basis"]["corpus_revision"] = corpus_revision
        claim["basis"]["indexed_through_revision"] = indexed_through_revision
        claim["basis"]["coverage"] = coverage
        claim["basis"]["freshness"] = freshness
        if scores is not None:
            claim["score"]["value"] = scores[rank - 1]
        claims.append(claim)
    payload["claims"] = claims
    return RelevanceQueryResponse.from_payload(payload)


class RelevanceFederationTests(unittest.TestCase):
    def test_discovery_failures_are_coordinate_free_bounded_and_fail_closed(self) -> None:
        discovery = RelevanceFederationDiscoveryFailure(
            source_plugin_id="example.unresolved",
            failure_code="relevance.route_unavailable",
        )
        unavailable = include_relevance_discovery_failures(
            federate_relevance_lanes((), max_results=8),
            (discovery,),
        )

        self.assertIs(unavailable.state, RelevanceFederationState.UNAVAILABLE)
        self.assertEqual(unavailable.results, ())
        self.assertEqual(
            tuple(dict(route) for route in unavailable.failed_routes),
            (
                {
                    "source_plugin_id": "example.unresolved",
                    "failure_code": "relevance.route_unavailable",
                },
            ),
        )

        complete_route = _route(1)
        partial = include_relevance_discovery_failures(
            federate_relevance_lanes(
                (
                    RelevanceFederationLaneOutcome(
                        route=complete_route,
                        response=_validated_response(complete_route, targets=()),
                    ),
                ),
                max_results=8,
            ),
            (discovery,),
        )
        self.assertIs(partial.state, RelevanceFederationState.PARTIAL)
        self.assertEqual(len(partial.participating_routes), 1)

        with self.assertRaisesRegex(RelevanceFederationError, "duplicate source-plugin"):
            include_relevance_discovery_failures(
                federate_relevance_lanes(
                    (
                        RelevanceFederationLaneOutcome(
                            route=complete_route,
                            response=_validated_response(complete_route, targets=()),
                        ),
                    ),
                    max_results=8,
                ),
                (
                    RelevanceFederationDiscoveryFailure(
                        source_plugin_id=complete_route.source_plugin_id,
                        failure_code="relevance.route_unavailable",
                    ),
                ),
            )
        with self.assertRaisesRegex(RelevanceFederationError, "duplicate source-plugin"):
            include_relevance_discovery_failures(
                partial,
                (
                    RelevanceFederationDiscoveryFailure(
                        source_plugin_id="example.unresolved",
                        failure_code="relevance.route_unavailable",
                    ),
                ),
            )
        with self.assertRaisesRegex(RelevanceFederationError, "route bound"):
            include_relevance_discovery_failures(
                federate_relevance_lanes(
                    tuple(
                        RelevanceFederationLaneOutcome(
                            route=_route(
                                index + 1,
                                route_kind=RelevanceRouteKind.NOT_PARTICIPATING,
                            )
                        )
                        for index in range(MAX_RELEVANCE_FEDERATION_LANES)
                    ),
                    max_results=8,
                ),
                (discovery,),
            )

    def test_projection_explicitly_records_every_route_outcome(self) -> None:
        complete_route = _route(1)
        incomplete_route = _route(2)
        failed_route = _route(3, request_route=False)
        absent_route = _route(4, route_kind=RelevanceRouteKind.NOT_PARTICIPATING)
        lanes = (
            RelevanceFederationLaneOutcome(
                route=complete_route,
                response=_validated_response(complete_route),
            ),
            RelevanceFederationLaneOutcome(
                route=incomplete_route,
                response=_validated_response(
                    incomplete_route,
                    targets=(20,),
                    state="degraded",
                    coverage="partial",
                    freshness="indeterminate",
                    indexed_through_revision=8,
                ),
            ),
            RelevanceFederationLaneOutcome(
                route=failed_route,
                failure_code="provider_timeout",
            ),
            RelevanceFederationLaneOutcome(route=absent_route),
        )

        projection = federate_relevance_lanes(lanes, max_results=8)

        self.assertIs(projection.state, RelevanceFederationState.PARTIAL)
        self.assertEqual(len(projection.participating_routes), 2)
        self.assertEqual(len(projection.nonparticipating_routes), 1)
        self.assertEqual(len(projection.failed_routes), 1)
        self.assertEqual(len(projection.incomplete_routes), 1)
        self.assertEqual(projection.failed_routes[0]["failure_code"], "provider_timeout")
        self.assertEqual(projection.incomplete_routes[0]["state"], "degraded")
        self.assertEqual(projection.incomplete_routes[0]["coverage"], "partial")
        self.assertEqual(
            frozenset(projection.payload),
            frozenset(
                {
                    "schema_id",
                    "schema_version",
                    "algorithm",
                    "state",
                    "result_limit",
                    "routes",
                    "results",
                }
            ),
        )
        self.assertEqual(projection.payload["schema_id"], "relevance.federation.v1")
        self.assertEqual(
            frozenset(projection.payload["routes"]),
            frozenset({"participating", "nonparticipating", "failed", "incomplete"}),
        )
        with self.assertRaises(TypeError):
            projection.payload["state"] = "complete"  # type: ignore[index]

    def test_ordinal_fusion_is_deterministic_fair_and_ignores_raw_scores(self) -> None:
        first_route = _route(1)
        second_route = _route(2)
        first_lane = RelevanceFederationLaneOutcome(
            route=first_route,
            response=_validated_response(
                first_route,
                targets=(30, 40),
                scores=("0.0001", "999999"),
            ),
        )
        second_lane = RelevanceFederationLaneOutcome(
            route=second_route,
            response=_validated_response(
                second_route,
                targets=(20, 50),
                scores=("-999999", "999999"),
            ),
        )

        forward = federate_relevance_lanes((first_lane, second_lane), max_results=4)
        reversed_result = federate_relevance_lanes(
            (second_lane, first_lane),
            max_results=4,
        )

        self.assertEqual(forward.payload, reversed_result.payload)
        target_ids = tuple(item["target"]["brane_id"] for item in forward.results)
        self.assertEqual(
            target_ids,
            (
                _claim(stable=20, version=120)["target"]["brane_id"],
                _claim(stable=30, version=130)["target"]["brane_id"],
                _claim(stable=40, version=140)["target"]["brane_id"],
                _claim(stable=50, version=150)["target"]["brane_id"],
            ),
        )
        self.assertEqual(
            forward.payload["algorithm"]["algorithm_id"],
            RELEVANCE_FEDERATION_ALGORITHM_ID,
        )
        self.assertEqual(
            forward.payload["algorithm"]["algorithm_digest"],
            RELEVANCE_FEDERATION_ALGORITHM_DIGEST,
        )
        for result in forward.results:
            contribution = result["contributions"][0]
            self.assertIn("provider_rank", contribution)
            self.assertIn("evidence", contribution)
            self.assertNotIn("score", contribution)

    def test_presentable_target_retains_one_representative_contribution_per_lane(self) -> None:
        first_route = _route(1)
        second_route = _route(2)
        first_lane = RelevanceFederationLaneOutcome(
            route=first_route,
            response=_validated_response(
                first_route,
                targets=(80, 81),
                facet_ids=("example.record.name", "example.record.notes"),
                shared_presentable_target=500,
            ),
        )
        second_lane = RelevanceFederationLaneOutcome(
            route=second_route,
            response=_validated_response(
                second_route,
                targets=(82,),
                facet_ids=("example.record.summary",),
                shared_presentable_target=500,
            ),
        )

        projection = federate_relevance_lanes((first_lane, second_lane), max_results=4)

        fused = projection.results[0]
        self.assertEqual(
            fused["presentable_parent"]["brane_id"],
            _claim(stable=500, version=600)["target"]["brane_id"],
        )
        self.assertEqual(
            tuple(item["provider_rank"] for item in fused["contributions"]),
            (1, 1),
        )
        self.assertEqual(
            frozenset(item["facet"]["facet_id"] for item in fused["contributions"]),
            frozenset(
                {
                    "example.record.name",
                    "example.record.summary",
                }
            ),
        )
        self.assertTrue(all("evidence" in item for item in fused["contributions"]))
        self.assertEqual(len(projection.results), 1)

    def test_original_score_is_preserved_per_contribution_without_affecting_fusion(self) -> None:
        first_route = _route(1)
        second_route = _route(2)
        first_response = _validated_response(first_route, scores=("0.64",))
        second_response = _validated_response(second_route, scores=("999999",))
        projection = federate_relevance_lanes(
            (
                RelevanceFederationLaneOutcome(route=first_route, response=first_response),
                RelevanceFederationLaneOutcome(route=second_route, response=second_response),
            ),
            max_results=4,
        )

        self.assertEqual(len(projection.results), 1)
        result = projection.results[0]
        self.assertEqual(result["rank"], 1)
        self.assertNotIn("score", result)
        self.assertNotIn("score_details", result)
        for contribution, response in zip(
            result["contributions"], (first_response, second_response), strict=True
        ):
            self.assertEqual(contribution["provider_rank"], 1)
            self.assertEqual(contribution["score_details"], response.claims[0]["score"])
            self.assertNotIn("metric", contribution["score_details"])

    def test_unscored_claim_is_not_given_a_rank_derived_score(self) -> None:
        route = _route(1)
        payload = copy.deepcopy(_response())
        payload["route_digest"] = route.request_route_digest
        payload["claims"][0].pop("score")
        response = RelevanceQueryResponse.from_payload(payload)
        projection = federate_relevance_lanes(
            (RelevanceFederationLaneOutcome(route=route, response=response),),
            max_results=4,
        )

        self.assertEqual(projection.results[0]["rank"], 1)
        self.assertNotIn("score_details", projection.results[0]["contributions"][0])

    def test_declared_cosine_keeps_its_original_identity_and_decimal_value(self) -> None:
        route = _route(1)
        payload = copy.deepcopy(_response())
        payload["route_digest"] = route.request_route_digest
        payload["claims"][0]["score"].update({"metric": "cosine_similarity", "value": "0.64"})
        response = RelevanceQueryResponse.from_payload(payload)
        projection = federate_relevance_lanes(
            (RelevanceFederationLaneOutcome(route=route, response=response),),
            max_results=4,
        )

        contribution = projection.results[0]["contributions"][0]
        self.assertEqual(contribution["score_details"], payload["claims"][0]["score"])
        self.assertEqual(contribution["provider_rank"], 1)

    def test_lane_and_result_bounds_fail_closed(self) -> None:
        route = _route(1)
        response = _validated_response(route)

        with self.assertRaisesRegex(RelevanceFederationError, "does not match"):
            RelevanceFederationLaneOutcome(
                route=_route(2),
                response=response,
            )
        with self.assertRaisesRegex(RelevanceFederationError, "duplicate"):
            lane = RelevanceFederationLaneOutcome(route=route, response=response)
            federate_relevance_lanes((lane, lane), max_results=1)
        with self.assertRaisesRegex(RelevanceFederationError, "route bound"):
            federate_relevance_lanes(
                tuple(
                    RelevanceFederationLaneOutcome(
                        route=_route(index + 1, route_kind=RelevanceRouteKind.NOT_PARTICIPATING)
                    )
                    for index in range(MAX_RELEVANCE_FEDERATION_LANES + 1)
                ),
                max_results=1,
            )
        for invalid_limit in (0, MAX_RELEVANCE_FEDERATION_LANES + 1_000, True):
            with (
                self.subTest(limit=invalid_limit),
                self.assertRaisesRegex(RelevanceFederationError, "max_results"),
            ):
                federate_relevance_lanes((), max_results=invalid_limit)

    def test_states_distinguish_complete_partial_and_unavailable(self) -> None:
        route = _route(1)
        ready = RelevanceFederationLaneOutcome(
            route=route,
            response=_validated_response(route, targets=()),
        )
        self.assertIs(
            federate_relevance_lanes((ready,), max_results=1).state,
            RelevanceFederationState.COMPLETE,
        )
        failed = RelevanceFederationLaneOutcome(route=route, failure_code="provider_missing")
        failed_projection = federate_relevance_lanes((failed,), max_results=1)
        self.assertIs(failed.kind, RelevanceFederationLaneKind.FAILED)
        self.assertIs(failed_projection.state, RelevanceFederationState.UNAVAILABLE)
        self.assertIs(
            federate_relevance_lanes((), max_results=1).state,
            RelevanceFederationState.COMPLETE,
        )


if __name__ == "__main__":
    unittest.main()
