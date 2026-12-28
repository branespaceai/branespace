from __future__ import annotations

import unittest

from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_DIGEST,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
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


if __name__ == "__main__":
    unittest.main()
