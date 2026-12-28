from __future__ import annotations

import unittest
from dataclasses import replace

from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionRankingDescriptor,
    RelevanceHostProjectionValidationError,
)


def _digest(character: str) -> str:
    return "sha256:" + (character * 64)


def _descriptor(number: int = 1) -> RelevanceHostProjectionRankingDescriptor:
    return RelevanceHostProjectionRankingDescriptor(
        algorithm_id="relevance.local.exact_f32",
        algorithm_digest=_digest("9"),
        index_kind_id="relevance.index.exact_f32",
        index_kind_digest=_digest("a"),
        index_generation=number,
        ranking_space_id="relevance.space.crm",
        ranking_space_digest=_digest("b"),
        projection_space_kind="vector",
        vector_space_digest=_digest("c"),
        metric="cosine",
        normalization="unit_l2",
        dimensions=1536,
        exact_rerank_id="relevance.rerank.cosine_f32",
        exact_rerank_version=1,
        rerank_rule_digest=_digest("d"),
    )


class RelevanceHostProjectionJobDomainTests(unittest.TestCase):
    def test_descriptor_is_provider_neutral_but_vector_facts_are_closed(self) -> None:
        vector = _descriptor()
        self.assertEqual(vector.metric, "cosine")
        with self.assertRaisesRegex(
            RelevanceHostProjectionValidationError,
            "vector projection space facts",
        ):
            replace(vector, dimensions=None)
        private = RelevanceHostProjectionRankingDescriptor(
            algorithm_id="relevance.bm25",
            algorithm_digest=_digest("1"),
            index_kind_id="relevance.index.inverted",
            index_kind_digest=_digest("2"),
            index_generation=1,
            ranking_space_id="relevance.space.lexical",
            ranking_space_digest=_digest("3"),
            projection_space_kind="provider_private",
            vector_space_digest=None,
            metric=None,
            normalization=None,
            dimensions=None,
            exact_rerank_id="relevance.rerank.none",
            exact_rerank_version=1,
            rerank_rule_digest=_digest("4"),
        )
        self.assertIsNone(private.vector_space_digest)


if __name__ == "__main__":
    unittest.main()
