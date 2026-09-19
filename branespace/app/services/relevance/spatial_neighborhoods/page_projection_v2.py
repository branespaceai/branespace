from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.relevance.spatial_neighborhoods import (
    MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_MESSAGE_ITEMS,
    MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS,
    SpatialSemanticCandidateRecord,
    SpatialSemanticCandidateStoreError,
    SpatialSemanticFocusPage,
    SpatialSemanticFocusPageCursor,
    SpatialSemanticFocusPageValidationError,
    read_spatial_semantic_candidate_snapshot,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnValidationError,
    validate_session_title,
    validate_timestamp,
    validate_uuid,
)
from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    MAX_SPATIAL_PREVIEW_CHARACTERS,
)
from branespace.kernel.domain.spatial.semantic_neighborhood_rank_v2 import (
    MAX_SPATIAL_V2_CONTENT_OBJECT_BYTES,
    MAX_SPATIAL_V2_FOCUS_BATCH_ITEMS,
    MAX_SPATIAL_V2_FOCUS_BATCH_TEXT_BYTES,
    MAX_SPATIAL_V2_RESULTS,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID,
    SpatialSemanticNeighborhoodRankV2ContractValidationError,
    SpatialSemanticNeighborhoodRankV2Request,
    SpatialSemanticNeighborhoodRankV2Response,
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

from .dtos import (
    SpatialSemanticNeighborhoodEdge,
    SpatialSemanticNeighborhoodNode,
    SpatialSemanticNeighborhoodProvider,
)
from .dtos_v2 import (
    SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_VERSION,
    SpatialSemanticNeighborhoodV2Result,
)
from .provider_v2 import _ProviderSelection
from .queries import (
    SpatialSemanticNeighborhoodConflict,
    SpatialSemanticNeighborhoodUnavailable,
)

_MAX_CALLER_COORDINATE_BYTES = 2_048


@dataclass(frozen=True, slots=True)
class _MaterializedMessage:
    message_id: str
    session_id: str
    turn_id: str
    role: str
    text: str
    created_at: str
    event_sequence: int
    session_title: str | None
    is_focus: bool

    def provider_payload(self) -> Mapping[str, Any]:
        return {
            "message_id": self.message_id,
            "session_id": self.session_id,
            "text": self.text,
        }


@dataclass(frozen=True, slots=True)
class _ValidatedPageItem:
    source: SpatialSemanticNeighborhoodNode
    target: SpatialSemanticNeighborhoodNode
    edge: SpatialSemanticNeighborhoodEdge


_SIGNED_64_MAX = (1 << 63) - 1


def _validate_focus_page_cursor(
    cursor: SpatialSemanticFocusPageCursor | None,
    *,
    focus_session_id: str,
    focus_turn_id: str | None,
    corpus_revision: int,
) -> None:
    if cursor is None:
        return
    if type(cursor) is not SpatialSemanticFocusPageCursor or focus_turn_id is not None:
        raise SpatialSemanticFocusPageValidationError("focus page cursor is invalid.")
    cursor._require_binding(
        focus_session_id=focus_session_id,
        focus_turn_id=focus_turn_id,
        corpus_revision=corpus_revision,
    )


def _validate_focus_page(
    page: SpatialSemanticFocusPage | None,
    *,
    requested_focus_session_id: str,
    requested_focus_turn_id: str | None,
    requested_corpus_revision: int,
    requested_cursor: SpatialSemanticFocusPageCursor | None,
) -> None:
    if page is None:
        return
    if (
        type(page) is not SpatialSemanticFocusPage
        or page.focus_session_id != requested_focus_session_id
        or page.focus_turn_id != requested_focus_turn_id
        or page.corpus_revision != requested_corpus_revision
        or type(page.focus_archived) is not bool
        or type(page.records) is not tuple
        or len(page.records) > MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS
        or len(page.records) * 2 > MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_MESSAGE_ITEMS
    ):
        raise SpatialSemanticFocusPageValidationError("focus page is invalid.")
    try:
        if page.focus_title is not None:
            validate_session_title(page.focus_title)
        if page.focus_archived:
            if page.records or page.next_cursor is not None:
                raise SpatialSemanticFocusPageValidationError("focus page is invalid.")
            return

        coordinates: list[tuple[int, str]] = []
        message_ids: set[str] = set()
        turn_ids: set[str] = set()
        for record in page.records:
            coordinate, record_message_ids = _validate_focus_page_record(
                record,
                requested_focus_session_id=requested_focus_session_id,
                requested_focus_turn_id=requested_focus_turn_id,
            )
            if coordinate[1] in turn_ids or message_ids.intersection(record_message_ids):
                raise SpatialSemanticFocusPageValidationError("focus page is invalid.")
            turn_ids.add(coordinate[1])
            message_ids.update(record_message_ids)
            coordinates.append(coordinate)

        if coordinates != sorted(coordinates, reverse=True):
            raise SpatialSemanticFocusPageValidationError("focus page order is invalid.")
        if requested_focus_turn_id is not None and len(coordinates) > 1:
            raise SpatialSemanticFocusPageValidationError("exact focus page is invalid.")
        if requested_cursor is not None:
            cursor_coordinate = requested_cursor._sql_coordinate()
            if any(coordinate >= cursor_coordinate for coordinate in coordinates):
                raise SpatialSemanticFocusPageValidationError(
                    "focus page does not follow its cursor."
                )

        next_cursor = page.next_cursor
        if next_cursor is None:
            return
        if (
            requested_focus_turn_id is not None
            or len(coordinates) != MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS
        ):
            raise SpatialSemanticFocusPageValidationError("focus page cursor is invalid.")
        _validate_focus_page_cursor(
            next_cursor,
            focus_session_id=requested_focus_session_id,
            focus_turn_id=requested_focus_turn_id,
            corpus_revision=requested_corpus_revision,
        )
        if next_cursor._sql_coordinate() != coordinates[-1]:
            raise SpatialSemanticFocusPageValidationError("focus page cursor is invalid.")
    except SpatialSemanticFocusPageValidationError:
        raise
    except (
        AgentSessionTurnValidationError,
        ObjectIdValidationError,
        TypeError,
        ValueError,
    ) as exc:
        raise SpatialSemanticFocusPageValidationError("focus page is invalid.") from exc


def _validate_focus_page_record(
    record: object,
    *,
    requested_focus_session_id: str,
    requested_focus_turn_id: str | None,
) -> tuple[tuple[int, str], frozenset[str]]:
    if type(record) is not SpatialSemanticCandidateRecord:
        raise SpatialSemanticFocusPageValidationError("focus page record is invalid.")
    session_id = validate_uuid("session_id", record.session_id)
    turn_id = validate_uuid("turn_id", record.turn_id)
    submitted_message_id = validate_uuid(
        "submitted_message_id",
        record.submitted_message_id,
    )
    output_message_id = validate_uuid("output_message_id", record.output_message_id)
    ObjectId(record.submitted_content_object_id)
    ObjectId(record.output_content_object_id)
    validate_timestamp(record.session_updated_at)
    validate_timestamp(record.submitted_at)
    validate_timestamp(record.output_at)
    if record.session_title is not None:
        validate_session_title(record.session_title)
    if (
        session_id != requested_focus_session_id
        or (requested_focus_turn_id is not None and turn_id != requested_focus_turn_id)
        or submitted_message_id == output_message_id
        or type(record.accepted_event_sequence) is not int
        or not 1 <= record.accepted_event_sequence <= _SIGNED_64_MAX
        or type(record.completed_event_sequence) is not int
        or not record.accepted_event_sequence <= record.completed_event_sequence <= _SIGNED_64_MAX
    ):
        raise SpatialSemanticFocusPageValidationError("focus page record is invalid.")
    return (
        (record.accepted_event_sequence, turn_id),
        frozenset((submitted_message_id, output_message_id)),
    )


def _read_candidate_snapshot(
    *,
    app_home: Path,
    focus_session_id: str,
    focus_turn_id: str | None,
) -> Any:
    try:
        return read_spatial_semantic_candidate_snapshot(
            app_home=app_home,
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
        )
    except (SpatialSemanticCandidateStoreError, AgentSessionTurnValidationError) as exc:
        raise SpatialSemanticNeighborhoodUnavailable(
            "semantic candidate facts are unavailable."
        ) from exc


def _materialize_records(
    *,
    app_home: Path,
    records: tuple[SpatialSemanticCandidateRecord, ...],
    is_focus: bool,
    maximum_items: int,
    maximum_text_bytes: int,
) -> tuple[tuple[_MaterializedMessage, ...], bool]:
    objects = LocalObjectStore(root=app_home / "objects")
    items: list[_MaterializedMessage] = []
    aggregate = 0
    excluded = False
    for record in records:
        descriptors = (
            (
                record.submitted_message_id,
                "user",
                record.submitted_content_object_id,
                record.submitted_at,
                record.accepted_event_sequence,
            ),
            (
                record.output_message_id,
                "assistant",
                record.output_content_object_id,
                record.output_at,
                record.completed_event_sequence,
            ),
        )
        for message_id, role, object_id, created_at, event_sequence in descriptors:
            try:
                item = _MaterializedMessage(
                    message_id=message_id,
                    session_id=record.session_id,
                    turn_id=record.turn_id,
                    role=role,
                    text=_read_text(objects, object_id),
                    created_at=created_at,
                    event_sequence=event_sequence,
                    session_title=record.session_title,
                    is_focus=is_focus,
                )
            except (
                OSError,
                ObjectIdValidationError,
                ObjectNotFoundError,
                ObjectStoreIntegrityError,
                MessageContentValidationError,
                UnicodeError,
                ValueError,
            ):
                excluded = True
                continue
            item_bytes = len(item.text.encode("utf-8"))
            if len(items) + 1 > maximum_items or aggregate + item_bytes > maximum_text_bytes:
                return tuple(items), True
            items.append(item)
            aggregate += item_bytes
    return tuple(items), excluded


def _focus_batches(
    items: tuple[_MaterializedMessage, ...],
) -> tuple[tuple[_MaterializedMessage, ...], ...]:
    batches: list[tuple[_MaterializedMessage, ...]] = []
    batch: list[_MaterializedMessage] = []
    batch_bytes = 0
    for item in items:
        item_bytes = len(item.text.encode("utf-8"))
        if item_bytes > MAX_SPATIAL_V2_FOCUS_BATCH_TEXT_BYTES:
            raise SpatialSemanticNeighborhoodUnavailable(
                "eligible focus message exceeds its closed content bound."
            )
        if batch and (
            len(batch) == MAX_SPATIAL_V2_FOCUS_BATCH_ITEMS
            or batch_bytes + item_bytes > MAX_SPATIAL_V2_FOCUS_BATCH_TEXT_BYTES
        ):
            batches.append(tuple(batch))
            batch = []
            batch_bytes = 0
        batch.append(item)
        batch_bytes += item_bytes
    if batch:
        batches.append(tuple(batch))
    return tuple(batches)


def _read_text(objects: LocalObjectStore, content_object_id: str) -> str:
    content = objects.get_bounded(
        ObjectId(content_object_id),
        max_bytes=MAX_SPATIAL_V2_CONTENT_OBJECT_BYTES,
    )
    if content is None:
        raise ValueError("message content exceeds the closed object bound.")
    payload = message_content_payload_from_bytes(content)
    return "\n\n".join(block["text"] for block in payload["blocks"])


def _public_node(item: _MaterializedMessage) -> SpatialSemanticNeighborhoodNode:
    title = item.session_title or (
        "Current conversation" if item.is_focus else "Related conversation"
    )
    compact = " ".join(item.text.split())
    if len(compact) > MAX_SPATIAL_PREVIEW_CHARACTERS:
        compact = compact[: MAX_SPATIAL_PREVIEW_CHARACTERS - 1].rstrip() + "…"
    return SpatialSemanticNeighborhoodNode(
        brane_id=item.message_id,
        session_id=item.session_id,
        turn_id=item.turn_id,
        role=item.role,
        title=title,
        summary=compact,
        created_at=item.created_at,
        source_event_sequence=item.event_sequence,
        is_focus=item.is_focus,
    )


def _page_item(
    *,
    source: _MaterializedMessage,
    target: _MaterializedMessage,
    rank: int,
    score_micros: int,
) -> _ValidatedPageItem:
    return _ValidatedPageItem(
        source=_public_node(source),
        target=_public_node(target),
        edge=SpatialSemanticNeighborhoodEdge(
            source_brane_id=source.message_id,
            target_brane_id=target.message_id,
            kind="semantic_similarity",
            score=score_micros / 1_000_000,
            rank=rank,
        ),
    )


def _validate_rank_response_envelope(
    request: SpatialSemanticNeighborhoodRankV2Request,
    response: SpatialSemanticNeighborhoodRankV2Response,
) -> None:
    """Correlate every rank fact that is provable before source re-reading."""

    try:
        if request.operation != "rank" or response.operation != "rank":
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "rank response operation does not match request."
            )
        if response.payload["snapshot_id"] != request.payload["snapshot_id"]:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "rank response snapshot_id does not match request."
            )
        if response.payload["provider_snapshot_id"] != request.payload["provider_snapshot_id"]:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "rank response provider_snapshot_id does not match request."
            )
        if response.payload["snapshot_generation"] != request.payload["snapshot_generation"]:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "rank response snapshot_generation does not match request."
            )
        if len(response.neighbors) > request.payload["max_results"]:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "rank response exceeds the requested result bound."
            )
        candidates = {item["message_id"]: item["session_id"] for item in request.candidate_items}
        for neighbor in response.neighbors:
            target_id = neighbor["target_message_id"]
            if target_id not in candidates:
                raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                    "rank response target is outside candidate_items."
                )
            if neighbor["target_session_id"] != candidates[target_id]:
                raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                    "rank response target session does not match candidate_items."
                )
    except SpatialSemanticNeighborhoodRankV2ContractValidationError as exc:
        raise SpatialSemanticNeighborhoodUnavailable(
            "whole-conversation semantic provider response is invalid."
        ) from exc


