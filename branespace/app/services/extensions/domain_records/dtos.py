from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class DomainRecordCommandAuthority:
    """Host-issued lineage; plugins receive neither this value nor command services."""

    command_origin: str
    actor_id: str
    caller_plugin_id: str

    def __post_init__(self) -> None:
        for value in (self.command_origin, self.actor_id, self.caller_plugin_id):
            if type(value) is not str or not value or value != value.strip():
                raise ValueError("Domain-record command authority is invalid.")


@dataclass(frozen=True, slots=True)
class DomainRecordDisplayResult:
    declaring_plugin_id: str
    record_type_id: str
    declaration_digest: str
    record_id: str
    revision: int
    lifecycle_state: str
    label: str
    summary: str
    created_event_sequence: int
    created_at: str
    changed_event_sequence: int
    changed_at: str


@dataclass(frozen=True, slots=True)
class DomainRecordReadResult:
    record: DomainRecordDisplayResult
    version_brane_id: str
    document: Mapping[str, Any] | None
    corpus_revision: int


@dataclass(frozen=True, slots=True)
class DomainRecordRelevanceSource:
    """Exact canonical record version admitted for relevance materialization.

    This transport-neutral, application-private DTO gives projection
    maintenance the flat canonical currentness coordinates needed to build
    relevance material without fabricating a target.
    """

    declaring_plugin_id: str
    record_type_id: str
    declaration_digest: str
    record_id: str
    revision: int
    current_version_brane_id: str
    lifecycle_state: str
    document: Mapping[str, Any] | None
    corpus_revision: int
    changed_event_sequence: int


@dataclass(frozen=True, slots=True)
class DomainRecordPageResult:
    declaring_plugin_id: str
    record_type_id: str
    declaration_digest: str
    corpus_revision: int
    records: tuple[DomainRecordDisplayResult, ...]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class DomainRecordMutationResult:
    declaring_plugin_id: str
    record_type_id: str
    declaration_digest: str
    action_id: str
    result_state: str
    record_id: str | None
    revision: int | None
    lifecycle_state: str | None
    corpus_revision: int | None
    replayed: bool


@dataclass(frozen=True, slots=True)
class DomainRecordSemanticSnapshot:
    corpus_revision: int | None
    latest_event_sequence: int
    rows: tuple[DomainRecordSemanticRow, ...]
    corpus_watermark: str | None = None
    truncated: bool = False


@dataclass(frozen=True, slots=True)
class DomainRecordSemanticRow:
    declaring_plugin_id: str
    record_type_id: str
    declaration_digest: str
    record_id: str
    revision: int
    current_version_brane_id: str
    content_object_id: str
    label: str
    summary: str
    semantic_text: str
    created_event_sequence: int
    changed_event_sequence: int
    changed_at: str
    authority_coordinate_digest: str | None = None
