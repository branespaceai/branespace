from __future__ import annotations

import unittest
import uuid
from pathlib import Path

from branespace.app.server.features.spatial_semantic_record_neighborhoods import (
    AppSpatialSemanticRecordNeighborhoodEndpoint,
)
from branespace.app.services.relevance.record_neighborhoods import (
    SpatialSemanticRecord,
    SpatialSemanticRecordEdge,
    SpatialSemanticRecordNeighborhoodProvider,
    SpatialSemanticRecordNeighborhoodV2CursorExpired,
    SpatialSemanticRecordNeighborhoodV2CursorStale,
    SpatialSemanticRecordNeighborhoodV2Result,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.relevance.spatial_semantic_record_neighborhoods.contracts import (
    SpatialSemanticRecordEdgeProjection,
    SpatialSemanticRecordNeighborhoodEndpointConflict,
    SpatialSemanticRecordNeighborhoodEndpointCursorExpired,
    SpatialSemanticRecordNeighborhoodEndpointCursorStale,
    SpatialSemanticRecordNeighborhoodEndpointDenied,
    SpatialSemanticRecordNeighborhoodEndpointNotFound,
    SpatialSemanticRecordNeighborhoodEndpointUnavailable,
    SpatialSemanticRecordNeighborhoodPageProjection,
    SpatialSemanticRecordProjection,
)
from tests.integration.spatial.page_assertions import PageRoute, assert_cursor_errors
from tests.support.conversations.fixtures import ProjectionOnlyStorage
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService
from tests.support.http.local_server import LocalHttpTestCase

PATH = "/api/v1/spatial-semantic-record-neighborhoods/paged-query"
AUTHORIZATION = {"Authorization": "Bearer spatial-record-page-test"}
CORPUS_WATERMARK = "sha256:" + "9" * 64


class HttpSpatialSemanticRecordNeighborhoodPageTests(LocalHttpTestCase):
    def test_initial_and_continuation_are_authority_bound_closed_pages(self) -> None:
        endpoint = _Endpoint()
        client = self.client(_app(endpoint, authority_scope="local-node:record-a"))
        for body in _route.assert_pages(
            self,
            client,
            endpoint,
            turn=None,
            caller="local-node:record-a",
            forbidden=("semantic_text", "authority_scope", "caller_coordinate"),
        ):
            self.assertEqual(body["schema_id"], "spatial.semantic_record_neighborhood.v2")
            self.assertEqual(body["domain_record_corpus_watermark"], CORPUS_WATERMARK)

    def test_exact_forms_bounds_and_verified_scopes_are_preserved(self) -> None:
        endpoint = _Endpoint()
        _route.assert_scopes(self, endpoint)
        endpoint.calls.clear()
        _route.assert_rejections(self, endpoint, forbidden_key="record_type_id")

    def test_endpoint_failures_are_typed_and_sanitized(self) -> None:
        _route.assert_errors(
            self,
            _Endpoint,
            subject="Spatial semantic-record",
            not_found=SpatialSemanticRecordNeighborhoodEndpointNotFound,
            conflict=SpatialSemanticRecordNeighborhoodEndpointConflict,
            denied=SpatialSemanticRecordNeighborhoodEndpointDenied,
            unavailable=SpatialSemanticRecordNeighborhoodEndpointUnavailable,
            expired=SpatialSemanticRecordNeighborhoodEndpointCursorExpired,
            stale=SpatialSemanticRecordNeighborhoodEndpointCursorStale,
        )


class AppSpatialSemanticRecordNeighborhoodPageCompositionTests(unittest.TestCase):
    def test_composition_passes_exact_caller_and_closes_provider_provenance(self) -> None:
        endpoint = AppSpatialSemanticRecordNeighborhoodEndpoint(
            storage_provider=ProjectionOnlyStorage(),
            app_home=Path("/tmp/spatial-record-v2-composition-test"),
            plugin_source_roots=(),
        )
        service = _V2Service()
        endpoint._v2_service = service

        projection = endpoint.paged_query(
            focus_session_id=_id(1),
            focus_turn_id=_id(2),
            page_size=24,
            cursor=None,
            caller_coordinate="local-node:composition",
        )

        self.assertEqual(projection.schema_id, "spatial.semantic_record_neighborhood.v2")
        self.assertEqual(projection.domain_record_corpus_watermark, CORPUS_WATERMARK)
        query = service.queries[0]
        self.assertEqual(query.command_origin, "local.http")
        self.assertEqual(query.caller_coordinate, "local-node:composition")
        self.assertEqual(query.page_size, 24)

        service.provider_plugin_id = "ai.example.forged"
        with self.assertRaises(SpatialSemanticRecordNeighborhoodEndpointUnavailable):
            endpoint.paged_query(
                focus_session_id=_id(1),
                focus_turn_id=None,
                page_size=None,
                cursor="sp2.opaque.cursor",
                caller_coordinate="local-node:composition",
            )

    def test_composition_maps_cursor_expiry_and_staleness(self) -> None:
        endpoint = AppSpatialSemanticRecordNeighborhoodEndpoint(
            storage_provider=ProjectionOnlyStorage(),
            app_home=Path("/tmp/spatial-record-v2-cursor-composition-test"),
            plugin_source_roots=(),
        )
        assert_cursor_errors(
            self,
            endpoint,
            (
                (
                    SpatialSemanticRecordNeighborhoodV2CursorExpired,
                    SpatialSemanticRecordNeighborhoodEndpointCursorExpired,
                ),
                (
                    SpatialSemanticRecordNeighborhoodV2CursorStale,
                    SpatialSemanticRecordNeighborhoodEndpointCursorStale,
                ),
            ),
        )


def _app(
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
            local_http_command_authority_verifier=FakeAuthorityVerifier(
                allowed=allowed,
                authority_scope=authority_scope if allowed else None,
            ),
            spatial_semantic_record_neighborhood_endpoint=endpoint,
        )
    )


