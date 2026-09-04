"""Private multi-message query-vector aggregation for host-local relevance."""

from __future__ import annotations

import base64
import hashlib
import math
import struct

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_RESPONSE_SCHEMA_VERSION,
    ModelEmbeddingResponse,
    ModelEmbeddingVectorSpace,
)

RELEVANCE_QUERY_EMBEDDING_AGGREGATION_ID = (
    "relevance.query.embedding_centroid_equal_weight_unit_l2.v1"
)
RELEVANCE_QUERY_EMBEDDING_AGGREGATION_DIGEST_PROTOCOL = (
    "branespace.relevance_query_embedding_aggregation_digest.v1"
)
RELEVANCE_QUERY_EMBEDDING_AGGREGATION_DIGEST = (
    "sha256:d6b273a1eecfaffd6bff67c2b37cccf533e4afe6d4fc6d200edf064361abe5b7"
)


class RelevanceQueryEmbeddingUnavailable(RuntimeError):
    """Raised when an exact batch cannot produce one safe query vector."""


def aggregate_relevance_query_embedding(
    response: ModelEmbeddingResponse,
    *,
    expected_input_count: int,
    expected_vector_space: ModelEmbeddingVectorSpace,
) -> ModelEmbeddingResponse:
    """Equal-weight a batched response in float64 and unit-L2 normalize it.

    The returned response deliberately contains one f32 vector because the
    relevance provider ranks against one query point. Message boundaries are
    preserved at the model call: aggregation happens only after one vector has
    been produced for every ordered input item.
    """

    try:
        if (
            type(response) is not ModelEmbeddingResponse
            or type(expected_input_count) is not int
            or expected_input_count < 1
            or type(expected_vector_space) is not ModelEmbeddingVectorSpace
            or response.vector_space != expected_vector_space
        ):
            raise ValueError
        vectors = response.float_vectors
        dimensions = expected_vector_space.dimensions
        if len(vectors) != expected_input_count or any(
            len(vector) != dimensions for vector in vectors
        ):
            raise ValueError
        centroid = tuple(
            math.fsum(vector[index] for vector in vectors) / expected_input_count
            for index in range(dimensions)
        )
        if not all(math.isfinite(value) for value in centroid):
            raise ValueError
        norm = math.sqrt(math.fsum(value * value for value in centroid))
        if not math.isfinite(norm) or norm <= 0.0:
            raise ValueError
        normalized = tuple(value / norm for value in centroid)
        encoded = base64.b64encode(struct.pack(f"<{dimensions}f", *normalized)).decode("ascii")
        return ModelEmbeddingResponse.from_payload(
            {
                "schema_version": MODEL_EMBED_RESPONSE_SCHEMA_VERSION,
                "vectors": [{"data": encoded}],
                "vector_space": dict(expected_vector_space.payload),
            }
        )
    except ArithmeticError, OverflowError, TypeError, ValueError:
        raise RelevanceQueryEmbeddingUnavailable(
            "relevance query embedding aggregation unavailable."
        ) from None


def relevance_query_embedding_aggregation_digest() -> str:
    payload = {
        "digest_protocol": RELEVANCE_QUERY_EMBEDDING_AGGREGATION_DIGEST_PROTOCOL,
        "aggregation_id": RELEVANCE_QUERY_EMBEDDING_AGGREGATION_ID,
        "input_vector_encoding": "base64-f32le",
        "accumulator": "float64",
        "weighting": "equal",
        "output_normalization": "unit_l2",
        "output_vector_encoding": "base64-f32le",
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


if relevance_query_embedding_aggregation_digest() != (RELEVANCE_QUERY_EMBEDDING_AGGREGATION_DIGEST):
    raise RuntimeError("relevance query embedding aggregation identity drifted")


__all__ = (
    "RELEVANCE_QUERY_EMBEDDING_AGGREGATION_DIGEST",
    "RELEVANCE_QUERY_EMBEDDING_AGGREGATION_DIGEST_PROTOCOL",
    "RELEVANCE_QUERY_EMBEDDING_AGGREGATION_ID",
    "RelevanceQueryEmbeddingUnavailable",
    "aggregate_relevance_query_embedding",
    "relevance_query_embedding_aggregation_digest",
)
