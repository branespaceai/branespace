"""Bounded local text and presentation for spatial candidates."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.app.services.agents.conversations.messages.content import MessageContentReader
from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    MAX_SPATIAL_CONTENT_OBJECT_BYTES,
    MAX_SPATIAL_PREVIEW_CHARACTERS,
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
from branespace.kernel.ports.relevance.spatial_candidates import SpatialSemanticCandidateRecord

from .dtos import SpatialSemanticNeighborhoodNode

_SPACE_PATTERN = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class _MaterializedItem:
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


def materialize_records(access, records, **bounds):
    with access.message_content(records) as objects:
        return materialize_records_in_snapshot(objects, records, **bounds)


def materialize_records_in_snapshot(
    objects,
    records: tuple[SpatialSemanticCandidateRecord, ...],
    *,
    is_focus: bool,
    maximum_items: int,
    maximum_text_bytes: int,
) -> tuple[tuple[_MaterializedItem, ...], bool]:
    items: list[_MaterializedItem] = []
    aggregate = 0
    truncated = False
    for record in records:
        pair: list[_MaterializedItem] = []
        try:
            pair.append(
                _MaterializedItem(
                    message_id=record.submitted_message_id,
                    session_id=record.session_id,
                    turn_id=record.turn_id,
                    role="user",
                    text=_read_text(
                        MessageContentReader(objects, record.submitted_message_id),
                        record.submitted_content_object_id,
                    ),
                    created_at=record.submitted_at,
                    event_sequence=record.accepted_event_sequence,
                    session_title=record.session_title,
                    is_focus=is_focus,
                )
            )
            pair.append(
                _MaterializedItem(
                    message_id=record.output_message_id,
                    session_id=record.session_id,
                    turn_id=record.turn_id,
                    role="assistant",
                    text=_read_text(
                        MessageContentReader(objects, record.output_message_id),
                        record.output_content_object_id,
                    ),
                    created_at=record.output_at,
                    event_sequence=record.completed_event_sequence,
                    session_title=record.session_title,
                    is_focus=is_focus,
                )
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
            truncated = True
            continue
        pair_bytes = sum(len(item.text.encode("utf-8")) for item in pair)
        if len(items) + len(pair) > maximum_items or aggregate + pair_bytes > maximum_text_bytes:
            truncated = True
            break
        items.extend(pair)
        aggregate += pair_bytes
    return tuple(items), truncated


def _read_text(
    objects: MessageContentReader,
    content_object_id: str,
    *,
    max_bytes: int = MAX_SPATIAL_CONTENT_OBJECT_BYTES,
) -> str:
    content = objects.get_bounded(
        ObjectId(content_object_id),
        max_bytes=max_bytes,
    )
    if content is None:
        raise ValueError("message content exceeds the closed object bound.")
    payload = message_content_payload_from_bytes(content)
    return "\n\n".join(block["text"] for block in payload["blocks"])


def _node(item: _MaterializedItem) -> SpatialSemanticNeighborhoodNode:
    summary = _preview(item.text)
    return SpatialSemanticNeighborhoodNode(
        brane_id=item.message_id,
        session_id=item.session_id,
        turn_id=item.turn_id,
        role=item.role,
        title=item.session_title or _preview(item.text, maximum=80),
        summary=summary,
        created_at=item.created_at,
        source_event_sequence=item.event_sequence,
        is_focus=item.is_focus,
    )


def _preview(value: str, *, maximum: int = MAX_SPATIAL_PREVIEW_CHARACTERS) -> str:
    normalized = _SPACE_PATTERN.sub(" ", value).strip()
    if len(normalized) <= maximum:
        return normalized
    return normalized[: maximum - 1].rstrip() + "…"
