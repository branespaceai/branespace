from __future__ import annotations

import time
import unittest
import uuid
from collections.abc import Callable
from dataclasses import replace
from threading import Barrier, Lock
from unittest.mock import patch

from branespace.app.services.relevance.query.coordinator import (
    PreparedRelevanceLaneFacts,
    RelevanceCoordinationContext,
    RelevanceCoordinationLaneState,
    RelevanceCoordinationRouteInput,
    RelevanceLanePreparation,
    coordinate_relevance_query,
)
from branespace.app.services.relevance.query.invocations import (
    RelevanceProviderInvocationLane,
    RelevanceQueryInvocationReason,
    RelevanceQueryInvocationResult,
    RelevanceQueryInvocationState,
)
from branespace.app.services.relevance.sources.routes import (
    ActivatedRelevanceSource,
    RelevanceRouteResolution,
    SealedRelevanceRoute,
    resolve_relevance_route,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    RelevanceQueryMode,
    RelevanceRouteKind,
    semantic_facet_declaration_digest,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_RESPONSE_SCHEMA_ID,
    RelevanceQueryAuthorityScope,
    RelevanceQueryResponse,
    validate_relevance_query_response_for_request,
)
from tests.unit.app.services.relevance._route_fixtures import (
    SOURCE_MANIFEST_DIGEST,
    mount_for_test,
)
from tests.unit.app.services.relevance._route_fixtures import (
    authority_declaration as _authority,
)
from tests.unit.app.services.relevance._route_fixtures import (
    route as _route,
)
from tests.unit.app.services.relevance._route_fixtures import (
    selected as _selected,
)
from tests.unit.app.services.relevance._route_fixtures import (
    selection as _selection,
)
from tests.unit.app.services.relevance._route_fixtures import (
    source as _source,
)


def _id(value: int) -> str:
    return str(uuid.UUID(f"00000000-0000-4000-8000-{value:012x}"))


def _sha(character: str) -> str:
    return "sha256:" + character * 64


def _context() -> RelevanceCoordinationContext:
    return RelevanceCoordinationContext(
        caller_plugin_id="ai.branespace.shell.spatial",
        purpose_id="spatial.conversation.relevance.v1",
        focus={
            "authority_id": "ai.branespace.core.conversations/local",
            "conversation_brane_id": _id(1),
            "conversation_version_brane_id": _id(2),
            "completed_content_revision": 12,
            "completed_content_digest": _sha("a"),
        },
    )


def _resolved_external_route(
    test: unittest.TestCase,
    *,
    source_plugin_id: str = "example.records",
) -> tuple[ActivatedRelevanceSource, RelevanceRouteResolution]:
    authority = _authority()
    source = _source(authority=authority)
    if source_plugin_id != source.source_plugin_id:
        source = replace(source, source_plugin_id=source_plugin_id)
    mounted = mount_for_test(
        test,
        provider_plugin_id=source_plugin_id,
        provider_manifest_digest=SOURCE_MANIFEST_DIGEST,
    )
    resolution = resolve_relevance_route(
        source=source,
        selected_authority=_selected(authority, "remote", "settings-9"),
        mounted_runtime=mounted,
        provider_selection=_selection(query_mode=RelevanceQueryMode.AUTHORITY_QUERY),
    )
    return source, resolution


def _external_pair(test: unittest.TestCase):
    return (
        _resolved_external_route(test, source_plugin_id="example.alpha_records"),
        _resolved_external_route(test, source_plugin_id="example.beta_records"),
    )


def _coordinate_pair(first, second, *, first_operation: int, second_operation: int):
    first_source, first_resolution = first
    second_source, second_resolution = second
    return coordinate_relevance_query(
        app_home=unittest.mock.ANY,
        plugin_source_roots=(),
        mounted_runtime=unittest.mock.ANY,
        context=_context(),
        routes=(
            RelevanceCoordinationRouteInput(
                source_plugin_id=first_source.source_plugin_id,
                resolution=first_resolution,
                resolve_facts=lambda _route: RelevanceLanePreparation.ready(
                    _facts(first_source, operation=first_operation)
                ),
            ),
            RelevanceCoordinationRouteInput(
                source_plugin_id=second_source.source_plugin_id,
                resolution=second_resolution,
                resolve_facts=lambda _route: RelevanceLanePreparation.ready(
                    _facts(second_source, operation=second_operation)
                ),
            ),
        ),
        max_results=8,
        resolve_invocation_lane=_lane_resolver(),
        max_concurrency=2,
    )


