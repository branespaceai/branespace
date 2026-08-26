from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .contracts import SpatialSemanticNeighborhoodProjection


class SpatialSemanticNeighborhoodQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    focus_session_id: str = Field(min_length=36, max_length=36)
    focus_turn_id: str | None = Field(default=None, min_length=36, max_length=36)
    max_neighbors: int = Field(default=12, ge=1, le=24)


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


__all__ = (
    "SpatialSemanticNeighborhoodEdgeResponse",
    "SpatialSemanticNeighborhoodNodeResponse",
    "SpatialSemanticNeighborhoodQueryRequest",
    "SpatialSemanticNeighborhoodResponse",
)
