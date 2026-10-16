from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.app.services.agents.conversations.messages.content import MessageContentReader
from branespace.app.services.extensions.domain_records import (
    ActivatedDomainRecordType,
)
from branespace.app.services.extensions.domain_records.dtos import (
    DomainRecordSemanticRow,
    DomainRecordSemanticSnapshot,
)
from branespace.app.services.extensions.domain_records.semantic_authorities import (
    EMPTY_DOMAIN_RECORD_CORPUS_WATERMARK,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    MAX_SPATIAL_CONTENT_OBJECT_BYTES,
)
from branespace.kernel.domain.spatial.semantic_record_neighborhood_rank_v2 import (
    MAX_SPATIAL_RECORD_V2_CANDIDATE_ITEMS,
    MAX_SPATIAL_RECORD_V2_CANDIDATE_TEXT_BYTES,
    MAX_SPATIAL_RECORD_V2_FOCUS_TEXT_BYTES,
    MAX_SPATIAL_RECORD_V2_TEXT_BYTES,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID,
    SpatialSemanticRecordNeighborhoodRankV2ContractValidationError,
    SpatialSemanticRecordNeighborhoodRankV2Request,
    SpatialSemanticRecordNeighborhoodRankV2Response,
)
from branespace.kernel.domain.substrate.message_content import (
    MessageContentValidationError,
    message_content_payload_from_bytes,
)
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectIdValidationError,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
)
from branespace.kernel.ports.relevance.spatial_candidates import (
    MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_MESSAGE_ITEMS,
    MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS,
    SpatialSemanticCandidateRecord,
    SpatialSemanticFocusPage,
    SpatialSemanticFocusPageCursor,
)

from .dtos import (
    SpatialSemanticRecord,
    SpatialSemanticRecordEdge,
    SpatialSemanticRecordNeighborhoodProvider,
)
from .dtos_v2 import (
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_VERSION,
    SpatialSemanticRecordNeighborhoodV2Result,
)
from .provider_v2 import _ProviderSelection
from .queries import (
    SpatialSemanticRecordNeighborhoodConflict,
    SpatialSemanticRecordNeighborhoodUnavailable,
)


@dataclass(frozen=True, slots=True)
class _FocusItem:
    source_message_id: str
    text: str

    def provider_payload(self) -> Mapping[str, Any]:
        return {"source_message_id": self.source_message_id, "text": self.text}


@dataclass(frozen=True, slots=True)
class _RecordItem:
    row: DomainRecordSemanticRow

    def provider_payload(self) -> Mapping[str, Any]:
        return {
            "record_type_id": self.row.record_type_id,
            "record_id": self.row.record_id,
            "revision": self.row.revision,
            "text": self.row.semantic_text,
        }


@dataclass(frozen=True, slots=True)
class _ValidatedPageItem:
    record: SpatialSemanticRecord
    edge: SpatialSemanticRecordEdge


