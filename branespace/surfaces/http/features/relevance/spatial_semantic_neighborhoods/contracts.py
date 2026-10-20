from __future__ import annotations

from collections.abc import Mapping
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


class SpatialSemanticNeighborhoodEndpointSourceUnavailable(
    SpatialSemanticNeighborhoodEndpointError
):
    """The conversation source is absent from the current activated relevance catalog."""


class SpatialSemanticNeighborhoodEndpointPending(SpatialSemanticNeighborhoodEndpointError):
    pass


class SpatialSemanticNeighborhoodEndpointBusy(SpatialSemanticNeighborhoodEndpointError):
    """The query was not dispatched because its route is occupied."""


class SpatialSemanticNeighborhoodEndpointSourceRefreshPending(
    SpatialSemanticNeighborhoodEndpointError
):
    """The query is proved undispatched after its source snapshot changed."""


class SpatialSemanticNeighborhoodEndpointNeedsAttention(SpatialSemanticNeighborhoodEndpointError):
    pass


class SpatialSemanticNeighborhoodEndpointCursorExpired(SpatialSemanticNeighborhoodEndpointError):
    pass


class SpatialSemanticNeighborhoodEndpointCursorStale(SpatialSemanticNeighborhoodEndpointError):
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
    score_details: Mapping[str, str] | None = None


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


@dataclass(frozen=True, slots=True)
class SpatialSemanticNeighborhoodPageProjection:
    schema_id: str
    state: str
    focus_session_id: str
    focus_turn_id: str | None
    conversation_watermark: int
    provider_id: str
    provider_plugin_id: str
    provider_capability_name: str
    candidate_snapshot_truncated: bool
    next_cursor: str | None
    nodes: tuple[SpatialSemanticNeighborhoodNodeProjection, ...]
    edges: tuple[SpatialSemanticNeighborhoodEdgeProjection, ...]
    focus_version_id: str | None = None


class SpatialSemanticNeighborhoodEndpoint(Protocol):
    def query(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        max_neighbors: int,
    ) -> SpatialSemanticNeighborhoodProjection: ...

    def paged_query(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        page_size: int | None,
        cursor: str | None,
        caller_coordinate: str,
    ) -> SpatialSemanticNeighborhoodPageProjection: ...


__all__ = (
    "SpatialSemanticNeighborhoodEdgeProjection",
    "SpatialSemanticNeighborhoodEndpoint",
    "SpatialSemanticNeighborhoodEndpointBusy",
    "SpatialSemanticNeighborhoodEndpointConflict",
    "SpatialSemanticNeighborhoodEndpointCursorExpired",
    "SpatialSemanticNeighborhoodEndpointCursorStale",
    "SpatialSemanticNeighborhoodEndpointDenied",
    "SpatialSemanticNeighborhoodEndpointError",
    "SpatialSemanticNeighborhoodEndpointNeedsAttention",
    "SpatialSemanticNeighborhoodEndpointNotFound",
    "SpatialSemanticNeighborhoodEndpointSourceRefreshPending",
    "SpatialSemanticNeighborhoodEndpointSourceUnavailable",
    "SpatialSemanticNeighborhoodEndpointUnavailable",
    "SpatialSemanticNeighborhoodNodeProjection",
    "SpatialSemanticNeighborhoodPageProjection",
    "SpatialSemanticNeighborhoodProjection",
)
