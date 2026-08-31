from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .contracts import SpatialSemanticRecordNeighborhoodProjection


class SpatialSemanticRecordNeighborhoodQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    focus_session_id: str = Field(min_length=36, max_length=36)
    focus_turn_id: str | None = Field(default=None, min_length=36, max_length=36)
    max_neighbors: int = Field(default=12, ge=1, le=24)

    @model_validator(mode="before")
    @classmethod
    def reject_explicit_null_turn(cls, value: Any) -> Any:
        if isinstance(value, dict) and value.get("focus_turn_id", ...) is None:
            raise ValueError("focus_turn_id must be omitted instead of null.")
        return value


class SpatialSemanticRecordResponse(BaseModel):
    record_type_id: str
    record_id: str
    revision: int = Field(ge=1)
    version_brane_id: str
    label: str = Field(max_length=160)
    summary: str = Field(max_length=512)
    updated_at: str
    source_event_sequence: int = Field(ge=1)


class SpatialSemanticRecordEdgeResponse(BaseModel):
    source_brane_id: str
    target_record_type_id: str
    target_record_id: str
    target_revision: int = Field(ge=1)
    kind: Literal["semantic_similarity"]
    score: float = Field(ge=0.0, le=1.0)
    rank: int = Field(ge=1, le=24)


class SpatialSemanticRecordNeighborhoodResponse(BaseModel):
    schema_id: Literal["spatial.semantic_record_neighborhood.v1"]
    state: Literal["ready", "empty"]
    focus_session_id: str
    focus_turn_id: str | None
    conversation_watermark: int = Field(ge=0)
    domain_record_corpus_watermark: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    provider_id: str
    provider_plugin_id: str
    provider_capability_name: Literal["spatial.semantic_record_neighborhood.rank"]
    truncated: bool
    records: list[SpatialSemanticRecordResponse]
    edges: list[SpatialSemanticRecordEdgeResponse]

    @classmethod
    def from_projection(
        cls,
        projection: SpatialSemanticRecordNeighborhoodProjection,
    ) -> SpatialSemanticRecordNeighborhoodResponse:
        return cls(
            schema_id=projection.schema_id,
            state=projection.state,
            focus_session_id=projection.focus_session_id,
            focus_turn_id=projection.focus_turn_id,
            conversation_watermark=projection.conversation_watermark,
            domain_record_corpus_watermark=(projection.domain_record_corpus_watermark),
            provider_id=projection.provider_id,
            provider_plugin_id=projection.provider_plugin_id,
            provider_capability_name=projection.provider_capability_name,
            truncated=projection.truncated,
            records=[
                SpatialSemanticRecordResponse(
                    record_type_id=record.record_type_id,
                    record_id=record.record_id,
                    revision=record.revision,
                    version_brane_id=record.version_brane_id,
                    label=record.label,
                    summary=record.summary,
                    updated_at=record.updated_at,
                    source_event_sequence=record.source_event_sequence,
                )
                for record in projection.records
            ],
            edges=[
                SpatialSemanticRecordEdgeResponse(
                    source_brane_id=edge.source_brane_id,
                    target_record_type_id=edge.target_record_type_id,
                    target_record_id=edge.target_record_id,
                    target_revision=edge.target_revision,
                    kind=edge.kind,
                    score=edge.score,
                    rank=edge.rank,
                )
                for edge in projection.edges
            ],
        )


__all__ = (
    "SpatialSemanticRecordEdgeResponse",
    "SpatialSemanticRecordNeighborhoodQueryRequest",
    "SpatialSemanticRecordNeighborhoodResponse",
    "SpatialSemanticRecordResponse",
)
