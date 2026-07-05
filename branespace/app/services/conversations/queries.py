from __future__ import annotations

from pathlib import Path
from typing import Any

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.branes.store import (
    BraneReadError,
    read_brane,
    read_branes_by_type,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.relations.store import (
    RelationReadError,
    read_relations_for_target,
)
from branespace.kernel.domain.branes import (
    Brane,
    Relation,
    RelationParticipant,
    RelationTargetType,
    require_non_empty,
)
from branespace.kernel.domain.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    MessageContentValidationError,
    message_content_payload_from_bytes,
)
from branespace.kernel.domain.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
    ObjectValidationError,
)

from .contracts import (
    CORE_CONVERSATION_BRANE_TYPE,
    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
    CORE_MESSAGE_BRANE_TYPE,
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
)
from .dtos import (
    ConversationInspectResult,
    ConversationListEntryResult,
    ConversationListResult,
    ConversationMessageLinkResult,
    MessageContentObjectResult,
    MessageInspectResult,
)

DEFAULT_CONVERSATION_LIMIT = 50
MAX_CONVERSATION_LIMIT = 100


def list_conversations(
    *,
    home: Path | None,
    limit: int = DEFAULT_CONVERSATION_LIMIT,
) -> ConversationListResult:
    app_home = resolve_home(home)
    normalized_limit = validate_limit(limit)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return ConversationListResult(
            app_home=app_home,
            database_error="database missing",
            limit=normalized_limit,
            returned_count=0,
            conversations=(),
        )

    try:
        branes = read_branes_by_type(
            db_path,
            brane_type=CORE_CONVERSATION_BRANE_TYPE,
            limit=normalized_limit,
        )
    except BraneReadError as exc:
        return ConversationListResult(
            app_home=app_home,
            database_error=str(exc),
            limit=normalized_limit,
            returned_count=0,
            conversations=(),
        )

    entries = tuple(conversation_list_entry(brane) for brane in branes)
    return ConversationListResult(
        app_home=app_home,
        database_error=None,
        limit=normalized_limit,
        returned_count=len(entries),
        conversations=entries,
    )


def inspect_conversation(
    *,
    home: Path | None,
    conversation_id: str,
) -> ConversationInspectResult:
    app_home = resolve_home(home)
    normalized_conversation_id = require_non_empty("conversation_id", conversation_id)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return empty_conversation_inspect(
            app_home=app_home,
            conversation_id=normalized_conversation_id,
            database_error="database missing",
        )

    try:
        brane = read_brane(db_path, normalized_conversation_id)
    except BraneReadError as exc:
        return empty_conversation_inspect(
            app_home=app_home,
            conversation_id=normalized_conversation_id,
            database_error=str(exc),
        )
    if brane is None:
        return empty_conversation_inspect(
            app_home=app_home,
            conversation_id=normalized_conversation_id,
            database_error=None,
        )
    if brane.brane_type != CORE_CONVERSATION_BRANE_TYPE:
        return conversation_type_mismatch(app_home, brane, CORE_CONVERSATION_BRANE_TYPE)

    try:
        relations = read_relations_for_target(
            db_path,
            target_type=RelationTargetType.BRANE.value,
            target_id=normalized_conversation_id,
            limit=MAX_CONVERSATION_LIMIT,
        )
    except RelationReadError as exc:
        return ConversationInspectResult(
            app_home=app_home,
            database_error=str(exc),
            conversation_id=normalized_conversation_id,
            found=True,
            brane_type=brane.brane_type,
            source_event_id=brane.source_event_id,
            created_at=brane.created_at,
            type_error=None,
            message_count=0,
            messages=(),
        )

    messages = tuple(
        conversation_message_link(relation, conversation_id=normalized_conversation_id)
        for relation in relations
        if relation.relation_type == CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE
    )
    return ConversationInspectResult(
        app_home=app_home,
        database_error=None,
        conversation_id=normalized_conversation_id,
        found=True,
        brane_type=brane.brane_type,
        source_event_id=brane.source_event_id,
        created_at=brane.created_at,
        type_error=None,
        message_count=len(messages),
        messages=messages,
    )


