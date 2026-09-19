from __future__ import annotations

from dataclasses import dataclass

from .dtos import (
    SpatialSemanticRecord,
    SpatialSemanticRecordEdge,
    SpatialSemanticRecordNeighborhoodProvider,
)

SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_ID = (
    "spatial.semantic_record_neighborhood.v2"
)
SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_VERSION = 2
DEFAULT_SPATIAL_SEMANTIC_RECORD_PAGE_SIZE = 12
MAX_SPATIAL_SEMANTIC_RECORD_PAGE_SIZE = 24


@dataclass(frozen=True, slots=True)
class SpatialSemanticRecordNeighborhoodV2Query:
    focus_session_id: str
    command_origin: str
    caller_coordinate: str
    focus_turn_id: str | None = None
    page_size: int | None = DEFAULT_SPATIAL_SEMANTIC_RECORD_PAGE_SIZE
    cursor: str | None = None


@dataclass(frozen=True, slots=True)
class SpatialSemanticRecordNeighborhoodV2Result:
    schema_id: str
    schema_version: int
    state: str
    reason_code: str | None
    reason: str | None
    focus_session_id: str
    focus_turn_id: str | None
    conversation_watermark: int
    domain_record_corpus_watermark: str
    provider: SpatialSemanticRecordNeighborhoodProvider
    candidate_snapshot_truncated: bool
    next_cursor: str | None
    records: tuple[SpatialSemanticRecord, ...]
    edges: tuple[SpatialSemanticRecordEdge, ...]


__all__ = (
    "DEFAULT_SPATIAL_SEMANTIC_RECORD_PAGE_SIZE",
    "MAX_SPATIAL_SEMANTIC_RECORD_PAGE_SIZE",
    "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_ID",
    "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_VERSION",
    "SpatialSemanticRecordNeighborhoodV2Query",
    "SpatialSemanticRecordNeighborhoodV2Result",
)
