from __future__ import annotations

import unittest
import uuid
from dataclasses import replace
from pathlib import Path

from branespace.app.server.features.spatial_semantic_neighborhoods import (
    AppSpatialSemanticNeighborhoodEndpoint,
)
from branespace.app.services.relevance.spatial_neighborhoods import (
    SpatialSemanticNeighborhoodEdge,
    SpatialSemanticNeighborhoodNode,
    SpatialSemanticNeighborhoodProvider,
)
from branespace.app.services.relevance.spatial_neighborhoods.dtos_v2 import (
    SpatialSemanticNeighborhoodV2Result,
)
from branespace.app.services.relevance.spatial_neighborhoods.queries_v2 import (
    SpatialSemanticNeighborhoodV2CursorExpired,
    SpatialSemanticNeighborhoodV2CursorStale,
)
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.relevance.spatial_semantic_neighborhoods.contracts import (
    SpatialSemanticNeighborhoodEdgeProjection,
    SpatialSemanticNeighborhoodEndpointConflict,
    SpatialSemanticNeighborhoodEndpointCursorExpired,
    SpatialSemanticNeighborhoodEndpointCursorStale,
    SpatialSemanticNeighborhoodEndpointDenied,
    SpatialSemanticNeighborhoodEndpointNotFound,
    SpatialSemanticNeighborhoodEndpointUnavailable,
    SpatialSemanticNeighborhoodNodeProjection,
    SpatialSemanticNeighborhoodPageProjection,
)
from tests.integration.spatial.page_assertions import PageRoute, assert_cursor_errors
from tests.integration.spatial.spatial_adversarial_fixtures import _spatial_storage
from tests.support.http.fakes import StaticStatusService
from tests.support.http.local_server import LocalHttpTestCase

PATH = "/api/v1/spatial-semantic-neighborhoods/paged-query"
AUTHORIZATION = {"Authorization": "Bearer spatial-page-test"}


class HttpSpatialSemanticNeighborhoodPageTests(LocalHttpTestCase):
    def test_original_score_details_survive_http_without_changing_ordinal_rank(self) -> None:
        descriptor = {
            "value": "0.64",
            "metric": "cosine_similarity",
            "ranking_space_id": "example.space",
            "ranking_space_digest": "sha256:" + "a" * 64,
            "score_semantics_id": "example.cosine",
            "score_semantics_digest": "sha256:" + "b" * 64,
        }

        class ScoredEndpoint(_Endpoint):
            def paged_query(self, **kwargs):
                projection = super().paged_query(**kwargs)
                return replace(
                    projection,
                    edges=(
                        replace(
                            projection.edges[0],
                            score=0.64,
                            score_details=descriptor,
                        ),
                    ),
                )

        response = self.client(_route_app(ScoredEndpoint())).post(
            PATH,
            headers=AUTHORIZATION,
            json={"focus_session_id": _id(1), "page_size": 12},
        )
        self.assertEqual(response.status_code, 200, response.text)
        edge = response.json()["edges"][0]
        self.assertEqual(edge["score_details"], descriptor)
        self.assertEqual(edge["rank"], 1)
        self.assertEqual(edge["score"], 0.64)

    def test_initial_and_continuation_forms_are_closed_and_no_store(self) -> None:
        endpoint = _Endpoint()
        client = self.client(_route_app(endpoint))
        for body in _route.assert_pages(
            self,
            client,
            endpoint,
            turn=_id(2),
            caller="local-node:test",
            forbidden=("candidate text", "focus text", "private-sentinel"),
        ):
            self.assertEqual(body["schema_id"], "spatial.semantic_neighborhood.v2")
            self.assertEqual(body["conversation_watermark"], 42)
            self.assertIsNone(body["edges"][0]["score_details"])

    def test_verified_authority_scopes_remain_distinct_endpoint_coordinates(self) -> None:
        _route.assert_scopes(self, _Endpoint())

    def test_query_forms_are_exact_bounded_and_authority_precedes_body(self) -> None:
        _route.assert_rejections(self, _Endpoint(), forbidden_key="provider_id")

    def test_endpoint_failures_are_sanitized_and_typed(self) -> None:
        _route.assert_errors(
            self,
            _Endpoint,
            subject="Spatial semantic-neighborhood",
            not_found=SpatialSemanticNeighborhoodEndpointNotFound,
            conflict=SpatialSemanticNeighborhoodEndpointConflict,
            denied=SpatialSemanticNeighborhoodEndpointDenied,
            unavailable=SpatialSemanticNeighborhoodEndpointUnavailable,
            expired=SpatialSemanticNeighborhoodEndpointCursorExpired,
            stale=SpatialSemanticNeighborhoodEndpointCursorStale,
        )


