from __future__ import annotations

import unittest
import uuid

from fastapi.testclient import TestClient

from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.relevance.spatial_semantic_record_neighborhoods.contracts import (
    SpatialSemanticRecordEdgeProjection,
    SpatialSemanticRecordNeighborhoodProjection,
    SpatialSemanticRecordProjection,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService

_PATH = "/api/v1/spatial-semantic-record-neighborhoods/query"
_AUTHORIZATION = {"Authorization": "Bearer spatial-record-test"}
_CORPUS_WATERMARK = "sha256:" + "9" * 64


class HttpSpatialSemanticRecordNeighborhoodTests(unittest.TestCase):
    def test_query_returns_closed_no_store_typed_record_projection(self) -> None:
        endpoint = _Endpoint()
        response = TestClient(_app(endpoint)).post(
            _PATH,
            headers=_AUTHORIZATION,
            json={"focus_session_id": _id(1), "max_neighbors": 3},
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            endpoint.calls,
            [
                {
                    "focus_session_id": _id(1),
                    "focus_turn_id": None,
                    "max_neighbors": 3,
                }
            ],
        )
        self.assertEqual(
            response.json(),
            {
                "schema_id": "spatial.semantic_record_neighborhood.v1",
                "state": "ready",
                "focus_session_id": _id(1),
                "focus_turn_id": None,
                "conversation_watermark": 40,
                "domain_record_corpus_watermark": _CORPUS_WATERMARK,
                "provider_id": "ai.branespace.spatial.local_lexical.semantic_record",
                "provider_plugin_id": "ai.branespace.spatial.local_lexical",
                "provider_capability_name": "spatial.semantic_record_neighborhood.rank",
                "truncated": False,
                "records": [
                    {
                        "record_type_id": "example.neutral_record.v1",
                        "record_id": _record_id(20),
                        "revision": 2,
                        "version_brane_id": _id(21),
                        "label": "Neutral record",
                        "summary": "Bounded summary",
                        "updated_at": "2026-08-29T10:00:00Z",
                        "source_event_sequence": 39,
                    }
                ],
                "edges": [
                    {
                        "source_brane_id": _id(10),
                        "target_record_type_id": "example.neutral_record.v1",
                        "target_record_id": _record_id(20),
                        "target_revision": 2,
                        "kind": "semantic_similarity",
                        "score": 0.875,
                        "rank": 1,
                    }
                ],
            },
        )
        encoded = response.content.decode("utf-8")
        self.assertNotIn("declaration_digest", encoded)
        self.assertNotIn("content_object_id", encoded)
        self.assertNotIn("semantic_text", encoded)

    def test_explicit_null_turn_and_client_provider_choice_are_rejected(self) -> None:
        endpoint = _Endpoint()
        client = TestClient(_app(endpoint))
        for payload in (
            {"focus_session_id": _id(1), "focus_turn_id": None},
            {
                "focus_session_id": _id(1),
                "provider_id": "ai.example.untrusted",
            },
        ):
            with self.subTest(payload=payload):
                response = client.post(
                    _PATH,
                    headers=_AUTHORIZATION,
                    json=payload,
                )
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(endpoint.calls, [])


def _app(endpoint: object) -> object:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=FakeAuthorityVerifier(),
            spatial_semantic_record_neighborhood_endpoint=endpoint,
        )
    )


class _Endpoint:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def query(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        max_neighbors: int,
    ) -> SpatialSemanticRecordNeighborhoodProjection:
        self.calls.append(
            {
                "focus_session_id": focus_session_id,
                "focus_turn_id": focus_turn_id,
                "max_neighbors": max_neighbors,
            }
        )
        return SpatialSemanticRecordNeighborhoodProjection(
            schema_id="spatial.semantic_record_neighborhood.v1",
            state="ready",
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            conversation_watermark=40,
            domain_record_corpus_watermark=_CORPUS_WATERMARK,
            provider_id="ai.branespace.spatial.local_lexical.semantic_record",
            provider_plugin_id="ai.branespace.spatial.local_lexical",
            provider_capability_name="spatial.semantic_record_neighborhood.rank",
            truncated=False,
            records=(
                SpatialSemanticRecordProjection(
                    record_type_id="example.neutral_record.v1",
                    record_id=_record_id(20),
                    revision=2,
                    version_brane_id=_id(21),
                    label="Neutral record",
                    summary="Bounded summary",
                    updated_at="2026-08-29T10:00:00Z",
                    source_event_sequence=39,
                ),
            ),
            edges=(
                SpatialSemanticRecordEdgeProjection(
                    source_brane_id=_id(10),
                    target_record_type_id="example.neutral_record.v1",
                    target_record_id=_record_id(20),
                    target_revision=2,
                    kind="semantic_similarity",
                    score=0.875,
                    rank=1,
                ),
            ),
        )


def _id(value: int) -> str:
    return str(uuid.UUID(int=value))


def _record_id(value: int) -> str:
    return f"00000000-0000-4000-8000-{value:012x}"


if __name__ == "__main__":
    unittest.main()
