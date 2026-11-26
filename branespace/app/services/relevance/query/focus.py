"""Bounded completed-conversation material for relevance queries."""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from branespace.app.services.relevance.sources.storage import relevance_source_storage
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.relevance.message_source import MESSAGE_SOURCE_AUTHORITY_ID
from branespace.kernel.domain.substrate.feedback import CONTEXT_USEFULNESS
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.relevance.relevance_queries import (
    RelevanceCompletedFocusFacts,
    RelevanceCompletedFocusRequest,
)
from branespace.kernel.ports.substrate.transactions import TransactionError

RELEVANCE_COMPLETED_FOCUS_DIGEST_PROTOCOL = "branespace.relevance_query.completed_focus_digest.v1"
RELEVANCE_FOCUS_OPERATION_DIGEST_PROTOCOL = "branespace.relevance_query.focus_operation.v1"

_MAX_FOCUS_OBJECT_BYTES = 1_048_576
_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


class RelevanceCompletedFocusUnavailable(RuntimeError):
    """Raised when exact completed focus material cannot be proven."""


class RelevanceCompletedFocusEmpty(RelevanceCompletedFocusUnavailable):
    """The selected history confirms that no messages are eligible."""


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
    focus_session_id: str,
    focus_turn_id: str | None,
    storage_provider,
    expected_history=None,
    source_storage=None,
) -> RelevanceCompletedFocus:
    """Seal all retained message membership without loading its text into a request."""

    try:
        if source_storage is not None:
            if source_storage.history != expected_history:
                raise CoreStorageUnavailable("Focus observation belongs to another history.")
            count, revision, feedback_revision = _snapshot_focus_values(
                source_storage, focus_session_id
            )
        else:
            count, revision, feedback_revision = _read_focus_values(
                storage_provider,
                expected_history,
                focus_session_id,
            )
        if count == 0:
            raise RelevanceCompletedFocusEmpty("conversation has no eligible messages")
        content_digest = _canonical_digest(
            {
                "protocol": "branespace.relevance_query.retained_message_focus.v1",
                "conversation_id": focus_session_id,
                "revision": revision,
                "message_count": count,
            }
        )
        focus_value = {
            "authority_id": MESSAGE_SOURCE_AUTHORITY_ID,
            "conversation_brane_id": focus_session_id,
            "conversation_version_brane_id": f"{focus_session_id}@messages:{revision}",
            "completed_content_revision": revision,
            "completed_content_digest": content_digest,
        }
        query = {
            "mode": "authority_query",
            "modality": "text",
            "material_class": "conversation.message_references",
            "snapshot": {"message_count": count, "feedback_revision": feedback_revision},
        }
        return RelevanceCompletedFocus(
            context_focus=focus_value,
            authority_query=query,
            focus_digest=_canonical_digest({"focus": focus_value, "query": query}),
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
        )
    except (
        CoreStorageUnavailable,
        ConversationStorageError,
        TransactionError,
        OSError,
        TypeError,
        ValueError,
    ) as exc:
        raise RelevanceCompletedFocusUnavailable("conversation focus is unavailable") from exc


def _read_focus_values(storage_provider, expected_history, focus_session_id):
    return _closed_focus_values(storage_provider, expected_history, focus_session_id)


def _generic_focus_values(storage_provider, expected_history, focus_session_id):
    with (
        relevance_source_storage(
            provider=storage_provider,
            readonly=True,
            expected_history=expected_history,
        ) as owner,
        owner.snapshot(),
    ):
        values = _snapshot_focus_values(owner, focus_session_id)
    return values


def _snapshot_focus_values(owner, focus_session_id):
    owner.session.require_coherent_read()
    owner.require_owned_conversation(focus_session_id)
    count, revision = owner.messages.focus_revision(focus_session_id)
    feedback_revision = owner.feedback.context_revision(
        actor_id="local.node.operator",
        authority_id=MESSAGE_SOURCE_AUTHORITY_ID,
        brane_id=focus_session_id,
        kind=CONTEXT_USEFULNESS,
    )
    return count, revision, feedback_revision


def _closed_focus_values(storage_provider, expected_history, focus_session_id):
    # Initial/unpinned compatibility callers and restored history retain the
    # original reader. This choice happens before any fixed acquisition.
    if (
        expected_history is None
        or expected_history.history_id != expected_history.identity.history_id
    ):
        return _generic_focus_values(storage_provider, expected_history, focus_session_id)
    request = RelevanceCompletedFocusRequest(expected_history, focus_session_id)
    facts = storage_provider.relevance_completed_focus_facts(request)
    if type(facts) is not RelevanceCompletedFocusFacts or facts.request != request:
        raise CoreStorageUnavailable("Completed focus facts differ from the selected request.")
    facts.__post_init__()
    return facts.message_count, facts.message_revision, facts.feedback_revision


def validate_relevance_focus_inputs(
    *,
    focus_session_id: str,
    focus_turn_id: str | None,
    caller_coordinate: str,
) -> None:
    """Validate host-owned focus identity before query or authorization inspection."""
    _uuid("focus_session_id", focus_session_id)
    if focus_turn_id is not None:
        _uuid("focus_turn_id", focus_turn_id)
    if (
        type(caller_coordinate) is not str
        or not caller_coordinate
        or caller_coordinate != caller_coordinate.strip()
        or len(caller_coordinate) > 512
    ):
        raise ValueError("caller_coordinate is invalid")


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
