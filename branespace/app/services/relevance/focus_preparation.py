"""Bounded completed-conversation material for relevance queries."""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from branespace.app.services.agent_sessions.commands import AgentSessionUnavailable
from branespace.app.services.agent_sessions.corpus_revision import (
    read_agent_session_corpus_revision,
)
from branespace.app.services.spatial_semantic_record_neighborhoods.queries_v2 import (
    SpatialSemanticFocusPage,
    SpatialSemanticFocusPageStoreError,
    read_spatial_semantic_focus_page,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.relevance.query_v1 import (
    MAX_RELEVANCE_QUERY_TEXT_CHARACTERS,
    MAX_RELEVANCE_QUERY_TEXT_ITEMS,
    MAX_RELEVANCE_QUERY_TEXT_UTF8_BYTES,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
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

RELEVANCE_COMPLETED_FOCUS_DIGEST_PROTOCOL = "branespace.relevance_query.completed_focus_digest.v1"
RELEVANCE_FOCUS_OPERATION_DIGEST_PROTOCOL = "branespace.relevance_query.focus_operation.v1"

_MAX_FOCUS_OBJECT_BYTES = 1_048_576
_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


class RelevanceCompletedFocusUnavailable(RuntimeError):
    """Raised when exact completed focus material cannot be proven."""


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceCompletedFocus:
    context_focus: Mapping[str, Any] = field(repr=False)
    authority_query: Mapping[str, Any] = field(repr=False)
    focus_digest: str
    focus_session_id: str
    focus_turn_id: str | None

    def __post_init__(self) -> None:
        _digest("focus_digest", self.focus_digest)
        _uuid("focus_session_id", self.focus_session_id)
        if self.focus_turn_id is not None:
            _uuid("focus_turn_id", self.focus_turn_id)
        object.__setattr__(
            self,
            "context_focus",
            _frozen_mapping("context_focus", self.context_focus),
        )
        object.__setattr__(
            self,
            "authority_query",
            _frozen_mapping("authority_query", self.authority_query),
        )


def read_completed_relevance_focus(
    *,
    app_home: Path,
    focus_session_id: str,
    focus_turn_id: str | None,
) -> RelevanceCompletedFocus:
    """Read one bounded page of exact, completed, content-addressed messages."""

    try:
        home = resolve_home(app_home)
        revision = read_agent_session_corpus_revision(app_home=home)
        page = read_spatial_semantic_focus_page(
            app_home=home,
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            corpus_revision=revision,
        )
        if (
            type(page) is not SpatialSemanticFocusPage
            or page.focus_archived
            or not page.records
            or page.focus_session_id != focus_session_id
            or page.focus_turn_id != focus_turn_id
            or page.corpus_revision != revision
        ):
            raise ValueError
        objects = LocalObjectStore(root=home / "objects")
        items: list[dict[str, str]] = []
        version_facts: list[dict[str, object]] = []
        aggregate_bytes = 0
        for record in page.records:
            for message_id, object_id in (
                (record.submitted_message_id, record.submitted_content_object_id),
                (record.output_message_id, record.output_content_object_id),
            ):
                raw = objects.get_bounded(
                    ObjectId(object_id),
                    max_bytes=_MAX_FOCUS_OBJECT_BYTES,
                )
                if raw is None:
                    raise ValueError
                content = message_content_payload_from_bytes(raw)
                text = "\n\n".join(block["text"] for block in content["blocks"])
                encoded = text.encode("utf-8", errors="strict")
                aggregate_bytes += len(encoded)
                if (
                    not text
                    or len(text) > MAX_RELEVANCE_QUERY_TEXT_CHARACTERS
                    or aggregate_bytes > MAX_RELEVANCE_QUERY_TEXT_UTF8_BYTES
                    or len(items) >= MAX_RELEVANCE_QUERY_TEXT_ITEMS
                ):
                    raise ValueError
                items.append(
                    {
                        "content_brane_id": message_id,
                        "content_version_brane_id": f"object:{object_id}",
                        "text": text,
                    }
                )
                version_facts.append(
                    {
                        "message_id": message_id,
                        "content_object_id": object_id,
                        "completed_event_sequence": record.completed_event_sequence,
                    }
                )
        content_digest = _canonical_digest(
            {
                "protocol": RELEVANCE_COMPLETED_FOCUS_DIGEST_PROTOCOL,
                "focus_session_id": focus_session_id,
                "focus_turn_id": focus_turn_id,
                "versions": version_facts,
            }
        )
        focus_value = {
            "authority_id": "ai.branespace.core.conversations/local",
            "conversation_brane_id": focus_session_id,
            "conversation_version_brane_id": (
                f"{focus_session_id}@completed:{content_digest.removeprefix('sha256:')}"
            ),
            "completed_content_revision": max(
                record.completed_event_sequence for record in page.records
            ),
            "completed_content_digest": content_digest,
        }
        return RelevanceCompletedFocus(
            context_focus=focus_value,
            authority_query={
                "mode": "authority_query",
                "modality": "text",
                "material_class": "conversation.completed_content",
                "items": items,
            },
            focus_digest=_canonical_digest(
                {
                    "protocol": RELEVANCE_FOCUS_OPERATION_DIGEST_PROTOCOL,
                    "focus": focus_value,
                    "query_versions": version_facts,
                }
            ),
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
        )
    except (
        AgentSessionUnavailable,
        MessageContentValidationError,
        ObjectIdValidationError,
        ObjectNotFoundError,
        ObjectStoreIntegrityError,
        OSError,
        SpatialSemanticFocusPageStoreError,
        TypeError,
        UnicodeError,
        ValueError,
    ) as exc:
        raise RelevanceCompletedFocusUnavailable(
            "completed conversation focus is unavailable"
        ) from exc


def _canonical_digest(payload: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def _frozen_mapping(field_name: str, value: object) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{field_name} is invalid")
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise ValueError(f"{field_name} is invalid") from exc
    if type(compatible) is not dict:
        raise ValueError(f"{field_name} is invalid")
    return freeze_json_like(compatible)


def _digest(field_name: str, value: object) -> str:
    if type(value) is not str or _DIGEST_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} is invalid")
    return value


def _uuid(field_name: str, value: object) -> str:
    try:
        parsed = uuid.UUID(value) if type(value) is str else None
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} is invalid") from exc
    if parsed is None or parsed.version != 4 or str(parsed) != value:
        raise ValueError(f"{field_name} is invalid")
    return value


__all__ = (
    "RELEVANCE_COMPLETED_FOCUS_DIGEST_PROTOCOL",
    "RELEVANCE_FOCUS_OPERATION_DIGEST_PROTOCOL",
    "RelevanceCompletedFocus",
    "RelevanceCompletedFocusUnavailable",
    "read_completed_relevance_focus",
)