_PAGE_ITEM_FIELDS = frozenset(("source", "target", "edge"))


_PAGE_NODE_FIELDS = frozenset(
    (
        "brane_id",
        "session_id",
        "turn_id",
        "role",
        "title",
        "summary",
        "created_at",
        "source_event_sequence",
        "is_focus",
    )
)


_PAGE_EDGE_FIELDS = frozenset(("source_brane_id", "target_brane_id", "kind", "score", "rank"))


def _page_item_payload(item: _ValidatedPageItem) -> Mapping[str, object]:
    return {
        "source": _page_node_payload(item.source),
        "target": _page_node_payload(item.target),
        "edge": {
            "source_brane_id": item.edge.source_brane_id,
            "target_brane_id": item.edge.target_brane_id,
            "kind": item.edge.kind,
            "score": item.edge.score,
            "rank": item.edge.rank,
        },
    }


def _page_node_payload(node: SpatialSemanticNeighborhoodNode) -> Mapping[str, object]:
    return {
        "brane_id": node.brane_id,
        "session_id": node.session_id,
        "turn_id": node.turn_id,
        "role": node.role,
        "title": node.title,
        "summary": node.summary,
        "created_at": node.created_at,
        "source_event_sequence": node.source_event_sequence,
        "is_focus": node.is_focus,
    }