class AppSpatialSemanticNeighborhoodPageCompositionTests(unittest.TestCase):
    def test_composition_delegates_exact_query_and_closes_provider_provenance(self) -> None:
        endpoint = AppSpatialSemanticNeighborhoodEndpoint(
            storage_provider=_spatial_storage(Path("/tmp/spatial-v2-composition-test"), None),
            app_home=Path("/tmp/spatial-v2-composition-test"),
            plugin_source_roots=(),
        )
        service = _V2Service()
        endpoint._v2_service = service

        projection = endpoint.paged_query(
            focus_session_id=_id(1),
            focus_turn_id=_id(2),
            page_size=24,
            cursor=None,
            caller_coordinate="local-node:composition-a",
        )

        self.assertEqual(projection.schema_id, "spatial.semantic_neighborhood.v2")
        self.assertEqual(projection.conversation_watermark, 42)
        self.assertEqual(projection.edges[0].rank, 1)
        self.assertEqual(len(service.queries), 1)
        query = service.queries[0]
        self.assertEqual(query.focus_session_id, _id(1))
        self.assertEqual(query.focus_turn_id, _id(2))
        self.assertEqual(query.page_size, 24)
        self.assertIsNone(query.cursor)
        self.assertEqual(query.command_origin, "local.http")
        self.assertEqual(query.caller_coordinate, "local-node:composition-a")

        service.provider_plugin_id = "ai.example.forged"
        with self.assertRaises(SpatialSemanticNeighborhoodEndpointUnavailable):
            endpoint.paged_query(
                focus_session_id=_id(1),
                focus_turn_id=None,
                page_size=None,
                cursor="sp2.opaque.cursor",
                caller_coordinate="local-node:composition-b",
            )

    def test_composition_maps_cursor_expiry_and_staleness(self) -> None:
        endpoint = AppSpatialSemanticNeighborhoodEndpoint(
            storage_provider=_spatial_storage(
                Path("/tmp/spatial-v2-cursor-composition-test"), None
            ),
            app_home=Path("/tmp/spatial-v2-cursor-composition-test"),
            plugin_source_roots=(),
        )
        assert_cursor_errors(
            self,
            endpoint,
            (
                (
                    SpatialSemanticNeighborhoodV2CursorExpired,
                    SpatialSemanticNeighborhoodEndpointCursorExpired,
                ),
                (
                    SpatialSemanticNeighborhoodV2CursorStale,
                    SpatialSemanticNeighborhoodEndpointCursorStale,
                ),
            ),
        )


def _route_app(
    endpoint: object,
    *,
    allowed: bool = True,
    authority_scope: str = "local-node:test",
) -> object:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=_AuthorityVerifier(
                allowed,
                authority_scope=authority_scope,
            ),
            spatial_semantic_neighborhood_endpoint=endpoint,
        )
    )


_route = PageRoute(PATH, AUTHORIZATION, _route_app)


class _AuthorityVerifier:
    def __init__(self, allowed: bool, *, authority_scope: str) -> None:
        self._allowed = allowed
        self._authority_scope = authority_scope

    def verify(
        self,
        *,
        authorization_header: str | None,
    ) -> LocalHttpCommandAuthorityDecision:
        return LocalHttpCommandAuthorityDecision(
            allowed=self._allowed,
            reason="allowed" if self._allowed else "authority rejected",
            authority_scope=self._authority_scope if self._allowed else None,
        )


