from __future__ import annotations

import base64
import math
import struct
import unittest

from branespace.app.services.relevance.query_embedding import (
    RELEVANCE_QUERY_EMBEDDING_AGGREGATION_DIGEST,
    RelevanceQueryEmbeddingUnavailable,
    aggregate_relevance_query_embedding,
    relevance_query_embedding_aggregation_digest,
)
from branespace.kernel.domain.models.model_embedding import (
    ModelEmbeddingResponse,
    ModelEmbeddingVectorSpace,
)


class RelevanceQueryEmbeddingTests(unittest.TestCase):
    def test_equal_weight_float64_centroid_is_unit_normalized_to_one_f32_vector(
        self,
    ) -> None:
        space = _vector_space(dimensions=2)
        response = _response(space, ((1.0, 0.0), (0.0, 1.0), (1.0, 0.0)))

        aggregated = aggregate_relevance_query_embedding(
            response,
            expected_input_count=3,
            expected_vector_space=space,
        )

        self.assertEqual(len(aggregated.float_vectors), 1)
        vector = aggregated.float_vectors[0]
        self.assertAlmostEqual(math.sqrt(sum(value * value for value in vector)), 1.0)
        self.assertAlmostEqual(vector[0], 2.0 / math.sqrt(5.0), places=6)
        self.assertAlmostEqual(vector[1], 1.0 / math.sqrt(5.0), places=6)
        self.assertEqual(aggregated.vector_space, space)

    def test_rejects_count_space_and_zero_centroid_drift(self) -> None:
        space = _vector_space(dimensions=2)
        other = _vector_space(dimensions=3)
        cases = (
            (_response(space, ((1.0, 0.0),)), 2, space),
            (_response(space, ((1.0, 0.0),)), 1, other),
            (_response(space, ((1.0, 0.0), (-1.0, 0.0))), 2, space),
        )
        for response, count, expected_space in cases:
            with (
                self.subTest(count=count, dimensions=expected_space.dimensions),
                self.assertRaises(RelevanceQueryEmbeddingUnavailable),
            ):
                aggregate_relevance_query_embedding(
                    response,
                    expected_input_count=count,
                    expected_vector_space=expected_space,
                )

    def test_aggregation_identity_is_frozen(self) -> None:
        self.assertEqual(
            relevance_query_embedding_aggregation_digest(),
            RELEVANCE_QUERY_EMBEDDING_AGGREGATION_DIGEST,
        )


def _vector_space(*, dimensions: int) -> ModelEmbeddingVectorSpace:
    return ModelEmbeddingVectorSpace.from_parts(
        provider_id="ai.branespace.models.embedding",
        provider_plugin_id="ai.branespace.models",
        provider_artifact_digest="sha256:" + "1" * 64,
        model_id="embedding.model",
        revision_kind="immutable",
        revision_id="model-r1",
        dimensions=dimensions,
        query_preprocessing_id="query.v1",
        document_preprocessing_id="document.v1",
        normalization="unit_l2",
    )


def _response(
    vector_space: ModelEmbeddingVectorSpace,
    vectors: tuple[tuple[float, ...], ...],
) -> ModelEmbeddingResponse:
    return ModelEmbeddingResponse.from_payload(
        {
            "schema_version": 1,
            "vectors": [
                {"data": base64.b64encode(struct.pack(f"<{len(vector)}f", *vector)).decode("ascii")}
                for vector in vectors
            ],
            "vector_space": dict(vector_space.payload),
        }
    )


if __name__ == "__main__":
    unittest.main()