def _facts(
    source: ActivatedRelevanceSource,
    *,
    operation: int,
    grant_available: bool = True,
) -> PreparedRelevanceLaneFacts:
    facet = source.semantic_facets[0]

    def resolve_grant(scope: RelevanceQueryAuthorityScope) -> ScopedPermissionGrant | None:
        if not grant_available:
            return None
        return ScopedPermissionGrant(
            caller_plugin_id="ai.branespace.shell.spatial",
            capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
            authority_scope_digest=scope.digest,
        )

    return PreparedRelevanceLaneFacts(
        query={
            "mode": "authority_query",
            "modality": "text",
            "material_class": "conversation.completed_content",
            "items": [
                {
                    "content_brane_id": _id(3),
                    "content_version_brane_id": _id(4),
                    "text": "Acme renewal risk",
                }
            ],
        },
        target_classes=(
            {
                "source_plugin_id": source.source_plugin_id,
                "brane_type_id": facet.stable_brane_type,
                "version_brane_type_id": facet.version_brane_type,
                "facet_id": facet.facet_id,
                "facet_declaration_digest": semantic_facet_declaration_digest(
                    source.source_plugin_id,
                    facet,
                ),
            },
        ),
        authority_binding_digest=_sha("b"),
        privacy_scope_digest=_sha("c"),
        tenant_scope_digest=_sha("d"),
        connection_binding_digest=_sha("e"),
        corpus_id="example.records.semantic_corpus.v1",
        corpus_revision=9,
        ranking={
            "algorithm_id": "example.relevance.cosine.v1",
            "algorithm_digest": _sha("f"),
            "index_generation": 3,
            "ranking_space_id": "example.relevance.private.v1",
            "ranking_space_digest": _sha("1"),
            "rerank_rule_digest": _sha("2"),
        },
        operation_id=_id(100 + operation),
        operation_nonce=_id(200 + operation),
        deadline_unix_ms=1_800_000_000_000,
        resolve_scoped_grant=resolve_grant,
        grant_is_current=lambda _grant: True,
        route_is_current=lambda _request, _route: True,
        response_is_current=lambda _request, _response, _route: True,
        consume_operation_nonce=lambda _nonce: True,
    )


def _accepted_response(request: object) -> RelevanceQueryResponse:
    route = request.payload["route"]
    ranking = route["ranking"]
    response = RelevanceQueryResponse.from_payload(
        {
            "schema_id": RELEVANCE_QUERY_RESPONSE_SCHEMA_ID,
            "schema_version": 1,
            "operation_id": request.operation_id,
            "route_digest": route["route_digest"],
            "state": "ready",
            "coverage": "complete",
            "freshness": "current",
            "corpus_revision": route["corpus_revision"],
            "indexed_through_revision": route["corpus_revision"],
            "provider_trace": {
                "authority_id": route["authority_id"],
                "provider_id": route["provider_id"],
                "provider_plugin_id": route["provider_plugin_id"],
                "provider_class": route["provider_class"],
                "provider_runtime_artifact_digest": route["provider_runtime_artifact_digest"],
                "contract_id": route["contract_id"],
                "contract_digest": route["contract_digest"],
                "algorithm_id": ranking["algorithm_id"],
                "algorithm_digest": ranking["algorithm_digest"],
                "corpus_id": route["corpus_id"],
                "index_generation": ranking["index_generation"],
                "ranking_space_id": ranking["ranking_space_id"],
                "ranking_space_digest": ranking["ranking_space_digest"],
                "rerank_rule_digest": ranking["rerank_rule_digest"],
            },
            "claims": [],
        }
    )
    validate_relevance_query_response_for_request(request, response)
    return response


def _accepted_invocation(**kwargs: object) -> RelevanceQueryInvocationResult:
    request = kwargs["request"]
    sealed_route = kwargs["sealed_route"]
    grant_check = kwargs["revalidate_grant"]
    currentness_check = kwargs["revalidate_currentness"]
    response_check = kwargs["revalidate_response"]
    nonce_consumer = kwargs["consume_operation_nonce"]
    response = _accepted_response(request)
    assert grant_check(request, sealed_route) is True
    assert currentness_check(request, sealed_route) is True
    assert nonce_consumer(request.operation_seal.operation_nonce) is True
    assert response_check(request, response, sealed_route) is True
    return RelevanceQueryInvocationResult(
        state=RelevanceQueryInvocationState.RESPONSE_ACCEPTED,
        reason=RelevanceQueryInvocationReason.RESPONSE_ACCEPTED,
        response=response,
    )