def _validate_focus_page(
    page: object,
    *,
    focus_session_id: str,
    focus_turn_id: str | None,
    corpus_revision: int,
    cursor: SpatialSemanticFocusPageCursor | None,
) -> None:
    if page is None:
        return
    if (
        type(page) is not SpatialSemanticFocusPage
        or page.focus_session_id != focus_session_id
        or page.focus_turn_id != focus_turn_id
        or page.corpus_revision != corpus_revision
        or type(page.focus_archived) is not bool
        or not _optional_bounded_text(page.focus_title, maximum_bytes=64 * 1024)
        or type(page.records) is not tuple
        or len(page.records) > MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS
        or page.message_item_count > MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_MESSAGE_ITEMS
    ):
        raise ValueError("focus page is invalid.")
    if page.focus_archived and (page.records or page.next_cursor is not None):
        raise ValueError("archived focus page is invalid.")
    if focus_turn_id is not None and (
        cursor is not None or len(page.records) > 1 or page.next_cursor is not None
    ):
        raise ValueError("exact-turn focus page is invalid.")
    if not page.records and page.next_cursor is not None:
        raise ValueError("empty focus page is invalid.")

    coordinates: list[tuple[int, str]] = []
    message_ids: set[str] = set()
    completed_sequences: set[int] = set()
    session_updated_at: str | None = None
    for record in page.records:
        if type(record) is not SpatialSemanticCandidateRecord:
            raise TypeError("focus page record is invalid.")
        if (
            record.session_id != focus_session_id
            or record.session_title != page.focus_title
            or (focus_turn_id is not None and record.turn_id != focus_turn_id)
        ):
            raise ValueError("focus page record binding is invalid.")
        for field_name, identity in (
            ("session_id", record.session_id),
            ("turn_id", record.turn_id),
            ("submitted_message_id", record.submitted_message_id),
            ("output_message_id", record.output_message_id),
        ):
            validate_uuid(field_name, identity)
        if record.submitted_message_id == record.output_message_id:
            raise ValueError("focus page message identities overlap.")
        if record.submitted_message_id in message_ids or record.output_message_id in message_ids:
            raise ValueError("focus page message identity is duplicated.")
        message_ids.update((record.submitted_message_id, record.output_message_id))
        ObjectId(record.submitted_content_object_id)
        ObjectId(record.output_content_object_id)
        if not all(
            _required_bounded_text(value, maximum_bytes=2_048)
            for value in (
                record.session_updated_at,
                record.submitted_at,
                record.output_at,
            )
        ):
            raise ValueError("focus page timestamp is invalid.")
        if session_updated_at is None:
            session_updated_at = record.session_updated_at
        elif record.session_updated_at != session_updated_at:
            raise ValueError("focus page session timestamp is inconsistent.")
        if (
            type(record.accepted_event_sequence) is not int
            or type(record.completed_event_sequence) is not int
            or not 1 <= record.accepted_event_sequence < (1 << 63)
            or not record.accepted_event_sequence <= record.completed_event_sequence < (1 << 63)
            or record.completed_event_sequence in completed_sequences
        ):
            raise ValueError("focus page event sequence is invalid.")
        completed_sequences.add(record.completed_event_sequence)
        coordinates.append((record.accepted_event_sequence, record.turn_id))

    if coordinates != sorted(coordinates, reverse=True) or len(set(coordinates)) != len(
        coordinates
    ):
        raise ValueError("focus page record order is invalid.")
    if cursor is not None and any(
        coordinate >= cursor._sql_coordinate() for coordinate in coordinates
    ):
        raise ValueError("focus page record is outside its keyset window.")
    next_cursor = page.next_cursor
    if next_cursor is not None:
        if (
            type(next_cursor) is not SpatialSemanticFocusPageCursor
            or len(page.records) != MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS
        ):
            raise ValueError("focus page continuation is invalid.")
        next_cursor._require_binding(
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            corpus_revision=corpus_revision,
        )
        if next_cursor._sql_coordinate() != coordinates[-1]:
            raise ValueError("focus page continuation coordinate is invalid.")


def _materialize_focus_page(access, records):
    with access.message_content(records) as objects:
        return _materialize_focus_page_in_snapshot(objects, records)


def _materialize_focus_page_in_snapshot(
    objects,
    records: tuple[SpatialSemanticCandidateRecord, ...],
) -> tuple[_FocusItem, ...]:
    items: list[_FocusItem] = []
    for record in records:
        for message_id, content_object_id in (
            (record.submitted_message_id, record.submitted_content_object_id),
            (record.output_message_id, record.output_content_object_id),
        ):
            try:
                text = _read_text(MessageContentReader(objects, message_id), content_object_id)
                encoded = text.encode("utf-8", errors="strict")
            except (
                OSError,
                ObjectIdValidationError,
                ObjectNotFoundError,
                ObjectStoreIntegrityError,
                MessageContentValidationError,
                UnicodeError,
                ValueError,
            ):
                continue
            if not text or len(encoded) > MAX_SPATIAL_RECORD_V2_FOCUS_TEXT_BYTES:
                continue
            items.append(_FocusItem(source_message_id=message_id, text=text))
    return tuple(items)


def _optional_bounded_text(value: object, *, maximum_bytes: int) -> bool:
    if value is None:
        return True
    return _bounded_text(value, maximum_bytes=maximum_bytes, allow_empty=True)


