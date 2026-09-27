from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator, model_validator

from branespace.kernel.domain.relevance.query_v1 import MAX_RELEVANCE_QUERY_SCORE_CHARACTERS

Identifier = Annotated[
    str,
    StringConstraints(
        min_length=1, max_length=255, pattern=r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$"
    ),
]
Digest = Annotated[str, StringConstraints(pattern=r"^sha256:[0-9a-f]{64}$")]
CanonicalDecimal = Annotated[
    str,
    StringConstraints(
        min_length=1,
        max_length=MAX_RELEVANCE_QUERY_SCORE_CHARACTERS,
        pattern=r"^-?(?:0|[1-9][0-9]*)(?:\.[0-9]*[1-9])?$",
    ),
]


class RelevanceScoreDetailsResponse(BaseModel):
    """Original provider evidence; never an ordinal rank or calibrated confidence."""

    model_config = ConfigDict(extra="forbid", strict=True)

    value: CanonicalDecimal
    ranking_space_id: Identifier
    ranking_space_digest: Digest
    score_semantics_id: Identifier
    score_semantics_digest: Digest
    metric: Literal["cosine_similarity"] | None = None

    @field_validator("value")
    @classmethod
    def canonical_zero(cls, value: str) -> str:
        if value == "-0":
            raise ValueError("score must use canonical zero.")
        return value

    @model_validator(mode="after")
    def qualified_metric(self) -> Self:
        if self.metric == "cosine_similarity" and not Decimal(-1) <= Decimal(self.value) <= Decimal(
            1
        ):
            raise ValueError("cosine similarity must be in [-1, 1].")
        return self
