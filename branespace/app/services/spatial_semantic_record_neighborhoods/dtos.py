from __future__ import annotations

from dataclasses import dataclass

SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_PROJECTION_SCHEMA_ID = (
    "spatial.semantic_record_neighborhood.v1"
)
SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_PROJECTION_SCHEMA_VERSION = 1
DEFAULT_SPATIAL_SEMANTIC_RECORD_NEIGHBORS = 12


@dataclass(frozen=True, slots=True)
class SpatialSemanticRecordNeighborhoodQuery:
    focus_session_id: str
    command_origin: str
    focus_turn_id: str | None = None
    max_neighbors: int = DEFAULT_SPATIAL_SEMANTIC_RECORD_NEIGHBORS


@dataclass(frozen=True, slots=True)
class SpatialSemanticRecordNeighborhoodProvider:
    provider_id: str
    provider_plugin_id: str | None
    capability_name: str


@dataclass(frozen=True, slots=True)
class SpatialSemanticRecord:
    record_type_id: str
    record_id: str
    revision: int
    version_brane_id: str
    label: str
    summary: str
    updated_at: str
    source_event_sequence: int


@dataclass(frozen=True, slots=True)
class SpatialSemanticRecordEdge:
    source_brane_id: str
    target_record_type_id: str
    target_record_id: str
    target_revision: int
    kind: str
    score: float
    rank: int


@dataclass(frozen=True, slots=True)
class SpatialSemanticRecordNeighborhoodResult:
    schema_id: str
    schema_version: int
    state: str
    reason_code: str | None
    reason: str | None
    focus_session_id: str
    focus_turn_id: str | None
    conversation_watermark: int
    domain_record_corpus_watermark: int
    provider: SpatialSemanticRecordNeighborhoodProvider
    truncated: bool
    records: tuple[SpatialSemanticRecord, ...]
    edges: tuple[SpatialSemanticRecordEdge, ...]


__all__ = (
    "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_PROJECTION_SCHEMA_ID",
    "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_PROJECTION_SCHEMA_VERSION",
    "SpatialSemanticRecord",
    "SpatialSemanticRecordEdge",
    "SpatialSemanticRecordNeighborhoodProvider",
    "SpatialSemanticRecordNeighborhoodQuery",
    "SpatialSemanticRecordNeighborhoodResult",
)