def inspect_message(
    *,
    home: Path | None,
    message_id: str,
    include_content: bool = False,
) -> MessageInspectResult:
    app_home = resolve_home(home)
    normalized_message_id = require_non_empty("message_id", message_id)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return empty_message_inspect(
            app_home=app_home,
            message_id=normalized_message_id,
            include_content=include_content,
            database_error="database missing",
        )

    try:
        brane = read_brane(db_path, normalized_message_id)
    except BraneReadError as exc:
        return empty_message_inspect(
            app_home=app_home,
            message_id=normalized_message_id,
            include_content=include_content,
            database_error=str(exc),
        )
    if brane is None:
        return empty_message_inspect(
            app_home=app_home,
            message_id=normalized_message_id,
            include_content=include_content,
            database_error=None,
        )
    if brane.brane_type != CORE_MESSAGE_BRANE_TYPE:
        return message_type_mismatch(app_home, brane, include_content, CORE_MESSAGE_BRANE_TYPE)

    try:
        relations = read_relations_for_target(
            db_path,
            target_type=RelationTargetType.BRANE.value,
            target_id=normalized_message_id,
            limit=MAX_CONVERSATION_LIMIT,
        )
    except RelationReadError as exc:
        return MessageInspectResult(
            app_home=app_home,
            database_error=str(exc),
            message_id=normalized_message_id,
            include_content=include_content,
            found=True,
            brane_type=brane.brane_type,
            source_event_id=brane.source_event_id,
            created_at=brane.created_at,
            type_error=None,
            content_object_count=0,
            content_objects=(),
        )

    object_store = LocalObjectStore(root=app_home / "objects")
    content_objects = tuple(
        message_content_object(
            relation,
            object_store,
            message_id=normalized_message_id,
            include_content=include_content,
        )
        for relation in relations
        if relation.relation_type == CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE
    )
    return MessageInspectResult(
        app_home=app_home,
        database_error=None,
        message_id=normalized_message_id,
        include_content=include_content,
        found=True,
        brane_type=brane.brane_type,
        source_event_id=brane.source_event_id,
        created_at=brane.created_at,
        type_error=None,
        content_object_count=len(content_objects),
        content_objects=content_objects,
    )


