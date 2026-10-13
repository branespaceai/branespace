from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.branes import (
    Brane,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    MessageContentValidationError,
    message_content_payload_from_bytes,
)
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
    StoredObject,
)
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageProvider,
    ConversationStorageSession,
)
from branespace.kernel.ports.substrate.relations import RelationAdjacencyEntry, RelationReadError

from ..contracts.dtos import (
    ContextPreviewContentResult,
    ContextPreviewMessageResult,
    ContextPreviewResult,
    MessageContentObjectResult,
)
from ..contracts.identities import (
    CORE_CONVERSATION_BRANE_TYPE,
    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
)
from ..messages.commands import (
    CONVERSATION_CONTEXT_PREVIEW_COMMAND,
    require_conversation_command_allowed,
)
from ..messages.queries import (
    QUERY_ERRORS,
    conversation_window_message,
    text_blocks,
    validate_limit,
)
from ..messages.storage import owned_conversation

CONTEXT_PREVIEW_MODE_LATEST = "latest"
DEFAULT_CONTEXT_MESSAGE_LIMIT = 20
MAX_CONTEXT_MESSAGE_LIMIT = 100
DEFAULT_CONTEXT_TEXT_CHARACTER_BUDGET = 12_000
MAX_CONTEXT_TEXT_CHARACTER_BUDGET = 200_000
# Covers a maximally escaped v1 text envelope while keeping candidate decoding fixed.
MAX_CONTEXT_CONTENT_OBJECT_BYTES = 4 * 1024 * 1024
MAX_CONTEXT_CANDIDATE_OBJECT_BYTES = 8 * 1024 * 1024
MAX_CONTEXT_CONTENT_TEXT_CHARACTERS = MAX_CONTEXT_TEXT_CHARACTER_BUDGET

CONTENT_TOO_LARGE_STATE = "too_large"
CONTENT_BYTE_BUDGET_EXCEEDED_STATE = "byte_budget_exceeded"


@dataclass
class _ContextObjectByteBudget:
    remaining_bytes: int
    blocked: bool = False

    def reserve(self, size_bytes: int) -> str | None:
        if size_bytes > MAX_CONTEXT_CONTENT_OBJECT_BYTES:
            return CONTENT_TOO_LARGE_STATE
        if self.blocked or size_bytes > self.remaining_bytes:
            self.blocked = True
            return CONTENT_BYTE_BUDGET_EXCEEDED_STATE
        self.remaining_bytes -= size_bytes
        return None


class _MetadataOnlyContextObjectStore:
    def __init__(self, object_store: LocalObjectStore) -> None:
        self._object_store = object_store

    def inspect(self, object_id: ObjectId) -> StoredObject:
        return self._object_store.inspect_metadata(object_id)