class _Endpoint:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def paged_query(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        page_size: int | None,
        cursor: str | None,
        caller_coordinate: str,
    ) -> SpatialSemanticNeighborhoodPageProjection:
        self.calls.append(
            {
                "focus_session_id": focus_session_id,
                "focus_turn_id": focus_turn_id,
                "page_size": page_size,
                "cursor": cursor,
                "caller_coordinate": caller_coordinate,
            }
        )
        return SpatialSemanticNeighborhoodPageProjection(
            schema_id="spatial.semantic_neighborhood.v2",
            state="ready",
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            conversation_watermark=42,
            provider_id="ai.branespace.spatial.local_lexical.neighborhood_v2",
            provider_plugin_id="ai.branespace.spatial.local_lexical",
            provider_capability_name="spatial.semantic_neighborhood.rank",
            candidate_snapshot_truncated=False,
            next_cursor=None if cursor is not None else "sp2.next.cursor",
            nodes=(
                SpatialSemanticNeighborhoodNodeProjection(
                    brane_id=_id(10),
                    session_id=focus_session_id,
                    turn_id=focus_turn_id or _id(2),
                    role="user",
                    title="Focus",
                    summary="Whole conversation focus",
                    created_at="2026-08-31T12:00:00.000Z",
                    source_event_sequence=40,
                    is_focus=True,
                ),
                SpatialSemanticNeighborhoodNodeProjection(
                    brane_id=_id(20),
                    session_id=_id(3),
                    turn_id=_id(4),
                    role="assistant",
                    title="Related",
                    summary="Diversified result",
                    created_at="2026-08-31T12:00:01.000Z",
                    source_event_sequence=42,
                    is_focus=False,
                ),
            ),
            edges=(
                SpatialSemanticNeighborhoodEdgeProjection(
                    source_brane_id=_id(10),
                    target_brane_id=_id(20),
                    kind="semantic_similarity",
                    score=0.875,
                    rank=1 if cursor is None else 256,
                ),
            ),
        )


class _V2Service:
    def __init__(self) -> None:
        self.queries: list[object] = []
        self.provider_plugin_id = "ai.branespace.spatial.local_lexical"

    def paged_query(self, query: object) -> SpatialSemanticNeighborhoodV2Result:
        self.queries.append(query)
        return SpatialSemanticNeighborhoodV2Result(
            schema_id="spatial.semantic_neighborhood.v2",
            schema_version=2,
            state="ready",
            reason_code=None,
            reason=None,
            focus_session_id=query.focus_session_id,
            focus_turn_id=query.focus_turn_id,
            conversation_watermark=42,
            provider=SpatialSemanticNeighborhoodProvider(
                provider_id="ai.branespace.spatial.local_lexical.neighborhood_v2",
                provider_plugin_id=self.provider_plugin_id,
                capability_name="spatial.semantic_neighborhood.rank",
            ),
            candidate_snapshot_truncated=False,
            next_cursor="sp2.next.cursor",
            nodes=(
                SpatialSemanticNeighborhoodNode(
                    brane_id=_id(10),
                    session_id=query.focus_session_id,
                    turn_id=query.focus_turn_id or _id(2),
                    role="user",
                    title="Focus",
                    summary="Whole conversation focus",
                    created_at="2026-08-31T12:00:00.000Z",
                    source_event_sequence=40,
                    is_focus=True,
                ),
                SpatialSemanticNeighborhoodNode(
                    brane_id=_id(20),
                    session_id=_id(3),
                    turn_id=_id(4),
                    role="assistant",
                    title="Related",
                    summary="Diversified result",
                    created_at="2026-08-31T12:00:01.000Z",
                    source_event_sequence=42,
                    is_focus=False,
                ),
            ),
            edges=(
                SpatialSemanticNeighborhoodEdge(
                    source_brane_id=_id(10),
                    target_brane_id=_id(20),
                    kind="semantic_similarity",
                    score=0.875,
                    rank=1,
                ),
            ),
        )


def _id(value: int) -> str:
    return str(uuid.UUID(int=value))


if __name__ == "__main__":
    unittest.main()