def validate_limit(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("limit must be an integer.")
    if value < 1:
        raise ValueError("limit must be positive.")
    if value > MAX_CONVERSATION_LIMIT:
        raise ValueError(f"limit must not exceed {MAX_CONVERSATION_LIMIT}.")
    return value


def conversation_list_entry(brane: Brane) -> ConversationListEntryResult:
    return ConversationListEntryResult(
        conversation_id=brane.id,
        brane_type=brane.brane_type,
        source_event_id=brane.source_event_id,
        created_at=brane.created_at,
    )


def conversation_message_link(
    relation: Relation,
    *,
    conversation_id: str,
) -> ConversationMessageLinkResult:
    anchor = participant_for(
        relation,
        role="conversation",
        target_type=RelationTargetType.BRANE.value,
        target_id=conversation_id,
    )
    if anchor is None:
        return ConversationMessageLinkResult(
            relation_id=relation.id,
            relation_type=relation.relation_type,
            source_event_id=relation.source_event_id,
            created_at=relation.created_at,
            message_id=None,
            relation_error="conversation participant missing",
        )

    participant = participant_for(
        relation,
        role="message",
        target_type=RelationTargetType.BRANE.value,
    )
    return ConversationMessageLinkResult(
        relation_id=relation.id,
        relation_type=relation.relation_type,
        source_event_id=relation.source_event_id,
        created_at=relation.created_at,
        message_id=None if participant is None else participant.target_id,
        relation_error=None if participant is not None else "message participant missing",
    )


def message_content_object(
    relation: Relation,
    object_store: LocalObjectStore,
    *,
    message_id: str,
    include_content: bool,
) -> MessageContentObjectResult:
    anchor = participant_for(
        relation,
        role="message",
        target_type=RelationTargetType.BRANE.value,
        target_id=message_id,
    )
    if anchor is None:
        return content_result(
            relation,
            object_id=None,
            content_state="relation_invalid",
            size_bytes=None,
            content_error="message participant missing",
        )

    participant = participant_for(
        relation,
        role="content",
        target_type=RelationTargetType.OBJECT.value,
    )
    if participant is None:
        return content_result(
            relation,
            object_id=None,
            content_state="relation_invalid",
            size_bytes=None,
            content_error="content participant missing",
        )

    try:
        object_id = ObjectId(participant.target_id)
    except ObjectValidationError:
        return content_result(
            relation,
            object_id=participant.target_id,
            content_state="invalid_object_id",
            size_bytes=None,
            content_error="content object id is invalid",
        )

    try:
        stored_object = object_store.inspect(object_id)
    except ObjectNotFoundError:
        return content_result(
            relation,
            object_id=object_id.value,
            content_state="unavailable",
            size_bytes=None,
            content_error="content object is unavailable",
        )
    except (OSError, ObjectStoreIntegrityError):
        return content_result(
            relation,
            object_id=object_id.value,
            content_state="integrity_error",
            size_bytes=None,
            content_error="content object integrity check failed",
        )

    if not include_content:
        return content_result(
            relation,
            object_id=stored_object.object_id.value,
            content_state="available",
            size_bytes=stored_object.size_bytes,
            content_error=None,
        )

    try:
        payload = message_content_payload_from_bytes(object_store.get(object_id))
    except ObjectNotFoundError:
        return content_result(
            relation,
            object_id=object_id.value,
            content_state="unavailable",
            size_bytes=None,
            content_error="content object is unavailable",
        )
    except MessageContentValidationError:
        return content_result(
            relation,
            object_id=stored_object.object_id.value,
            content_state="invalid",
            size_bytes=stored_object.size_bytes,
            content_error="message content envelope is invalid",
        )
    except (OSError, ObjectStoreIntegrityError):
        return content_result(
            relation,
            object_id=stored_object.object_id.value,
            content_state="integrity_error",
            size_bytes=stored_object.size_bytes,
            content_error="content object integrity check failed",
        )

    return content_result(
        relation,
        object_id=stored_object.object_id.value,
        content_state="valid",
        size_bytes=stored_object.size_bytes,
        content_error=None,
        content_schema_id=MESSAGE_CONTENT_SCHEMA_ID,
        text_blocks=text_blocks(payload),
    )


def content_result(
    relation: Relation,
    *,
    object_id: str | None,
    content_state: str,
    size_bytes: int | None,
    content_error: str | None,
    content_schema_id: str | None = None,
    text_blocks: tuple[str, ...] = (),
) -> MessageContentObjectResult:
    return MessageContentObjectResult(
        relation_id=relation.id,
        relation_type=relation.relation_type,
        source_event_id=relation.source_event_id,
        created_at=relation.created_at,
        object_id=object_id,
        content_state=content_state,
        size_bytes=size_bytes,
        content_error=content_error,
        content_schema_id=content_schema_id,
        text_blocks=text_blocks,
    )


def participant_for(
    relation: Relation,
    *,
    role: str,
    target_type: str,
    target_id: str | None = None,
) -> RelationParticipant | None:
    for participant in relation.participants:
        if (
            participant.role == role
            and participant.target_type.value == target_type
            and (target_id is None or participant.target_id == target_id)
        ):
            return participant
    return None


def text_blocks(payload: Any) -> tuple[str, ...]:
    return tuple(block["text"] for block in payload["blocks"])


def empty_conversation_inspect(
    *,
    app_home: Path,
    conversation_id: str,
    database_error: str | None,
) -> ConversationInspectResult:
    return ConversationInspectResult(
        app_home=app_home,
        database_error=database_error,
        conversation_id=conversation_id,
        found=False,
        brane_type=None,
        source_event_id=None,
        created_at=None,
        type_error=None,
        message_count=0,
        messages=(),
    )


def conversation_type_mismatch(
    app_home: Path,
    brane: Brane,
    expected_type: str,
) -> ConversationInspectResult:
    return ConversationInspectResult(
        app_home=app_home,
        database_error=None,
        conversation_id=brane.id,
        found=True,
        brane_type=brane.brane_type,
        source_event_id=brane.source_event_id,
        created_at=brane.created_at,
        type_error=f"expected {expected_type}",
        message_count=0,
        messages=(),
    )


def empty_message_inspect(
    *,
    app_home: Path,
    message_id: str,
    include_content: bool,
    database_error: str | None,
) -> MessageInspectResult:
    return MessageInspectResult(
        app_home=app_home,
        database_error=database_error,
        message_id=message_id,
        include_content=include_content,
        found=False,
        brane_type=None,
        source_event_id=None,
        created_at=None,
        type_error=None,
        content_object_count=0,
        content_objects=(),
    )


def message_type_mismatch(
    app_home: Path,
    brane: Brane,
    include_content: bool,
    expected_type: str,
) -> MessageInspectResult:
    return MessageInspectResult(
        app_home=app_home,
        database_error=None,
        message_id=brane.id,
        include_content=include_content,
        found=True,
        brane_type=brane.brane_type,
        source_event_id=brane.source_event_id,
        created_at=brane.created_at,
        type_error=f"expected {expected_type}",
        content_object_count=0,
        content_objects=(),
    )
