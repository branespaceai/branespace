from __future__ import annotations

import copy
import unittest

from fastapi.testclient import TestClient

from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.surfaces.http.features.relevance_federation.contracts import (
    RelevanceFederationEndpointProjection,
)
from tests.integration.relevance.test_http_relevance_federation import (
    AUTHORIZATION,
    FOCUS_SESSION_ID,
    PATH,
    _Endpoint,
    _projection,
    _route_app,
)


class HttpRelevanceFederationIntegrityTests(unittest.TestCase):
    def test_surface_reconciles_contributions_with_route_claim_counts(self) -> None:
        zero_claims = self._payload()
        zero_claims["routes"]["participating"][0]["claim_count"] = 0
        self.assertEqual(self._response_for(zero_claims).status_code, 503)

        duplicate_route = self._payload()
        duplicate_route["results"][0]["contributions"].append(
            copy.deepcopy(duplicate_route["results"][0]["contributions"][0])
        )
        self.assertEqual(self._response_for(duplicate_route).status_code, 503)

        nonqueryable = self._payload()
        nonqueryable_route = nonqueryable["routes"]["participating"][0]
        nonqueryable_route.update(
            {
                "state": "indexing",
                "coverage": "partial",
                "freshness": "indeterminate",
                "claim_count": 0,
            }
        )
        nonqueryable["routes"]["incomplete"] = [copy.deepcopy(nonqueryable_route)]
        nonqueryable["results"][0]["contributions"][0]["basis"].update(
            {"coverage": "partial", "freshness": "indeterminate"}
        )
        nonqueryable["state"] = "partial"
        self.assertEqual(self._response_for(nonqueryable).status_code, 503)

        rank_beyond_claims = self._payload()
        rank_beyond_claims["results"][0]["contributions"][0]["provider_rank"] = 2
        self.assertEqual(self._response_for(rank_beyond_claims).status_code, 503)

    def test_surface_binds_contribution_basis_and_provider_ranks_to_route(self) -> None:
        for field, value in (
            ("corpus_revision", 10),
            ("indexed_through_revision", 8),
            ("coverage", "partial"),
            ("freshness", "stale"),
        ):
            with self.subTest(field=field):
                drifted = self._payload()
                drifted["results"][0]["contributions"][0]["basis"][field] = value
                self.assertEqual(self._response_for(drifted).status_code, 503)

        duplicate_rank = self._payload()
        duplicate_rank["routes"]["participating"][0]["claim_count"] = 2
        second = copy.deepcopy(duplicate_rank["results"][0])
        second["rank"] = 2
        for reference in (
            second["presentable_parent"],
            second["source_lineage"][0]["source"],
            second["contributions"][0]["presentable_parent"],
            second["contributions"][0]["source_lineage"][0]["source"],
        ):
            reference["brane_id"] = "00000000-0000-4000-8000-00000000000c"
            reference["version_brane_id"] = "00000000-0000-4000-8000-00000000000d"
        duplicate_rank["results"].append(second)
        self.assertEqual(self._response_for(duplicate_rank).status_code, 503)

    @staticmethod
    def _payload() -> dict[str, object]:
        return copy.deepcopy(to_json_compatible(_projection().payload))

    @staticmethod
    def _response_for(payload: dict[str, object]):
        endpoint = _Endpoint(RelevanceFederationEndpointProjection(payload=payload))
        return TestClient(_route_app(endpoint)).post(
            PATH,
            headers=AUTHORIZATION,
            json={"focus_session_id": FOCUS_SESSION_ID, "max_results": 4},
        )


if __name__ == "__main__":
    unittest.main()