def _required_bounded_text(value: object, *, maximum_bytes: int) -> bool:
    return _bounded_text(value, maximum_bytes=maximum_bytes, allow_empty=False)


def _bounded_text(value: object, *, maximum_bytes: int, allow_empty: bool) -> bool:
    if type(value) is not str or (not allow_empty and not value):
        return False
    try:
        encoded = value.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        return False
    return b"\x00" not in encoded and len(encoded) <= maximum_bytes


def _materialize_record_items(
    snapshot: DomainRecordSemanticSnapshot,
    catalog: tuple[ActivatedDomainRecordType, ...],
) -> tuple[tuple[_RecordItem, ...], bool]:
    declarations = {
        (
            item.declaring_plugin_id,
            item.declaration.record_type_id,
            item.declaration_digest,
        )
        for item in catalog
    }
    items: list[_RecordItem] = []
    aggregate = 0
    truncated = snapshot.truncated or len(snapshot.rows) > MAX_SPATIAL_RECORD_V2_CANDIDATE_ITEMS
    for row in snapshot.rows[:MAX_SPATIAL_RECORD_V2_CANDIDATE_ITEMS]:
        if (
            row.declaring_plugin_id,
            row.record_type_id,
            row.declaration_digest,
        ) not in declarations:
            truncated = True
            continue
        try:
            encoded = row.semantic_text.encode("utf-8", errors="strict")
        except UnicodeEncodeError:
            truncated = True
            continue
        if not encoded or b"\x00" in encoded or len(encoded) > MAX_SPATIAL_RECORD_V2_TEXT_BYTES:
            truncated = True
            continue
        if aggregate + len(encoded) > MAX_SPATIAL_RECORD_V2_CANDIDATE_TEXT_BYTES:
            truncated = True
            break
        items.append(_RecordItem(row=row))
        aggregate += len(encoded)
    return tuple(items), truncated


def _record_watermark(snapshot: DomainRecordSemanticSnapshot) -> str:
    return snapshot.corpus_watermark or EMPTY_DOMAIN_RECORD_CORPUS_WATERMARK


def _read_text(objects: MessageContentReader, content_object_id: str) -> str:
    content = objects.get_bounded(
        ObjectId(content_object_id),
        max_bytes=MAX_SPATIAL_CONTENT_OBJECT_BYTES,
    )
    if content is None:
        raise ValueError("message content exceeds the closed object bound.")
    payload = message_content_payload_from_bytes(content)
    return "\n\n".join(block["text"] for block in payload["blocks"])


def _public_record(row: DomainRecordSemanticRow) -> SpatialSemanticRecord:
    return SpatialSemanticRecord(
        record_type_id=row.record_type_id,
        record_id=row.record_id,
        revision=row.revision,
        version_brane_id=row.current_version_brane_id,
        label=_bounded_scalars(row.label, maximum=160),
        summary=_bounded_scalars(row.summary, maximum=512),
        updated_at=row.changed_at,
        source_event_sequence=row.changed_event_sequence,
    )


def _page_item(
    *,
    row: DomainRecordSemanticRow,
    source_message_id: str,
    rank: int,
    score_micros: int,
) -> _ValidatedPageItem:
    return _ValidatedPageItem(
        record=_public_record(row),
        edge=SpatialSemanticRecordEdge(
            source_brane_id=source_message_id,
            target_record_type_id=row.record_type_id,
            target_record_id=row.record_id,
            target_revision=row.revision,
            kind="semantic_similarity",
            score=score_micros / 1_000_000,
            rank=rank,
        ),
    )


def _page_item_payload(item: _ValidatedPageItem) -> Mapping[str, object]:
    return {
        "record": {
            "record_type_id": item.record.record_type_id,
            "record_id": item.record.record_id,
            "revision": item.record.revision,
            "version_brane_id": item.record.version_brane_id,
            "label": item.record.label,
            "summary": item.record.summary,
            "updated_at": item.record.updated_at,
            "source_event_sequence": item.record.source_event_sequence,
        },
        "edge": {
            "source_brane_id": item.edge.source_brane_id,
            "target_record_type_id": item.edge.target_record_type_id,
            "target_record_id": item.edge.target_record_id,
            "target_revision": item.edge.target_revision,
            "kind": item.edge.kind,
            "score": item.edge.score,
            "rank": item.edge.rank,
        },
    }


