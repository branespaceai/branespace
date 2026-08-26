from __future__ import annotations

from dataclasses import dataclass

SPATIAL_SEMANTIC_NEIGHBORHOOD_PROJECTION_SCHEMA_ID = "spatial.semantic_neighborhood.v1"
SPATIAL_SEMANTIC_NEIGHBORHOOD_PROJECTION_SCHEMA_VERSION = 1
DEFAULT_SPATIAL_SEMANTIC_NEIGHBORS = 12


@dataclass(frozen=True, slots=True)
class SpatialSemanticNeighborhoodQuery:
    focus_session_id: str
    command_origin: str
    focus_turn_id: str | None = None
    max_neighbors: int = DEFAULT_SPATIAL_SEMANTIC_NEIGHBORS


@dataclass(frozen=True, slots=True)
class SpatialSemanticNeighborhoodProvider:
    provider_id: str
    provider_plugin_id: str | None
    capability_name: str


@dataclass(frozen=True, slots=True)
class SpatialSemanticNeighborhoodNode:
    brane_id: str
    session_id: str
    turn_id: str
    role: str
    title: str
    summary: str
    created_at: str
    source_event_sequence: int
    is_focus: bool


@dataclass(frozen=True, slots=True)
class SpatialSemanticNeighborhoodEdge:
    source_brane_id: str
    target_brane_id: str
    kind: str
    score: float
    rank: int


@dataclass(frozen=True, slots=True)
class SpatialSemanticNeighborhoodResult:
    schema_id: str
    schema_version: int
    state: str
    reason_code: str | None
    reason: str | None
    focus_session_id: str
    focus_turn_id: str | None
    source_watermark: int
    provider: SpatialSemanticNeighborhoodProvider
    truncated: bool
    nodes: tuple[SpatialSemanticNeighborhoodNode, ...]
    edges: tuple[SpatialSemanticNeighborhoodEdge, ...]