def _page_item_from_payload(value: Mapping[str, object]) -> _ValidatedPageItem:
    if not isinstance(value, Mapping) or set(value) != _PAGE_ITEM_FIELDS:
        raise ValueError("semantic page item is invalid.")
    source = _page_node_from_payload(value["source"], expected_focus=True)
    target = _page_node_from_payload(value["target"], expected_focus=False)
    edge_value = value["edge"]
    if not isinstance(edge_value, Mapping) or set(edge_value) != _PAGE_EDGE_FIELDS:
        raise ValueError("semantic page edge is invalid.")
    source_brane_id = _page_text(edge_value["source_brane_id"], "source_brane_id")
    target_brane_id = _page_text(edge_value["target_brane_id"], "target_brane_id")
    kind = _page_text(edge_value["kind"], "kind")
    score = edge_value["score"]
    rank = edge_value["rank"]
    if (
        source_brane_id != source.brane_id
        or target_brane_id != target.brane_id
        or source_brane_id == target_brane_id
        or kind != "semantic_similarity"
        or isinstance(score, bool)
        or not isinstance(score, int | float)
        or not math.isfinite(score)
        or not 0 <= score <= 1
        or type(rank) is not int
        or not 1 <= rank <= MAX_SPATIAL_V2_RESULTS
    ):
        raise ValueError("semantic page edge is invalid.")
    return _ValidatedPageItem(
        source=source,
        target=target,
        edge=SpatialSemanticNeighborhoodEdge(
            source_brane_id=source_brane_id,
            target_brane_id=target_brane_id,
            kind=kind,
            score=float(score),
            rank=rank,
        ),
    )


