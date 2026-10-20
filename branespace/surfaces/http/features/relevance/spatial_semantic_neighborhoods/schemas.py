from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..scoring.schemas import RelevanceScoreDetailsResponse
from .contracts import (
    SpatialSemanticNeighborhoodPageProjection,
    SpatialSemanticNeighborhoodProjection,
)


class SpatialSemanticNeighborhoodQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    focus_session_id: str = Field(min_length=36, max_length=36)
    focus_turn_id: str | None = Field(default=None, min_length=36, max_length=36)
    max_neighbors: int = Field(default=12, ge=1, le=24)


class SpatialSemanticNeighborhoodPageQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    focus_session_id: str = Field(min_length=36, max_length=36)
    focus_turn_id: str | None = Field(default=None, min_length=36, max_length=36)
    page_size: int | None = Field(default=None, ge=1, le=24)
    cursor: str | None = Field(default=None, min_length=1, max_length=160)

    @model_validator(mode="before")
    @classmethod
    def require_exact_query_form(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        if "focus_turn_id" in value and value["focus_turn_id"] is None:
            raise ValueError("focus_turn_id must be omitted instead of null.")
        has_page_size = "page_size" in value
        has_cursor = "cursor" in value
        if has_page_size == has_cursor:
            raise ValueError("Specify page_size for an initial query or cursor for a continuation.")
        if (has_page_size and value["page_size"] is None) or (
            has_cursor and value["cursor"] is None
        ):
            raise ValueError("The selected query field must not be null.")
        return value


class SpatialSemanticNeighborhoodNodeResponse(BaseModel):
    brane_id: str
    session_id: str
    turn_id: str
    role: Literal["user", "assistant"]
    title: str
    summary: str
    created_at: str
    source_event_sequence: int
    is_focus: bool


class SpatialSemanticNeighborhoodEdgeResponse(BaseModel):
    source_brane_id: str
    target_brane_id: str
    kind: Literal["semantic_similarity"]
    score: float = Field(ge=0.0, le=1.0)
    rank: int = Field(ge=1, le=24)


class SpatialSemanticNeighborhoodResponse(BaseModel):
    schema_id: Literal["spatial.semantic_neighborhood.v1"]
    state: Literal["ready", "empty"]
    focus_session_id: str
    focus_turn_id: str | None
    source_watermark: int = Field(ge=0)
    provider_id: str
    provider_plugin_id: str
    provider_capability_name: Literal["spatial.semantic_neighborhood.rank"]
    truncated: bool
    nodes: list[SpatialSemanticNeighborhoodNodeResponse]
    edges: list[SpatialSemanticNeighborhoodEdgeResponse]

    @classmethod
    def from_projection(
        cls,
        projection: SpatialSemanticNeighborhoodProjection,
    ) -> SpatialSemanticNeighborhoodResponse:
        return cls(
            schema_id=projection.schema_id,
            state=projection.state,
            focus_session_id=projection.focus_session_id,
            focus_turn_id=projection.focus_turn_id,
            source_watermark=projection.source_watermark,
            provider_id=projection.provider_id,
            provider_plugin_id=projection.provider_plugin_id,
            provider_capability_name=projection.provider_capability_name,
            truncated=projection.truncated,
            nodes=[
                SpatialSemanticNeighborhoodNodeResponse(
                    brane_id=node.brane_id,
                    session_id=node.session_id,
                    turn_id=node.turn_id,
                    role=node.role,
                    title=node.title,
                    summary=node.summary,
                    created_at=node.created_at,
                    source_event_sequence=node.source_event_sequence,
                    is_focus=node.is_focus,
                )
                for node in projection.nodes
            ],
            edges=[
                SpatialSemanticNeighborhoodEdgeResponse(
                    source_brane_id=edge.source_brane_id,
                    target_brane_id=edge.target_brane_id,
                    kind=edge.kind,
                    score=edge.score,
                    rank=edge.rank,
                )
                for edge in projection.edges
            ],
        )


class SpatialSemanticNeighborhoodPageEdgeResponse(BaseModel):
    source_brane_id: str
    target_brane_id: str
    kind: Literal["semantic_similarity"]
    score: float = Field(ge=-1.0, le=1.0)
    rank: int = Field(ge=1, le=256)
    score_details: RelevanceScoreDetailsResponse | None = None


class SpatialSemanticNeighborhoodPageResponse(BaseModel):
    schema_id: Literal["spatial.semantic_neighborhood.v2"]
    state: Literal["ready", "empty"]
    focus_session_id: str
    focus_turn_id: str | None
    conversation_watermark: int = Field(ge=0)
    provider_id: str
    provider_plugin_id: str
    provider_capability_name: Literal["relevance.query", "spatial.semantic_neighborhood.rank"]
    focus_version_id: str | None = None
    candidate_snapshot_truncated: bool
    next_cursor: str | None = Field(default=None, min_length=1, max_length=160)
    nodes: list[SpatialSemanticNeighborhoodNodeResponse] = Field(max_length=48)
    edges: list[SpatialSemanticNeighborhoodPageEdgeResponse] = Field(max_length=24)

    @classmethod
    def from_projection(
        cls,
        projection: SpatialSemanticNeighborhoodPageProjection,
    ) -> SpatialSemanticNeighborhoodPageResponse:
        return cls(
            focus_version_id=projection.focus_version_id,
            schema_id=projection.schema_id,
            state=projection.state,
            focus_session_id=projection.focus_session_id,
            focus_turn_id=projection.focus_turn_id,
            conversation_watermark=projection.conversation_watermark,
            provider_id=projection.provider_id,
            provider_plugin_id=projection.provider_plugin_id,
            provider_capability_name=projection.provider_capability_name,
            candidate_snapshot_truncated=projection.candidate_snapshot_truncated,
            next_cursor=projection.next_cursor,
            nodes=[
                SpatialSemanticNeighborhoodNodeResponse(
                    brane_id=node.brane_id,
                    session_id=node.session_id,
                    turn_id=node.turn_id,
                    role=node.role,
                    title=node.title,
                    summary=node.summary,
                    created_at=node.created_at,
                    source_event_sequence=node.source_event_sequence,
                    is_focus=node.is_focus,
                )
                for node in projection.nodes
            ],
            edges=[
                SpatialSemanticNeighborhoodPageEdgeResponse(
                    source_brane_id=edge.source_brane_id,
                    target_brane_id=edge.target_brane_id,
                    kind=edge.kind,
                    score=edge.score,
                    rank=edge.rank,
                    score_details=(
                        None
                        if edge.score_details is None
                        else RelevanceScoreDetailsResponse.model_validate(dict(edge.score_details))
                    ),
                )
                for edge in projection.edges
            ],
        )


__all__ = (
    "SpatialSemanticNeighborhoodEdgeResponse",
    "SpatialSemanticNeighborhoodNodeResponse",
    "SpatialSemanticNeighborhoodPageEdgeResponse",
    "SpatialSemanticNeighborhoodPageQueryRequest",
    "SpatialSemanticNeighborhoodPageResponse",
    "SpatialSemanticNeighborhoodQueryRequest",
    "SpatialSemanticNeighborhoodResponse",
)