def _lane_resolver() -> Callable[[SealedRelevanceRoute], RelevanceProviderInvocationLane]:
    lanes: dict[str, RelevanceProviderInvocationLane] = {}
    lock = Lock()

    def resolve(sealed_route: SealedRelevanceRoute) -> RelevanceProviderInvocationLane:
        coordinate = sealed_route.operation_route_digest
        with lock:
            return lanes.setdefault(coordinate, RelevanceProviderInvocationLane())

    return resolve


class RelevanceCoordinatorTests(unittest.TestCase):
    def test_not_declared_and_nonparticipating_routes_are_preserved(self) -> None:
        not_declared_source = _source(semantic_facets=(), routes=(), authority=None)
        not_declared = resolve_relevance_route(
            source=not_declared_source,
            selected_authority=None,
        )
        authority = _authority()
        nonparticipating_source = _source(
            authority=authority,
            routes=(
                _route("local", RelevanceRouteKind.HOST_LOCAL_PROJECTION),
                _route("remote", RelevanceRouteKind.NOT_PARTICIPATING),
            ),
        )
        nonparticipating = resolve_relevance_route(
            source=nonparticipating_source,
            selected_authority=_selected(authority, "remote", "settings-10"),
        )

        result = coordinate_relevance_query(
            app_home=unittest.mock.ANY,
            plugin_source_roots=(),
            mounted_runtime=unittest.mock.ANY,
            context=_context(),
            routes=(
                RelevanceCoordinationRouteInput(
                    source_plugin_id="other.records",
                    resolution=replace(
                        not_declared,
                    ),
                ),
                RelevanceCoordinationRouteInput(
                    source_plugin_id=nonparticipating_source.source_plugin_id,
                    resolution=nonparticipating,
                ),
            ),
            max_results=8,
            resolve_invocation_lane=None,
        )

        self.assertEqual(
            {lane.state for lane in result.lanes},
            {
                RelevanceCoordinationLaneState.NOT_DECLARED,
                RelevanceCoordinationLaneState.NOT_PARTICIPATING,
            },
        )
        self.assertEqual(len(result.federation.nonparticipating_routes), 1)
        self.assertEqual(result.federation.state, "unavailable")

    def test_invocations_fan_out_concurrently_with_distinct_resolved_lanes(self) -> None:
        first, second = _external_pair(self)
        rendezvous = Barrier(2, timeout=1.0)
        lane_ids: set[int] = set()
        lane_ids_lock = Lock()

        def concurrent_invocation(**kwargs: object) -> RelevanceQueryInvocationResult:
            with lane_ids_lock:
                lane_ids.add(id(kwargs["invocation_lane"]))
            rendezvous.wait()
            time.sleep(0.05)
            return _accepted_invocation(**kwargs)

        started = time.monotonic()
        with patch(
            "branespace.app.services.relevance.query.coordinator.invoke_relevance_query",
            side_effect=concurrent_invocation,
        ):
            result = _coordinate_pair(first, second, first_operation=3, second_operation=4)
        elapsed = time.monotonic() - started

        self.assertLess(elapsed, 0.5)
        self.assertEqual(len(lane_ids), 2)
        self.assertEqual(
            [lane.source_plugin_id for lane in result.lanes],
            ["example.alpha_records", "example.beta_records"],
        )
        self.assertTrue(
            all(
                lane.state is RelevanceCoordinationLaneState.RESPONSE_ACCEPTED
                for lane in result.lanes
            )
        )

    def test_reused_operation_coordinates_fence_every_affected_lane(self) -> None:
        first, second = _external_pair(self)

        with patch(
            "branespace.app.services.relevance.query.coordinator.invoke_relevance_query"
        ) as invoke:
            result = _coordinate_pair(first, second, first_operation=8, second_operation=8)

        invoke.assert_not_called()
        self.assertEqual(len(result.federation.failed_routes), 2)
        self.assertEqual(
            {item["failure_code"] for item in result.federation.failed_routes},
            {"relevance.operation_coordinates_reused"},
        )


if __name__ == "__main__":
    unittest.main()