def _page_node_from_payload(
    value: object,
    *,
    expected_focus: bool,
) -> SpatialSemanticNeighborhoodNode:
    if not isinstance(value, Mapping) or set(value) != _PAGE_NODE_FIELDS:
        raise ValueError("semantic page node is invalid.")
    brane_id = _page_uuid(value["brane_id"], "brane_id")
    session_id = _page_uuid(value["session_id"], "session_id")
    turn_id = _page_uuid(value["turn_id"], "turn_id")
    role = _page_text(value["role"], "role")
    title = _page_text(value["title"], "title", allow_empty=True)
    summary = _page_text(value["summary"], "summary", allow_empty=True)
    created_at = _page_text(value["created_at"], "created_at")
    event_sequence = value["source_event_sequence"]
    is_focus = value["is_focus"]
    if (
        role not in {"user", "assistant"}
        or type(event_sequence) is not int
        or event_sequence < 0
        or type(is_focus) is not bool
        or is_focus is not expected_focus
    ):
        raise ValueError("semantic page node is invalid.")
    return SpatialSemanticNeighborhoodNode(
        brane_id=brane_id,
        session_id=session_id,
        turn_id=turn_id,
        role=role,
        title=title,
        summary=summary,
        created_at=created_at,
        source_event_sequence=event_sequence,
        is_focus=is_focus,
    )