_route = PageRoute(PATH, AUTHORIZATION, _app)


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
    ) -> SpatialSemanticRecordNeighborhoodPageProjection:
        self.calls.append(
            {
                "focus_session_id": focus_session_id,
                "focus_turn_id": focus_turn_id,
                "page_size": page_size,
                "cursor": cursor,
                "caller_coordinate": caller_coordinate,
            }
        )
        return _projection(
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            rank=1 if cursor is None else 256,
            next_cursor=None if cursor is not None else "sp2.next.cursor",
        )


class _V2Service:
    def __init__(self) -> None:
        self.queries: list[object] = []
        self.provider_plugin_id = "ai.branespace.spatial.local_lexical"

    def paged_query(self, query: object) -> SpatialSemanticRecordNeighborhoodV2Result:
        self.queries.append(query)
        return SpatialSemanticRecordNeighborhoodV2Result(
            schema_id="spatial.semantic_record_neighborhood.v2",
            schema_version=2,
            state="ready",
            reason_code=None,
            reason=None,
            focus_session_id=query.focus_session_id,
            focus_turn_id=query.focus_turn_id,
            conversation_watermark=40,
            domain_record_corpus_watermark=CORPUS_WATERMARK,
            provider=SpatialSemanticRecordNeighborhoodProvider(
                provider_id="ai.branespace.spatial.local_lexical.semantic_record_v2",
                provider_plugin_id=self.provider_plugin_id,
                capability_name="spatial.semantic_record_neighborhood.rank",
            ),
            candidate_snapshot_truncated=False,
            next_cursor="sp2.next.cursor",
            records=(_record(),),
            edges=(_edge(rank=1),),
        )


def _projection(
    *,
    focus_session_id: str,
    focus_turn_id: str | None,
    rank: int,
    next_cursor: str | None,
) -> SpatialSemanticRecordNeighborhoodPageProjection:
    record = _record()
    edge = _edge(rank=rank)
    return SpatialSemanticRecordNeighborhoodPageProjection(
        schema_id="spatial.semantic_record_neighborhood.v2",
        state="ready",
        focus_session_id=focus_session_id,
        focus_turn_id=focus_turn_id,
        conversation_watermark=40,
        domain_record_corpus_watermark=CORPUS_WATERMARK,
        provider_id="ai.branespace.spatial.local_lexical.semantic_record_v2",
        provider_plugin_id="ai.branespace.spatial.local_lexical",
        provider_capability_name="spatial.semantic_record_neighborhood.rank",
        candidate_snapshot_truncated=False,
        next_cursor=next_cursor,
        records=(
            SpatialSemanticRecordProjection(
                record_type_id=record.record_type_id,
                record_id=record.record_id,
                revision=record.revision,
                version_brane_id=record.version_brane_id,
                label=record.label,
                summary=record.summary,
                updated_at=record.updated_at,
                source_event_sequence=record.source_event_sequence,
            ),
        ),
        edges=(
            SpatialSemanticRecordEdgeProjection(
                source_brane_id=edge.source_brane_id,
                target_record_type_id=edge.target_record_type_id,
                target_record_id=edge.target_record_id,
                target_revision=edge.target_revision,
                kind=edge.kind,
                score=edge.score,
                rank=edge.rank,
            ),
        ),
    )


def _record() -> SpatialSemanticRecord:
    return SpatialSemanticRecord(
        record_type_id="example.neutral_record.v1",
        record_id=_record_id(20),
        revision=2,
        version_brane_id=_id(21),
        label="Neutral record",
        summary="Bounded summary",
        updated_at="2026-08-31T10:00:00Z",
        source_event_sequence=39,
    )


def _edge(*, rank: int) -> SpatialSemanticRecordEdge:
    return SpatialSemanticRecordEdge(
        source_brane_id=_id(10),
        target_record_type_id="example.neutral_record.v1",
        target_record_id=_record_id(20),
        target_revision=2,
        kind="semantic_similarity",
        score=0.875,
        rank=rank,
    )


def _id(value: int) -> str:
    return str(uuid.UUID(int=value))


def _record_id(value: int) -> str:
    return f"00000000-0000-4000-8000-{value:012x}"


if __name__ == "__main__":
    unittest.main()