def _page_item_from_payload(payload: Mapping[str, object]) -> _ValidatedPageItem:
    if set(payload) != {"record", "edge"}:
        raise ValueError("semantic-record page item is invalid.")
    record_payload = payload["record"]
    edge_payload = payload["edge"]
    if not isinstance(record_payload, Mapping) or not isinstance(edge_payload, Mapping):
        raise ValueError("semantic-record page item is invalid.")
    if set(record_payload) != {
        "record_type_id",
        "record_id",
        "revision",
        "version_brane_id",
        "label",
        "summary",
        "updated_at",
        "source_event_sequence",
    } or set(edge_payload) != {
        "source_brane_id",
        "target_record_type_id",
        "target_record_id",
        "target_revision",
        "kind",
        "score",
        "rank",
    }:
        raise ValueError("semantic-record page item is invalid.")
    record = SpatialSemanticRecord(
        record_type_id=_required_text(record_payload["record_type_id"]),
        record_id=_required_text(record_payload["record_id"]),
        revision=_positive_int(record_payload["revision"]),
        version_brane_id=_required_text(record_payload["version_brane_id"]),
        label=_required_text(record_payload["label"]),
        summary=_text(record_payload["summary"]),
        updated_at=_required_text(record_payload["updated_at"]),
        source_event_sequence=_positive_int(record_payload["source_event_sequence"]),
    )
    score = edge_payload["score"]
    if (
        isinstance(score, bool)
        or not isinstance(score, int | float)
        or not math.isfinite(score)
        or not 0 <= score <= 1
    ):
        raise ValueError("semantic-record page score is invalid.")
    edge = SpatialSemanticRecordEdge(
        source_brane_id=_required_text(edge_payload["source_brane_id"]),
        target_record_type_id=_required_text(edge_payload["target_record_type_id"]),
        target_record_id=_required_text(edge_payload["target_record_id"]),
        target_revision=_positive_int(edge_payload["target_revision"]),
        kind=_required_text(edge_payload["kind"]),
        score=float(score),
        rank=_positive_int(edge_payload["rank"]),
    )
    if (
        edge.kind != "semantic_similarity"
        or edge.target_record_type_id != record.record_type_id
        or edge.target_record_id != record.record_id
        or edge.target_revision != record.revision
    ):
        raise ValueError("semantic-record page edge is invalid.")
    return _ValidatedPageItem(record=record, edge=edge)


def _validate_rank_envelope(
    request: SpatialSemanticRecordNeighborhoodRankV2Request,
    response: SpatialSemanticRecordNeighborhoodRankV2Response,
) -> None:
    try:
        if (
            response.operation != "rank"
            or response.payload["snapshot_id"] != request.payload["snapshot_id"]
            or response.payload["provider_snapshot_id"] != request.payload["provider_snapshot_id"]
            or response.payload["snapshot_generation"] != request.payload["snapshot_generation"]
            or len(response.neighbors) > request.payload["max_results"]
        ):
            raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                "rank response does not match the exact request."
            )
        records = {
            (item["record_type_id"], item["record_id"]): item["revision"]
            for item in request.record_items
        }
        for neighbor in response.neighbors:
            target = (
                neighbor["target_record_type_id"],
                neighbor["target_record_id"],
            )
            if target not in records or records[target] != neighbor["target_revision"]:
                raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                    "rank response target is outside the exact record snapshot."
                )
    except SpatialSemanticRecordNeighborhoodRankV2ContractValidationError as exc:
        raise SpatialSemanticRecordNeighborhoodUnavailable(
            "whole-conversation semantic-record provider response is invalid."
        ) from exc


def _bounded_scalars(value: str, *, maximum: int) -> str:
    if len(value) <= maximum:
        return value
    return value[: maximum - 1].rstrip() + "…"