def preview_context_for_conversation(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    conversation_id: str,
    message_limit: int = DEFAULT_CONTEXT_MESSAGE_LIMIT,
    text_character_budget: int = DEFAULT_CONTEXT_TEXT_CHARACTER_BUDGET,
    command_origin: str | None,
    actor_id: str | None = None,
    reveal_selected_text: bool = False,
) -> ContextPreviewResult:
    require_conversation_command_allowed(
        CONVERSATION_CONTEXT_PREVIEW_COMMAND,
        command_origin,
        actor_id,
    )
    normalized_message_limit = validate_context_message_limit(message_limit)
    normalized_text_budget = validate_text_character_budget(text_character_budget)

    app_home = resolve_home(home)
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            try:
                conversation = owned_conversation(session, conversation_id)
            except QUERY_ERRORS:
                return empty_context_preview(
                    app_home=app_home,
                    command_origin=command_origin,
                    database_error="Conversation storage is unavailable.",
                    conversation_id=conversation_id,
                    requested_message_limit=message_limit,
                    effective_message_limit=normalized_message_limit,
                    requested_text_character_budget=text_character_budget,
                    effective_text_character_budget=normalized_text_budget,
                    reveal_selected_text=reveal_selected_text,
                )

            if conversation is None:
                return empty_context_preview(
                    app_home=app_home,
                    command_origin=command_origin,
                    database_error=None,
                    conversation_id=conversation_id,
                    requested_message_limit=message_limit,
                    effective_message_limit=normalized_message_limit,
                    requested_text_character_budget=text_character_budget,
                    effective_text_character_budget=normalized_text_budget,
                    reveal_selected_text=reveal_selected_text,
                )

            if conversation.brane_type != CORE_CONVERSATION_BRANE_TYPE:
                return empty_context_preview(
                    app_home=app_home,
                    command_origin=command_origin,
                    database_error=None,
                    conversation_id=conversation_id,
                    requested_message_limit=message_limit,
                    effective_message_limit=normalized_message_limit,
                    requested_text_character_budget=text_character_budget,
                    effective_text_character_budget=normalized_text_budget,
                    reveal_selected_text=reveal_selected_text,
                    brane=conversation,
                    type_error=f"expected {CORE_CONVERSATION_BRANE_TYPE}",
                )

            try:
                entries = session.relations.read_adjacency_window(
                    anchor_target_type=RelationTargetType.BRANE.value,
                    anchor_target_id=conversation_id,
                    relation_type=CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
                    limit=normalized_message_limit + 1,
                )
            except RelationReadError:
                return empty_context_preview(
                    app_home=app_home,
                    command_origin=command_origin,
                    database_error="Conversation storage is unavailable.",
                    conversation_id=conversation_id,
                    requested_message_limit=message_limit,
                    effective_message_limit=normalized_message_limit,
                    requested_text_character_budget=text_character_budget,
                    effective_text_character_budget=normalized_text_budget,
                    reveal_selected_text=reveal_selected_text,
                    brane=conversation,
                )

            candidate_entries = entries[:normalized_message_limit]
            object_store = LocalObjectStore(root=app_home / "objects")
            metadata_object_store = _MetadataOnlyContextObjectStore(object_store)
            object_byte_budget = _ContextObjectByteBudget(
                remaining_bytes=min(
                    MAX_CONTEXT_CANDIDATE_OBJECT_BYTES,
                    normalized_message_limit * MAX_CONTEXT_CONTENT_OBJECT_BYTES,
                )
            )
            candidates = tuple(
                context_candidate_from_entry(
                    entry,
                    session=session,
                    conversation_id=conversation_id,
                    object_store=object_store,
                    metadata_object_store=metadata_object_store,
                    object_byte_budget=object_byte_budget,
                )
                for entry in candidate_entries
            )
            selected_newest_first = select_candidates_newest_first(
                candidates,
                text_character_budget=normalized_text_budget,
                reveal_selected_text=reveal_selected_text,
            )
            messages = tuple(reversed(selected_newest_first))
            included_cursors = tuple(
                message.source_event_sequence for message in messages if message.included
            )
            return ContextPreviewResult(
                app_home=app_home,
                command_name=CONVERSATION_CONTEXT_PREVIEW_COMMAND,
                command_origin=command_origin or "",
                database_error=None,
                conversation_id=conversation_id,
                found=True,
                brane_type=conversation.brane_type,
                source_event_id=conversation.source_event_id,
                created_at=conversation.created_at,
                type_error=None,
                mode=CONTEXT_PREVIEW_MODE_LATEST,
                requested_message_limit=message_limit,
                effective_message_limit=normalized_message_limit,
                requested_text_character_budget=text_character_budget,
                effective_text_character_budget=normalized_text_budget,
                fetched_count=len(entries),
                candidate_count=len(candidate_entries),
                included_count=sum(1 for message in messages if message.included),
                omitted_count=sum(1 for message in messages if not message.included),
                oldest_cursor=min(included_cursors) if included_cursors else None,
                newest_cursor=max(included_cursors) if included_cursors else None,
                has_older=len(entries) > normalized_message_limit,
                reveal_selected_text=reveal_selected_text,
                messages=messages,
            )

    except QUERY_ERRORS:
        return empty_context_preview(
            app_home=app_home,
            command_origin=command_origin,
            database_error="Conversation storage is unavailable.",
            conversation_id=conversation_id,
            requested_message_limit=message_limit,
            effective_message_limit=normalized_message_limit,
            requested_text_character_budget=text_character_budget,
            effective_text_character_budget=normalized_text_budget,
            reveal_selected_text=reveal_selected_text,
        )


def validate_context_message_limit(value: int) -> int:
    try:
        return validate_limit(value)
    except ValueError as exc:
        raise ValueError(str(exc).replace("limit", "message_limit")) from None


