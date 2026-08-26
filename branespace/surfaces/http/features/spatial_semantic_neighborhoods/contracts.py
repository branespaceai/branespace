from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class SpatialSemanticNeighborhoodEndpointError(RuntimeError):
    pass


class SpatialSemanticNeighborhoodEndpointConflict(SpatialSemanticNeighborhoodEndpointError):
    pass


class SpatialSemanticNeighborhoodEndpointNotFound(SpatialSemanticNeighborhoodEndpointError):
    pass


class SpatialSemanticNeighborhoodEndpointDenied(SpatialSemanticNeighborhoodEndpointError):
    pass


class SpatialSemanticNeighborhoodEndpointUnavailable(SpatialSemanticNeighborhoodEndpointError):
    pass


@dataclass(frozen=True, slots=True)
class SpatialSemanticNeighborhoodNodeProjection:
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
class SpatialSemanticNeighborhoodEdgeProjection:
    source_brane_id: str
    target_brane_id: str
    kind: str
    score: float
    rank: int


@dataclass(frozen=True, slots=True)
class SpatialSemanticNeighborhoodProjection:
    schema_id: str
    state: str
    focus_session_id: str
    focus_turn_id: str | None
    source_watermark: int
    provider_id: str
    provider_plugin_id: str
    provider_capability_name: str
    truncated: bool
    nodes: tuple[SpatialSemanticNeighborhoodNodeProjection, ...]
    edges: tuple[SpatialSemanticNeighborhoodEdgeProjection, ...]


class SpatialSemanticNeighborhoodEndpoint(Protocol):
    def query(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        max_neighbors: int,
    ) -> SpatialSemanticNeighborhoodProjection: ...


__all__ = (
    "SpatialSemanticNeighborhoodEdgeProjection",
    "SpatialSemanticNeighborhoodEndpoint",
    "SpatialSemanticNeighborhoodEndpointConflict",
    "SpatialSemanticNeighborhoodEndpointDenied",
    "SpatialSemanticNeighborhoodEndpointError",
    "SpatialSemanticNeighborhoodEndpointNotFound",
    "SpatialSemanticNeighborhoodEndpointUnavailable",
    "SpatialSemanticNeighborhoodNodeProjection",
    "SpatialSemanticNeighborhoodProjection",
)
