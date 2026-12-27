from __future__ import annotations

import copy
import unittest

from fastapi.testclient import TestClient

from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.surfaces.http.features.relevance.relevance_federation.contracts import (
    RelevanceFederationEndpointProjection,
)
from tests.contract.relevance._query_v1_test_support import _response
from tests.integration.relevance.federation.test_http import (
    AUTHORIZATION,
    FOCUS_SESSION_ID,
    PATH,
    _Endpoint,
    _projection,
    _route_app,
)


def _scored_projection() -> dict[str, object]:
    payload = copy.deepcopy(to_json_compatible(_projection().payload))
    payload["results"][0]["contributions"][0]["score_details"] = {
        **_response()["claims"][0]["score"],
        "value": "0.64",
        "metric": "cosine_similarity",
    }
    return payload


class RelevanceFederationScoreDetailsHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.endpoint = _Endpoint(_projection())
        self.client = self.enterContext(TestClient(_route_app(self.endpoint)))

    def _query(self, payload: dict[str, object]):
        self.endpoint._projection = RelevanceFederationEndpointProjection(payload=payload)
        self.endpoint.calls.clear()
        response = self.client.post(
            PATH,
            headers=AUTHORIZATION,
            json={"focus_session_id": FOCUS_SESSION_ID, "max_results": 4},
        )
        self.assertEqual(len(self.endpoint.calls), 1)
        return response

    def test_original_cosine_descriptor_survives_http_without_changing_fused_rank(self) -> None:
        for value in ("-1", "-0.25", "0", "0.64", "1"):
            with self.subTest(value=value):
                payload = _scored_projection()
                details = payload["results"][0]["contributions"][0]["score_details"]
                details["value"] = value

                response = self._query(payload)

                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                result = response.json()["results"][0]
                self.assertEqual(result["rank"], 1)
                self.assertNotIn("score_details", result)
                self.assertEqual(result["contributions"][0]["score_details"], details)
                self.assertEqual(result["contributions"][0]["provider_rank"], 1)

    def test_missing_or_unqualified_score_does_not_become_cosine(self) -> None:
        for state in ("absent", "null", "opaque"):
            with self.subTest(state=state):
                payload = _scored_projection()
                contribution = payload["results"][0]["contributions"][0]
                if state == "absent":
                    contribution.pop("score_details")
                elif state == "null":
                    contribution["score_details"] = None
                else:
                    contribution["score_details"].pop("metric")
                    contribution["score_details"]["value"] = "999999"

                response = self._query(payload)

                self.assertEqual(response.status_code, 200, response.text)
                details = response.json()["results"][0]["contributions"][0].get("score_details")
                if state == "opaque":
                    self.assertEqual(details["value"], "999999")
                    self.assertIsNone(details.get("metric"))
                else:
                    self.assertIsNone(details)

    def test_malformed_score_details_fail_closed_at_http_boundary(self) -> None:
        for value in ("NaN", "Infinity", "1e-1", "-0", "0.640", "01", "1.1", "-1.1", 0.64, True):
            with self.subTest(value=value):
                payload = _scored_projection()
                payload["results"][0]["contributions"][0]["score_details"]["value"] = value
                response = self._query(payload)
                self.assertEqual(response.status_code, 503, response.text)

    def test_unknown_metric_or_mismatched_ranking_coordinates_fail_closed(self) -> None:
        mutations = (
            ("metric", "euclidean_distance"),
            ("ranking_space_id", "example.other"),
            ("ranking_space_digest", "sha256:" + "f" * 64),
            ("score_semantics_id", "invalid identity"),
            ("score_semantics_digest", "invalid-digest"),
            ("invented", "unsupported-field"),
        )
        for key, value in mutations:
            with self.subTest(key=key):
                payload = _scored_projection()
                payload["results"][0]["contributions"][0]["score_details"][key] = value
                response = self._query(payload)
                self.assertEqual(response.status_code, 503, response.text)
