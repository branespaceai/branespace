from __future__ import annotations

import unittest
import uuid
from pathlib import Path
from unittest.mock import Mock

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

        initial = client.post(
            PATH,
            headers=AUTHORIZATION,
            json={"focus_session_id": _id(1), "page_size": 24},
        )
        continuation = client.post(
            PATH,
            headers=AUTHORIZATION,
            json={"focus_session_id": _id(1), "cursor": "sp2.opaque.cursor"},
        )

        for response, expected_rank in ((initial, 1), (continuation, 256)):
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
            body = response.json()
            self.assertEqual(body["schema_id"], "spatial.semantic_record_neighborhood.v2")
            self.assertEqual(body["domain_record_corpus_watermark"], CORPUS_WATERMARK)
            self.assertFalse(body["candidate_snapshot_truncated"])
            self.assertEqual(body["edges"][0]["rank"], expected_rank)
            encoded = response.content.decode("utf-8")
            for forbidden in (
                "provider_snapshot_id",
                "snapshot_generation",
                "semantic_text",
                "authority_scope",
                "caller_coordinate",
            ):
                self.assertNotIn(forbidden, encoded)
        self.assertEqual(
            endpoint.calls,
            [
                {
                    "focus_session_id": _id(1),
                    "focus_turn_id": None,
                    "page_size": 24,
                    "cursor": None,
                    "caller_coordinate": "local-node:record-a",
                },
                {
                    "focus_session_id": _id(1),
                    "focus_turn_id": None,
                    "page_size": None,
                    "cursor": "sp2.opaque.cursor",
                    "caller_coordinate": "local-node:record-a",
                },
            ],
        )

    def test_exact_forms_bounds_and_verified_scopes_are_preserved(self) -> None:
        endpoint = _Endpoint()
        first = self.client(_app(endpoint, authority_scope="local-node:first")).post(
            PATH,
            headers=AUTHORIZATION,
            json={"focus_session_id": _id(1), "page_size": 12},
        )
        second = self.client(_app(endpoint, authority_scope="local-node:second")).post(
            PATH,
            headers=AUTHORIZATION,
            json={"focus_session_id": _id(1), "page_size": 12},
        )
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(
            [call["caller_coordinate"] for call in endpoint.calls],
            ["local-node:first", "local-node:second"],
        )

        endpoint.calls.clear()
        client = self.client(_app(endpoint))
        for payload in (
            {"focus_session_id": _id(1)},
            {"focus_session_id": _id(1), "page_size": 12, "cursor": "opaque"},
            {"focus_session_id": _id(1), "cursor": None},
            {"focus_session_id": _id(1), "focus_turn_id": None, "page_size": 12},
            {"focus_session_id": _id(1), "page_size": 25},
            {
                "focus_session_id": _id(1),
                "page_size": 12,
                "record_type_id": "private-sentinel",
            },
        ):
            with self.subTest(payload=payload):
                response = client.post(PATH, headers=AUTHORIZATION, json=payload)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("private-sentinel", response.text)
        oversized = client.post(PATH, headers=AUTHORIZATION, content="{" + " " * 2_000)
        self.assertEqual(oversized.status_code, 413, oversized.text)
        self.assertEqual(oversized.headers["cache-control"], "no-store")
        duplicate = client.post(
            PATH,
            headers=AUTHORIZATION,
            content=('{"focus_session_id":"' + _id(1) + '","page_size":12,"page_size":13}'),
        )
        self.assertEqual(duplicate.status_code, 400, duplicate.text)
        self.assertEqual(duplicate.headers["cache-control"], "no-store")

        denied = self.client(_app(endpoint, allowed=False)).post(
            PATH,
            headers=AUTHORIZATION,
            content='{"private-sentinel":"raw"}',
        )
        self.assertEqual(denied.status_code, 401, denied.text)
        self.assertEqual(denied.headers["cache-control"], "no-store")
        self.assertNotIn("private-sentinel", denied.text)
        self.assertEqual(endpoint.calls, [])

    def test_endpoint_failures_are_typed_and_sanitized(self) -> None:
        cases = (
            (
                SpatialSemanticRecordNeighborhoodEndpointNotFound,
                404,
                "Spatial focus session or completed turn was not found.",
            ),
            (
                SpatialSemanticRecordNeighborhoodEndpointConflict,
                422,
                "Spatial semantic-record query was rejected.",
            ),
            (
                SpatialSemanticRecordNeighborhoodEndpointDenied,
                403,
                "Spatial semantic-record authority was denied.",
            ),
            (
                SpatialSemanticRecordNeighborhoodEndpointUnavailable,
                503,
                "Spatial semantic-record provider is unavailable.",
            ),
            (
                SpatialSemanticRecordNeighborhoodEndpointCursorExpired,
                409,
                "Spatial semantic-record cursor has expired.",
            ),
            (
                SpatialSemanticRecordNeighborhoodEndpointCursorStale,
                409,
                "Spatial semantic-record cursor is stale.",
            ),
        )
        endpoint = Mock(spec_set=_Endpoint)
        client = self.client(_app(endpoint))
        for exception_type, status, detail in cases:
            with self.subTest(exception_type=exception_type):
                endpoint.paged_query.reset_mock()
                endpoint.paged_query.side_effect = exception_type("private-sentinel")
                response = client.post(
                    PATH,
                    headers=AUTHORIZATION,
                    json={"focus_session_id": _id(1), "page_size": 12},
                )
                endpoint.paged_query.assert_called_once()
                self.assertEqual(response.status_code, status, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(response.json(), {"detail": detail})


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
        for service_exception, endpoint_exception in (
            (
                SpatialSemanticRecordNeighborhoodV2CursorExpired,
                SpatialSemanticRecordNeighborhoodEndpointCursorExpired,
            ),
            (
                SpatialSemanticRecordNeighborhoodV2CursorStale,
                SpatialSemanticRecordNeighborhoodEndpointCursorStale,
            ),
        ):
            with self.subTest(service_exception=service_exception):
                endpoint._v2_service = _FailingV2Service(service_exception)
                with self.assertRaises(endpoint_exception):
                    endpoint.paged_query(
                        focus_session_id=_id(1),
                        focus_turn_id=None,
                        page_size=None,
                        cursor="sp2.opaque.cursor",
                        caller_coordinate="local-node:cursor-test",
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


class _FailingV2Service:
    def __init__(self, exception_type: type[Exception]) -> None:
        self._exception_type = exception_type

    def paged_query(self, query: object) -> SpatialSemanticRecordNeighborhoodV2Result:
        raise self._exception_type("private-sentinel")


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
