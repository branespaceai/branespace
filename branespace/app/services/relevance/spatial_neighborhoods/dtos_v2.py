from __future__ import annotations

from dataclasses import dataclass

from .dtos import (
    SpatialSemanticNeighborhoodEdge,
    SpatialSemanticNeighborhoodNode,
    SpatialSemanticNeighborhoodProvider,
)

SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_ID = "spatial.semantic_neighborhood.v2"
SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_VERSION = 2
DEFAULT_SPATIAL_SEMANTIC_PAGE_SIZE = 12
MAX_SPATIAL_SEMANTIC_PAGE_SIZE = 24


@dataclass(frozen=True, slots=True)
class SpatialSemanticNeighborhoodV2Query:
    focus_session_id: str
    command_origin: str
    caller_coordinate: str
    focus_turn_id: str | None = None
    page_size: int | None = DEFAULT_SPATIAL_SEMANTIC_PAGE_SIZE
    cursor: str | None = None


@dataclass(frozen=True, slots=True)
class SpatialSemanticNeighborhoodV2Result:
    schema_id: str
    schema_version: int
    state: str
    reason_code: str | None
    reason: str | None
    focus_session_id: str
    focus_turn_id: str | None
    conversation_watermark: int
    provider: SpatialSemanticNeighborhoodProvider
    candidate_snapshot_truncated: bool
    next_cursor: str | None
    nodes: tuple[SpatialSemanticNeighborhoodNode, ...]
    edges: tuple[SpatialSemanticNeighborhoodEdge, ...]


__all__ = (
    "DEFAULT_SPATIAL_SEMANTIC_PAGE_SIZE",
    "MAX_SPATIAL_SEMANTIC_PAGE_SIZE",
    "SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_ID",
    "SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_VERSION",
    "SpatialSemanticNeighborhoodV2Query",
    "SpatialSemanticNeighborhoodV2Result",
)
