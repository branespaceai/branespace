from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.relevance._host_projection_common import (
    MAX_RELEVANCE_HOST_PROJECTION_DIMENSIONS,
    RELEVANCE_HOST_PROJECTION_RANKING_DESCRIPTOR_SCHEMA_ID,
    RELEVANCE_HOST_PROJECTION_SCHEMA_VERSION,
    RelevanceHostProjectionSpaceKind,
    RelevanceHostProjectionValidationError,
    _canonical_digest,
    _digest,
    _enum,
    _exact_fields,
    _identifier,
    _object,
    _positive_revision,
    _schema,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like

_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "algorithm_id",
        "algorithm_digest",
        "index_kind_id",
        "index_kind_digest",
        "index_generation",
        "ranking_space_id",
        "ranking_space_digest",
        "projection_space_kind",
        "vector_space_digest",
        "metric",
        "normalization",
        "dimensions",
        "exact_rerank_id",
        "exact_rerank_version",
        "rerank_rule_digest",
    }
)


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionRankingDescriptor:
    algorithm_id: str
    algorithm_digest: str
    index_kind_id: str
    index_kind_digest: str
    index_generation: int
    ranking_space_id: str
    ranking_space_digest: str
    projection_space_kind: RelevanceHostProjectionSpaceKind
    vector_space_digest: str | None
    metric: str | None
    normalization: str | None
    dimensions: int | None
    exact_rerank_id: str
    exact_rerank_version: int
    rerank_rule_digest: str

    def __post_init__(self) -> None:
        for field_name in (
            "algorithm_id",
            "index_kind_id",
            "ranking_space_id",
            "exact_rerank_id",
        ):
            _identifier(field_name, getattr(self, field_name))
        for field_name in (
            "algorithm_digest",
            "index_kind_digest",
            "ranking_space_digest",
            "rerank_rule_digest",
        ):
            _digest(field_name, getattr(self, field_name))
        _positive_revision("index_generation", self.index_generation)
        kind = _enum(
            self.projection_space_kind,
            RelevanceHostProjectionSpaceKind,
            "projection space kind",
        )
        object.__setattr__(self, "projection_space_kind", kind)
        vector_values = (
            self.vector_space_digest,
            self.metric,
            self.normalization,
            self.dimensions,
        )
        if kind is RelevanceHostProjectionSpaceKind.VECTOR:
            if any(value is None for value in vector_values):
                raise RelevanceHostProjectionValidationError(
                    "vector projection space facts must be complete."
                )
            _digest("vector_space_digest", self.vector_space_digest)
            _identifier("metric", self.metric)
            _identifier("normalization", self.normalization)
            if (
                type(self.dimensions) is not int
                or not 1 <= self.dimensions <= MAX_RELEVANCE_HOST_PROJECTION_DIMENSIONS
            ):
                raise RelevanceHostProjectionValidationError("dimensions is invalid.")
        elif any(value is not None for value in vector_values):
            raise RelevanceHostProjectionValidationError(
                "provider-private projection space cannot claim vector coordinates."
            )
        _positive_revision("exact_rerank_version", self.exact_rerank_version)

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(
            {
                "schema_id": RELEVANCE_HOST_PROJECTION_RANKING_DESCRIPTOR_SCHEMA_ID,
                "schema_version": RELEVANCE_HOST_PROJECTION_SCHEMA_VERSION,
                "algorithm_id": self.algorithm_id,
                "algorithm_digest": self.algorithm_digest,
                "index_kind_id": self.index_kind_id,
                "index_kind_digest": self.index_kind_digest,
                "index_generation": self.index_generation,
                "ranking_space_id": self.ranking_space_id,
                "ranking_space_digest": self.ranking_space_digest,
                "projection_space_kind": self.projection_space_kind.value,
                "vector_space_digest": self.vector_space_digest,
                "metric": self.metric,
                "normalization": self.normalization,
                "dimensions": self.dimensions,
                "exact_rerank_id": self.exact_rerank_id,
                "exact_rerank_version": self.exact_rerank_version,
                "rerank_rule_digest": self.rerank_rule_digest,
            }
        )

    @property
    def digest(self) -> str:
        return _canonical_digest(self.payload)

    @property
    def projection_space_digest(self) -> str:
        """Digest of ranking semantics that must remain clone-compatible."""

        return _canonical_digest(
            {
                "schema_id": "relevance.projection.host_local.projection_space.v1",
                "schema_version": RELEVANCE_HOST_PROJECTION_SCHEMA_VERSION,
                "ranking_space_id": self.ranking_space_id,
                "ranking_space_digest": self.ranking_space_digest,
                "projection_space_kind": self.projection_space_kind.value,
                "vector_space_digest": self.vector_space_digest,
                "metric": self.metric,
                "normalization": self.normalization,
                "dimensions": self.dimensions,
                "exact_rerank_id": self.exact_rerank_id,
                "exact_rerank_version": self.exact_rerank_version,
                "rerank_rule_digest": self.rerank_rule_digest,
            }
        )

    @classmethod
    def from_payload(cls, value: Any) -> RelevanceHostProjectionRankingDescriptor:
        payload = _object(value, "ranking descriptor")
        _exact_fields(payload, _FIELDS, "ranking descriptor")
        _schema(
            payload,
            RELEVANCE_HOST_PROJECTION_RANKING_DESCRIPTOR_SCHEMA_ID,
            "ranking descriptor",
        )
        return cls(
            algorithm_id=payload["algorithm_id"],
            algorithm_digest=payload["algorithm_digest"],
            index_kind_id=payload["index_kind_id"],
            index_kind_digest=payload["index_kind_digest"],
            index_generation=payload["index_generation"],
            ranking_space_id=payload["ranking_space_id"],
            ranking_space_digest=payload["ranking_space_digest"],
            projection_space_kind=payload["projection_space_kind"],
            vector_space_digest=payload["vector_space_digest"],
            metric=payload["metric"],
            normalization=payload["normalization"],
            dimensions=payload["dimensions"],
            exact_rerank_id=payload["exact_rerank_id"],
            exact_rerank_version=payload["exact_rerank_version"],
            rerank_rule_digest=payload["rerank_rule_digest"],
        )
