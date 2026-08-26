from __future__ import annotations

import unittest
import uuid

from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_DIGEST,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
    SpatialSemanticNeighborhoodContractValidationError,
    SpatialSemanticNeighborhoodRankRequest,
)


class SpatialSemanticNeighborhoodRankContractTests(unittest.TestCase):
    def test_contract_uses_the_catalog_digest_and_exact_request_schema(self) -> None:
        self.assertEqual(
            SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_DIGEST,
            "sha256:6c19f983f53e37e8e3eccd887934496244e28afc905fded1b413d2e56a5f4056",
        )
        self.assertEqual(
            SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
            "spatial.semantic_neighborhood.rank.request.v1",
        )

    def test_latest_focus_omits_focus_turn_id_and_explicit_null_is_rejected(self) -> None:
        payload = {
            "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
            "schema_version": 1,
            "focus_session_id": _id(1),
            "max_neighbors": 12,
            "focus_items": [{"message_id": _id(10), "session_id": _id(1), "text": "focus"}],
            "candidate_items": [],
        }
        request = SpatialSemanticNeighborhoodRankRequest.from_payload(payload)
        self.assertNotIn("focus_turn_id", request.payload)

        with self.assertRaises(SpatialSemanticNeighborhoodContractValidationError):
            SpatialSemanticNeighborhoodRankRequest.from_payload({**payload, "focus_turn_id": None})


def _id(value: int) -> str:
    return str(uuid.UUID(int=value))


if __name__ == "__main__":
    unittest.main()