def validate_text_character_budget(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("text_character_budget must be an integer.")
    if value < 1:
        raise ValueError("text_character_budget must be positive.")
    if value > MAX_CONTEXT_TEXT_CHARACTER_BUDGET:
        raise ValueError(
            f"text_character_budget must not exceed {MAX_CONTEXT_TEXT_CHARACTER_BUDGET}."
        )
    return value


def context_candidate_from_entry(
    entry: RelationAdjacencyEntry,
    *,
    session: ConversationStorageSession,
    conversation_id: str,
    object_store: LocalObjectStore,
    metadata_object_store: _MetadataOnlyContextObjectStore,
    object_byte_budget: _ContextObjectByteBudget,
) -> ContextPreviewMessageResult:
    message = conversation_window_message(
        entry,
        session=session,
        conversation_id=conversation_id,
        object_store=metadata_object_store,  # type: ignore[arg-type]
        include_content=False,
    )
    if len(message.content_objects) == 1:
        content_objects = (
            bounded_context_content_result(
                message.content_objects[0],
                object_store=object_store,
                object_byte_budget=object_byte_budget,
            ),
        )
    else:
        content_objects = tuple(
            context_content_result(content, reveal_text=False)
            for content in message.content_objects
        )
    return ContextPreviewMessageResult(
        relation_id=message.relation_id,
        relation_type=message.relation_type,
        source_event_id=message.source_event_id,
        source_event_sequence=message.source_event_sequence,
        message_id=message.message_id,
        relation_error=message.relation_error,
        included=False,
        omission_reason=None,
        text_character_count=sum(content.text_character_count for content in content_objects),
        content_objects=content_objects,
    )


def select_candidates_newest_first(
    candidates: tuple[ContextPreviewMessageResult, ...],
    *,
    text_character_budget: int,
    reveal_selected_text: bool,
) -> tuple[ContextPreviewMessageResult, ...]:
    remaining_budget = validate_text_character_budget(text_character_budget)
    budget_blocked = False
    selected: list[ContextPreviewMessageResult] = []
    for candidate in candidates:
        omission_reason = candidate_omission_reason(candidate)
        included = False
        if omission_reason is None:
            if budget_blocked:
                omission_reason = "text_budget_exceeded"
            elif candidate.text_character_count <= remaining_budget:
                included = True
                remaining_budget -= candidate.text_character_count
            else:
                omission_reason = "text_budget_exceeded"
                budget_blocked = True
        selected.append(
            context_message_result(
                candidate,
                included=included,
                omission_reason=omission_reason,
                reveal_selected_text=reveal_selected_text,
            )
        )
    return tuple(selected)


def candidate_omission_reason(candidate: ContextPreviewMessageResult) -> str | None:
    if candidate.relation_error is not None or candidate.message_id is None:
        return "message_unavailable"
    if not candidate.content_objects:
        return "content_unavailable"
    if len(candidate.content_objects) != 1:
        return "content_ambiguous"
    if any(
        content.content_state == CONTENT_TOO_LARGE_STATE for content in candidate.content_objects
    ):
        return "content_too_large"
    if any(
        content.content_state == CONTENT_BYTE_BUDGET_EXCEEDED_STATE
        for content in candidate.content_objects
    ):
        return "content_byte_budget_exceeded"
    if any(
        content.content_state != "valid" or content.content_schema_id != MESSAGE_CONTENT_SCHEMA_ID
        for content in candidate.content_objects
    ):
        return "content_unavailable"
    return None


def context_message_result(
    candidate: ContextPreviewMessageResult,
    *,
    included: bool,
    omission_reason: str | None,
    reveal_selected_text: bool,
) -> ContextPreviewMessageResult:
    reveal_text = included and reveal_selected_text
    return ContextPreviewMessageResult(
        relation_id=candidate.relation_id,
        relation_type=candidate.relation_type,
        source_event_id=candidate.source_event_id,
        source_event_sequence=candidate.source_event_sequence,
        message_id=candidate.message_id,
        relation_error=candidate.relation_error,
        included=included,
        omission_reason=omission_reason,
        text_character_count=candidate.text_character_count,
        content_objects=tuple(
            ContextPreviewContentResult(
                relation_id=content.relation_id,
                object_id=content.object_id,
                content_state=content.content_state,
                content_schema_id=content.content_schema_id,
                text_block_count=content.text_block_count,
                text_character_count=content.text_character_count,
                content_error=content.content_error,
                text_blocks=content.text_blocks if reveal_text else (),
            )
            for content in candidate.content_objects
        ),
    )


def empty_context_preview(
    *,
    app_home: Path,
    command_origin: str | None,
    database_error: str | None,
    conversation_id: str,
    requested_message_limit: int,
    effective_message_limit: int,
    requested_text_character_budget: int,
    effective_text_character_budget: int,
    reveal_selected_text: bool,
    brane: Brane | None = None,
    type_error: str | None = None,
) -> ContextPreviewResult:
    return ContextPreviewResult(
        app_home=app_home,
        command_name=CONVERSATION_CONTEXT_PREVIEW_COMMAND,
        command_origin=command_origin or "",
        database_error=database_error,
        conversation_id=conversation_id,
        found=brane is not None,
        brane_type=None if brane is None else brane.brane_type,
        source_event_id=None if brane is None else brane.source_event_id,
        created_at=None if brane is None else brane.created_at,
        type_error=type_error,
        mode=CONTEXT_PREVIEW_MODE_LATEST,
        requested_message_limit=requested_message_limit,
        effective_message_limit=effective_message_limit,
        requested_text_character_budget=requested_text_character_budget,
        effective_text_character_budget=effective_text_character_budget,
        fetched_count=0,
        candidate_count=0,
        included_count=0,
        omitted_count=0,
        oldest_cursor=None,
        newest_cursor=None,
        has_older=False,
        reveal_selected_text=reveal_selected_text,
        messages=(),
    )


def context_content_result(
    content: MessageContentObjectResult,
    *,
    reveal_text: bool,
) -> ContextPreviewContentResult:
    return ContextPreviewContentResult(
        relation_id=content.relation_id,
        object_id=content.object_id,
        content_state=content.content_state,
        content_schema_id=content.content_schema_id,
        text_block_count=len(content.text_blocks),
        text_character_count=sum(len(block) for block in content.text_blocks),
        content_error=content.content_error,
        text_blocks=content.text_blocks if reveal_text else (),
    )


def bounded_context_content_result(
    content: MessageContentObjectResult,
    *,
    object_store: LocalObjectStore,
    object_byte_budget: _ContextObjectByteBudget,
) -> ContextPreviewContentResult:
    if (
        content.content_state != "available"
        or content.object_id is None
        or content.size_bytes is None
    ):
        return context_content_result(content, reveal_text=False)

    admission_state = object_byte_budget.reserve(content.size_bytes)
    if admission_state == CONTENT_TOO_LARGE_STATE:
        return unavailable_context_content_result(
            content,
            content_state=CONTENT_TOO_LARGE_STATE,
            content_error="content object exceeds context decode limits",
        )
    if admission_state == CONTENT_BYTE_BUDGET_EXCEEDED_STATE:
        return unavailable_context_content_result(
            content,
            content_state=CONTENT_BYTE_BUDGET_EXCEEDED_STATE,
            content_error="context candidate object-byte budget exceeded",
        )

    object_id = ObjectId(content.object_id)
    try:
        content_bytes = object_store.get_bounded(
            object_id,
            max_bytes=content.size_bytes,
        )
    except ObjectNotFoundError:
        return unavailable_context_content_result(
            content,
            content_state="unavailable",
            content_error="content object is unavailable",
        )
    except OSError, ObjectStoreIntegrityError:
        return unavailable_context_content_result(
            content,
            content_state="integrity_error",
            content_error="content object integrity check failed",
        )
    if content_bytes is None:
        return unavailable_context_content_result(
            content,
            content_state=CONTENT_TOO_LARGE_STATE,
            content_error="content object exceeds context decode limits",
        )

    try:
        payload = message_content_payload_from_bytes(content_bytes)
    except MessageContentValidationError:
        return unavailable_context_content_result(
            content,
            content_state="invalid",
            content_error="message content envelope is invalid",
        )
    decoded_text_blocks = text_blocks(payload)
    text_character_count = bounded_text_character_count(decoded_text_blocks)
    if text_character_count is None:
        return unavailable_context_content_result(
            content,
            content_state=CONTENT_TOO_LARGE_STATE,
            content_error="decoded message text exceeds context decode limits",
            content_schema_id=MESSAGE_CONTENT_SCHEMA_ID,
        )
    return ContextPreviewContentResult(
        relation_id=content.relation_id,
        object_id=content.object_id,
        content_state="valid",
        content_schema_id=MESSAGE_CONTENT_SCHEMA_ID,
        text_block_count=len(decoded_text_blocks),
        text_character_count=text_character_count,
        content_error=None,
        text_blocks=decoded_text_blocks,
    )


def bounded_text_character_count(text_values: tuple[str, ...]) -> int | None:
    total = 0
    for text_value in text_values:
        total += len(text_value)
        if total > MAX_CONTEXT_CONTENT_TEXT_CHARACTERS:
            return None
    return total


def unavailable_context_content_result(
    content: MessageContentObjectResult,
    *,
    content_state: str,
    content_error: str,
    content_schema_id: str | None = None,
) -> ContextPreviewContentResult:
    return ContextPreviewContentResult(
        relation_id=content.relation_id,
        object_id=content.object_id,
        content_state=content_state,
        content_schema_id=content_schema_id,
        text_block_count=0,
        text_character_count=0,
        content_error=content_error,
        text_blocks=(),
    )
