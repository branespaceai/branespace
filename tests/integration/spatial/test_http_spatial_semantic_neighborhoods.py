from __future__ import annotations

import unittest
import uuid
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.server.features.spatial_semantic_neighborhoods import (
    AppSpatialSemanticNeighborhoodEndpoint,
)
from branespace.app.services.relevance.spatial_neighborhoods import (
    SpatialSemanticNeighborhoodProvider,
    SpatialSemanticNeighborhoodResult,
)
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.relevance.spatial_semantic_neighborhoods.contracts import (
    SpatialSemanticNeighborhoodEdgeProjection,
    SpatialSemanticNeighborhoodEndpointUnavailable,
    SpatialSemanticNeighborhoodNodeProjection,
    SpatialSemanticNeighborhoodProjection,
)
from tests.integration.spatial.spatial_adversarial_fixtures import _spatial_storage
from tests.support.http.fakes import StaticStatusService

PATH = "/api/v1/spatial-semantic-neighborhoods/query"
AUTHORIZATION = {"Authorization": "Bearer spatial-test"}


class HttpSpatialSemanticNeighborhoodTests(unittest.TestCase):
    def test_query_returns_closed_no_store_projection_with_canonical_message_ids(self) -> None:
        endpoint = _Endpoint()
        response = TestClient(_route_app(endpoint)).post(
            PATH,
            headers=AUTHORIZATION,
            json={
                "focus_session_id": _id(1),
                "focus_turn_id": _id(2),
                "max_neighbors": 3,
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            endpoint.calls,
            [
                {
                    "focus_session_id": _id(1),
                    "focus_turn_id": _id(2),
                    "max_neighbors": 3,
                }
            ],
        )
        body = response.json()
        self.assertEqual(body["schema_id"], "spatial.semantic_neighborhood.v1")
        self.assertEqual(body["provider_id"], "ai.branespace.spatial.local_lexical.default")
        self.assertEqual(body["nodes"][0]["brane_id"], _id(10))
        self.assertEqual(body["edges"][0]["score"], 0.875)
        encoded = response.content.decode("utf-8")
        for forbidden in (
            "content_object_id",
            "embedding",
            "vector",
            "coordinates",
            "generated_at",
            "private corpus",
        ):
            self.assertNotIn(forbidden, encoded)

    def test_authority_precedes_body_validation_and_unavailability_is_typed(self) -> None:
        denied_endpoint = _Endpoint()
        denied = TestClient(_route_app(denied_endpoint, allowed=False)).post(
            PATH,
            headers=AUTHORIZATION,
            content='{"private-sentinel":"raw"}',
        )
        self.assertEqual(denied.status_code, 401, denied.text)
        self.assertEqual(denied.headers["cache-control"], "no-store")
        self.assertNotIn("private-sentinel", denied.text)
        self.assertEqual(denied_endpoint.calls, [])

        unavailable = TestClient(_route_app(_UnavailableEndpoint())).post(
            PATH,
            headers=AUTHORIZATION,
            json={"focus_session_id": _id(1), "max_neighbors": 12},
        )
        self.assertEqual(unavailable.status_code, 503, unavailable.text)
        self.assertEqual(unavailable.headers["cache-control"], "no-store")
        self.assertEqual(
            unavailable.json(),
            {"detail": "Spatial semantic-neighborhood provider is unavailable."},
        )

    def test_query_is_bounded_and_does_not_accept_a_provider_choice(self) -> None:
        endpoint = _Endpoint()
        client = TestClient(_route_app(endpoint))
        response = client.post(
            PATH,
            headers=AUTHORIZATION,
            json={
                "focus_session_id": _id(1),
                "max_neighbors": 12,
                "provider_id": "private-sentinel",
            },
        )
        oversized = client.post(
            PATH,
            headers=AUTHORIZATION,
            content="{" + " " * 2_000,
        )

        self.assertEqual(response.status_code, 422, response.text)
        self.assertNotIn("private-sentinel", response.text)
        self.assertEqual(oversized.status_code, 413, oversized.text)
        self.assertEqual(endpoint.calls, [])
        for rejected in (response, oversized):
            self.assertEqual(rejected.headers["cache-control"], "no-store")

    def test_http_fails_closed_on_missing_or_unexpected_provider_provenance(self) -> None:
        for provider_plugin_id in (None, "ai.example.forged-spatial-provider"):
            with self.subTest(provider_plugin_id=provider_plugin_id):
                endpoint = AppSpatialSemanticNeighborhoodEndpoint(
                    storage_provider=_spatial_storage(
                        Path("/tmp/spatial-provider-provenance-test"), None
                    ),
                    app_home=Path("/tmp/spatial-provider-provenance-test"),
                    plugin_source_roots=(),
                )
                endpoint._service = _ProviderProvenanceService(provider_plugin_id)
                response = TestClient(_route_app(endpoint)).post(
                    PATH,
                    headers=AUTHORIZATION,
                    json={"focus_session_id": _id(1), "max_neighbors": 12},
                )

                self.assertEqual(response.status_code, 503, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(
                    response.json(),
                    {"detail": "Spatial semantic-neighborhood provider is unavailable."},
                )
                self.assertNotIn(str(provider_plugin_id), response.text)

    def test_http_preserves_valid_early_empty_and_sanitizes_provider_deadline(self) -> None:
        endpoint = AppSpatialSemanticNeighborhoodEndpoint(
            storage_provider=_spatial_storage(Path("/tmp/spatial-empty-and-deadline-test"), None),
            app_home=Path("/tmp/spatial-empty-and-deadline-test"),
            plugin_source_roots=(),
        )
        endpoint._service = _ProviderProvenanceService(
            "ai.branespace.spatial.local_lexical",
            state="empty",
            reason_code="no_cross_session_candidates",
        )
        empty = TestClient(_route_app(endpoint)).post(
            PATH,
            headers=AUTHORIZATION,
            json={"focus_session_id": _id(1), "max_neighbors": 12},
        )

        self.assertEqual(empty.status_code, 200, empty.text)
        self.assertEqual(empty.headers["cache-control"], "no-store")
        self.assertEqual(empty.json()["state"], "empty")
        self.assertEqual(
            empty.json()["provider_plugin_id"],
            "ai.branespace.spatial.local_lexical",
        )
        self.assertEqual(empty.json()["edges"], [])

        endpoint._service = _ProviderProvenanceService(
            None,
            state="unavailable",
            reason_code="provider_deadline_exceeded",
        )
        unavailable = TestClient(_route_app(endpoint)).post(
            PATH,
            headers=AUTHORIZATION,
            json={"focus_session_id": _id(1), "max_neighbors": 12},
        )

        self.assertEqual(unavailable.status_code, 503, unavailable.text)
        self.assertEqual(unavailable.headers["cache-control"], "no-store")
        self.assertEqual(
            unavailable.json(),
            {"detail": "Spatial semantic-neighborhood provider is unavailable."},
        )
        self.assertNotIn("deadline", unavailable.text.casefold())


def _route_app(endpoint: object, *, allowed: bool = True) -> object:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=_AuthorityVerifier(allowed),
            spatial_semantic_neighborhood_endpoint=endpoint,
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
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def query(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        max_neighbors: int,
    ) -> SpatialSemanticNeighborhoodProjection:
        self.calls.append(
            {
                "focus_session_id": focus_session_id,
                "focus_turn_id": focus_turn_id,
                "max_neighbors": max_neighbors,
            }
        )
        return SpatialSemanticNeighborhoodProjection(
            schema_id="spatial.semantic_neighborhood.v1",
            state="ready",
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            source_watermark=42,
            provider_id="ai.branespace.spatial.local_lexical.default",
            provider_plugin_id="ai.branespace.spatial.local_lexical",
            provider_capability_name="spatial.semantic_neighborhood.rank",
            truncated=False,
            nodes=(
                SpatialSemanticNeighborhoodNodeProjection(
                    brane_id=_id(10),
                    session_id=focus_session_id,
                    turn_id=focus_turn_id or _id(2),
                    role="user",
                    title="Focus",
                    summary="John von Neumann",
                    created_at="2026-08-24T12:00:00.000Z",
                    source_event_sequence=40,
                    is_focus=True,
                ),
                SpatialSemanticNeighborhoodNodeProjection(
                    brane_id=_id(20),
                    session_id=_id(3),
                    turn_id=_id(4),
                    role="assistant",
                    title="Related",
                    summary="Neumann architecture",
                    created_at="2026-08-24T12:00:01.000Z",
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
                    rank=1,
                ),
            ),
        )


class _UnavailableEndpoint:
    def query(self, **_: object) -> SpatialSemanticNeighborhoodProjection:
        raise SpatialSemanticNeighborhoodEndpointUnavailable


class _ProviderProvenanceService:
    def __init__(
        self,
        provider_plugin_id: str | None,
        *,
        state: str = "ready",
        reason_code: str | None = None,
    ) -> None:
        self._provider_plugin_id = provider_plugin_id
        self._state = state
        self._reason_code = reason_code

    def query(self, query: object) -> SpatialSemanticNeighborhoodResult:
        return SpatialSemanticNeighborhoodResult(
            schema_id="spatial.semantic_neighborhood.v1",
            schema_version=1,
            state=self._state,
            reason_code=self._reason_code,
            reason=(
                None if self._reason_code is None else "Private transport-neutral service reason."
            ),
            focus_session_id=query.focus_session_id,
            focus_turn_id=query.focus_turn_id,
            source_watermark=42,
            provider=SpatialSemanticNeighborhoodProvider(
                provider_id="ai.branespace.spatial.local_lexical.default",
                provider_plugin_id=self._provider_plugin_id,
                capability_name="spatial.semantic_neighborhood.rank",
            ),
            truncated=False,
            nodes=(),
            edges=(),
        )


def _id(value: int) -> str:
    return str(uuid.UUID(int=value))


if __name__ == "__main__":
    unittest.main()