def _page_uuid(value: object, field_name: str) -> str:
    if type(value) is not str:
        raise ValueError(f"{field_name} is invalid.")
    try:
        return validate_uuid(field_name, value)
    except AgentSessionTurnValidationError as exc:
        raise ValueError(f"{field_name} is invalid.") from exc


def _page_text(value: object, field_name: str, *, allow_empty: bool = False) -> str:
    if (
        type(value) is not str
        or (not allow_empty and not value)
        or len(value.encode("utf-8")) > 4_096
    ):
        raise ValueError(f"{field_name} is invalid.")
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
        raise SpatialSemanticNeighborhoodConflict(f"{field_name} is invalid.") from exc


def _caller_coordinate(value: object) -> str:
    if (
        type(value) is not str
        or not value
        or len(value.encode("utf-8")) > _MAX_CALLER_COORDINATE_BYTES
    ):
        raise SpatialSemanticNeighborhoodConflict("caller_coordinate is invalid.")
    return value


def _result_from_items(
    *,
    items: tuple[_ValidatedPageItem, ...],
    focus_session_id: str,
    focus_turn_id: str | None,
    revision: int,
    provider: SpatialSemanticNeighborhoodProvider | None,
    candidate_snapshot_truncated: bool,
    next_cursor: str | None,
) -> SpatialSemanticNeighborhoodV2Result:
    node_by_id: dict[str, SpatialSemanticNeighborhoodNode] = {}
    for item in items:
        node_by_id[item.source.brane_id] = item.source
        node_by_id[item.target.brane_id] = item.target
    return _result(
        state="ready",
        reason_code=None,
        reason=None,
        focus_session_id=focus_session_id,
        focus_turn_id=focus_turn_id,
        revision=revision,
        provider=provider,
        candidate_snapshot_truncated=candidate_snapshot_truncated,
        next_cursor=next_cursor,
        nodes=tuple(sorted(node_by_id.values(), key=lambda node: node.brane_id)),
        edges=tuple(item.edge for item in items),
    )


def _selection_failure(
    *,
    selection: _ProviderSelection,
    focus_session_id: str,
    focus_turn_id: str | None,
    revision: int,
) -> SpatialSemanticNeighborhoodV2Result:
    denied = selection.state == "denied"
    return _result(
        state="denied" if denied else "unavailable",
        reason_code="provider_admission_denied" if denied else "provider_unavailable",
        reason=(
            "Core did not admit the exact semantic-neighborhood provider."
            if denied
            else "The exact semantic-neighborhood provider is unavailable."
        ),
        focus_session_id=focus_session_id,
        focus_turn_id=focus_turn_id,
        revision=revision,
        provider=selection.provider,
        candidate_snapshot_truncated=False,
    )


def _result(
    *,
    state: str,
    reason_code: str | None,
    reason: str | None,
    focus_session_id: str,
    focus_turn_id: str | None,
    revision: int,
    provider: SpatialSemanticNeighborhoodProvider | None,
    candidate_snapshot_truncated: bool,
    next_cursor: str | None = None,
    nodes: tuple[SpatialSemanticNeighborhoodNode, ...] = (),
    edges: tuple[SpatialSemanticNeighborhoodEdge, ...] = (),
) -> SpatialSemanticNeighborhoodV2Result:
    return SpatialSemanticNeighborhoodV2Result(
        schema_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_ID,
        schema_version=SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_VERSION,
        state=state,
        reason_code=reason_code,
        reason=reason,
        focus_session_id=focus_session_id,
        focus_turn_id=focus_turn_id,
        conversation_watermark=revision,
        provider=provider
        or SpatialSemanticNeighborhoodProvider(
            provider_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID,
            provider_plugin_id=None,
            capability_name=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME,
        ),
        candidate_snapshot_truncated=candidate_snapshot_truncated,
        next_cursor=next_cursor,
        nodes=nodes,
        edges=edges,
    )
