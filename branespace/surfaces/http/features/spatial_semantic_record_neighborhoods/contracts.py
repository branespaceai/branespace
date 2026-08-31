from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class SpatialSemanticRecordNeighborhoodEndpointError(RuntimeError):
    pass


class SpatialSemanticRecordNeighborhoodEndpointConflict(
    SpatialSemanticRecordNeighborhoodEndpointError
):
    pass


class SpatialSemanticRecordNeighborhoodEndpointNotFound(
    SpatialSemanticRecordNeighborhoodEndpointError
):
    pass


class SpatialSemanticRecordNeighborhoodEndpointDenied(
    SpatialSemanticRecordNeighborhoodEndpointError
):
    pass


class SpatialSemanticRecordNeighborhoodEndpointUnavailable(
    SpatialSemanticRecordNeighborhoodEndpointError
):
    pass


class SpatialSemanticRecordNeighborhoodEndpointCursorExpired(
    SpatialSemanticRecordNeighborhoodEndpointError
):
    pass


class SpatialSemanticRecordNeighborhoodEndpointCursorStale(
    SpatialSemanticRecordNeighborhoodEndpointError
):
    pass


@dataclass(frozen=True, slots=True)
class SpatialSemanticRecordProjection:
    record_type_id: str
    record_id: str
    revision: int
    version_brane_id: str
    label: str
    summary: str
    updated_at: str
    source_event_sequence: int


@dataclass(frozen=True, slots=True)
class SpatialSemanticRecordEdgeProjection:
    source_brane_id: str
    target_record_type_id: str
    target_record_id: str
    target_revision: int
    kind: str
    score: float
    rank: int


@dataclass(frozen=True, slots=True)
class SpatialSemanticRecordNeighborhoodProjection:
    schema_id: str
    state: str
    focus_session_id: str
    focus_turn_id: str | None
    conversation_watermark: int
    domain_record_corpus_watermark: str
    provider_id: str
    provider_plugin_id: str
    provider_capability_name: str
    truncated: bool
    records: tuple[SpatialSemanticRecordProjection, ...]
    edges: tuple[SpatialSemanticRecordEdgeProjection, ...]


@dataclass(frozen=True, slots=True)
class SpatialSemanticRecordNeighborhoodPageProjection:
    schema_id: str
    state: str
    focus_session_id: str
    focus_turn_id: str | None
    conversation_watermark: int
    domain_record_corpus_watermark: str
    provider_id: str
    provider_plugin_id: str
    provider_capability_name: str
    candidate_snapshot_truncated: bool
    next_cursor: str | None
    records: tuple[SpatialSemanticRecordProjection, ...]
    edges: tuple[SpatialSemanticRecordEdgeProjection, ...]


class SpatialSemanticRecordNeighborhoodEndpoint(Protocol):
    def query(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        max_neighbors: int,
    ) -> SpatialSemanticRecordNeighborhoodProjection: ...

    def paged_query(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        page_size: int | None,
        cursor: str | None,
        caller_coordinate: str,
    ) -> SpatialSemanticRecordNeighborhoodPageProjection: ...


__all__ = tuple(name for name in globals() if name.startswith("SpatialSemanticRecord"))