def _required_text(value: object) -> str:
    if type(value) is not str or not value:
        raise ValueError("semantic-record page text is invalid.")
    return value


def _text(value: object) -> str:
    if type(value) is not str:
        raise ValueError("semantic-record page text is invalid.")
    return value


def _positive_int(value: object) -> int:
    if type(value) is not int or value < 1:
        raise ValueError("semantic-record page integer is invalid.")
    return value


def _validate_deadline(value: float, field_name: str) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError(f"{field_name} must be a finite positive number.")


def _uuid(value: str, field_name: str) -> str:
    try:
        return validate_uuid(field_name, value)
    except AgentSessionTurnValidationError as exc:
        raise SpatialSemanticRecordNeighborhoodConflict(f"{field_name} is invalid.") from exc


def _caller_coordinate(value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise SpatialSemanticRecordNeighborhoodConflict("caller_coordinate is invalid.")
    try:
        encoded = value.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise SpatialSemanticRecordNeighborhoodConflict("caller_coordinate is invalid.") from exc
    if b"\x00" in encoded or len(encoded) > 2_048:
        raise SpatialSemanticRecordNeighborhoodConflict("caller_coordinate is invalid.")
    return value


def _result_from_items(
    *,
    items: tuple[_ValidatedPageItem, ...],
    focus_session_id: str,
    focus_turn_id: str | None,
    revision: int,
    record_watermark: str,
    provider: SpatialSemanticRecordNeighborhoodProvider | None,
    candidate_snapshot_truncated: bool,
    next_cursor: str | None,
) -> SpatialSemanticRecordNeighborhoodV2Result:
    return _result(
        state="ready",
        reason_code=None,
        reason=None,
        focus_session_id=focus_session_id,
        focus_turn_id=focus_turn_id,
        revision=revision,
        record_watermark=record_watermark,
        provider=provider,
        candidate_snapshot_truncated=candidate_snapshot_truncated,
        next_cursor=next_cursor,
        records=tuple(item.record for item in items),
        edges=tuple(item.edge for item in items),
    )


def _selection_failure(
    *,
    selection: _ProviderSelection,
    focus_session_id: str,
    focus_turn_id: str | None,
    revision: int,
    record_watermark: str,
    candidate_snapshot_truncated: bool,
) -> SpatialSemanticRecordNeighborhoodV2Result:
    denied = selection.state == "denied"
    return _result(
        state="denied" if denied else "unavailable",
        reason_code="provider_admission_denied" if denied else "provider_unavailable",
        reason=(
            "Core did not admit the exact semantic-record provider."
            if denied
            else "The exact semantic-record provider is unavailable."
        ),
        focus_session_id=focus_session_id,
        focus_turn_id=focus_turn_id,
        revision=revision,
        record_watermark=record_watermark,
        provider=selection.provider,
        candidate_snapshot_truncated=candidate_snapshot_truncated,
    )


def _result(
    *,
    state: str,
    reason_code: str | None,
    reason: str | None,
    focus_session_id: str,
    focus_turn_id: str | None,
    revision: int,
    record_watermark: str,
    provider: SpatialSemanticRecordNeighborhoodProvider | None,
    candidate_snapshot_truncated: bool,
    next_cursor: str | None = None,
    records: tuple[SpatialSemanticRecord, ...] = (),
    edges: tuple[SpatialSemanticRecordEdge, ...] = (),
) -> SpatialSemanticRecordNeighborhoodV2Result:
    return SpatialSemanticRecordNeighborhoodV2Result(
        schema_id=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_ID,
        schema_version=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_VERSION),
        state=state,
        reason_code=reason_code,
        reason=reason,
        focus_session_id=focus_session_id,
        focus_turn_id=focus_turn_id,
        conversation_watermark=revision,
        domain_record_corpus_watermark=record_watermark,
        provider=provider
        or SpatialSemanticRecordNeighborhoodProvider(
            provider_id=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID),
            provider_plugin_id=None,
            capability_name=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME),
        ),
        candidate_snapshot_truncated=candidate_snapshot_truncated,
        next_cursor=next_cursor,
        records=records,
        edges=edges,
    )
