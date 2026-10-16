from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from branespace.app.services.agents.conversations.messages.content import MessageContentReader
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.identity import (
    LocalIdentityUnavailable,
    ResourceAuthorityError,
)
from branespace.kernel.domain.substrate.branes import (
    Brane,
    BraneValidationError,
    Relation,
    RelationParticipant,
    RelationTargetType,
    require_non_empty,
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
    ObjectValidationError,
)
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
    ConversationStorageSession,
)
from branespace.kernel.ports.substrate.branes import BraneReadError
from branespace.kernel.ports.substrate.objects import StructuredContentStore
from branespace.kernel.ports.substrate.relations import (
    RelationAdjacencyEntry,
    RelationReadError,
    RelationReadResult,
)
from branespace.kernel.services.branes.identity_facts import require_relation_fact

from ..contracts.dtos import (
    ConversationInspectResult,
    ConversationListEntryResult,
    ConversationListResult,
    ConversationMessageLinkResult,
    ConversationMessageWindowResult,
    ConversationWindowMessageResult,
    MessageContentObjectResult,
    MessageInspectResult,
)
from ..contracts.identities import (
    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
    CORE_MESSAGE_BRANE_TYPE,
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
)
from .storage import owned_conversation, owned_message_parent, personal_scope

DEFAULT_CONVERSATION_LIMIT = 50
MAX_CONVERSATION_LIMIT = 100


QUERY_ERRORS = (
    ConversationStorageError,
    LocalIdentityUnavailable,
    ResourceAuthorityError,
    BraneReadError,
    RelationReadError,
    BraneValidationError,
)


def list_conversations(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    limit: int = DEFAULT_CONVERSATION_LIMIT,
) -> ConversationListResult:
    app_home = resolve_home(home)
    limit = validate_limit(limit)
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            principal = personal_scope(session)
            records = session.conversations.list_private_sessions(
                principal, limit=limit, include_archived=True, order_by="created_asc"
            )
            entries = tuple(
                conversation_list_entry(session.branes.get_brane(record.conversation_id))
                for record in records
            )
        return ConversationListResult(
            app_home=app_home,
            database_error=None,
            limit=limit,
            returned_count=len(entries),
            conversations=entries,
        )
    except QUERY_ERRORS:
        return ConversationListResult(
            app_home=app_home,
            database_error="Conversation storage is unavailable.",
            limit=limit,
            returned_count=0,
            conversations=(),
        )


def inspect_conversation(
    *, home: Path | None, storage_provider: ConversationStorageProvider, conversation_id: str
) -> ConversationInspectResult:
    app_home = resolve_home(home)
    conversation_id = require_non_empty("conversation_id", conversation_id)
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            brane = owned_conversation(session, conversation_id)
            if brane is None:
                return empty_conversation_inspect(
                    app_home=app_home, conversation_id=conversation_id, database_error=None
                )
            results = session.relations.read_results_for_target(
                target_type="brane", target_id=conversation_id, limit=MAX_CONVERSATION_LIMIT
            )
            messages = tuple(
                _owned_message_link(session, result, conversation_id=conversation_id)
                for result in results
                if result.relation_type == CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE
            )
            return ConversationInspectResult(
                app_home=app_home,
                database_error=None,
                conversation_id=conversation_id,
                found=True,
                brane_type=brane.brane_type,
                source_event_id=brane.source_event_id,
                created_at=brane.created_at,
                type_error=None,
                message_count=len(messages),
                messages=messages,
            )
    except QUERY_ERRORS:
        return empty_conversation_inspect(
            app_home=app_home,
            conversation_id=conversation_id,
            database_error="Conversation storage is unavailable.",
        )


def inspect_message(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    message_id: str,
    include_content: bool = False,
) -> MessageInspectResult:
    app_home = resolve_home(home)
    message_id = require_non_empty("message_id", message_id)
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            parent = owned_message_parent(session, message_id)
            brane = session.branes.get_brane(message_id) if parent is not None else None
            if brane is None:
                return empty_message_inspect(
                    app_home=app_home,
                    message_id=message_id,
                    include_content=include_content,
                    database_error=None,
                )
            if brane.brane_type != CORE_MESSAGE_BRANE_TYPE:
                return message_type_mismatch(
                    app_home, brane, include_content, CORE_MESSAGE_BRANE_TYPE
                )
            results = session.relations.read_results_for_target(
                target_type="brane", target_id=message_id, limit=MAX_CONVERSATION_LIMIT
            )
            objects = session.structured_content
            contents = tuple(
                _checked_content_object(
                    result,
                    objects,
                    session=session,
                    message_id=message_id,
                    include_content=include_content,
                )
                for result in results
                if result.relation_type == CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE
            )
            return MessageInspectResult(
                app_home=app_home,
                database_error=None,
                message_id=message_id,
                include_content=include_content,
                found=True,
                brane_type=brane.brane_type,
                source_event_id=brane.source_event_id,
                created_at=brane.created_at,
                type_error=None,
                content_object_count=len(contents),
                content_objects=contents,
            )
    except QUERY_ERRORS:
        return empty_message_inspect(
            app_home=app_home,
            message_id=message_id,
            include_content=include_content,
            database_error="Conversation storage is unavailable.",
        )


def window_conversation_messages(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    conversation_id: str,
    limit: int = DEFAULT_CONVERSATION_LIMIT,
    after_cursor: int | None = None,
    include_content: bool = False,
) -> ConversationMessageWindowResult:
    app_home = resolve_home(home)
    conversation_id = require_non_empty("conversation_id", conversation_id)
    limit = validate_limit(limit)
    cursor = validate_cursor(after_cursor)
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            brane = owned_conversation(session, conversation_id)
            if brane is None:
                return empty_conversation_message_window(
                    app_home=app_home,
                    conversation_id=conversation_id,
                    limit=limit,
                    after_cursor=cursor,
                    include_content=include_content,
                    database_error=None,
                )
            entries = session.relations.read_adjacency_window(
                anchor_target_type="brane",
                anchor_target_id=conversation_id,
                relation_type=CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
                after_sequence=cursor or 0,
                limit=limit + 1,
            )
            visible = entries[:limit]
            objects = session.structured_content
            messages = tuple(
                conversation_window_message(
                    entry,
                    session=session,
                    conversation_id=conversation_id,
                    object_store=objects,
                    include_content=include_content,
                )
                for entry in visible
            )
            return ConversationMessageWindowResult(
                app_home=app_home,
                database_error=None,
                conversation_id=conversation_id,
                found=True,
                brane_type=brane.brane_type,
                source_event_id=brane.source_event_id,
                created_at=brane.created_at,
                type_error=None,
                limit=limit,
                after_cursor=cursor,
                returned_count=len(messages),
                next_cursor=visible[-1].source_event_sequence if visible else cursor,
                has_more=len(entries) > limit,
                include_content=include_content,
                messages=messages,
            )
    except QUERY_ERRORS:
        return empty_conversation_message_window(
            app_home=app_home,
            conversation_id=conversation_id,
            limit=limit,
            after_cursor=cursor,
            include_content=include_content,
            database_error="Conversation storage is unavailable.",
        )


def validate_limit(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("limit must be an integer.")
    if value < 1:
        raise ValueError("limit must be positive.")
    if value > MAX_CONVERSATION_LIMIT:
        raise ValueError(f"limit must not exceed {MAX_CONVERSATION_LIMIT}.")
    return value


def validate_cursor(value: int | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("after_cursor must be an integer.")
    if value < 0:
        raise ValueError("after_cursor must not be negative.")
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


def conversation_message_link_from_read_result(
    result: RelationReadResult,
    *,
    conversation_id: str,
) -> ConversationMessageLinkResult:
    if result.relation is None:
        return ConversationMessageLinkResult(
            relation_id=result.relation_id,
            relation_type=result.relation_type,
            source_event_id=result.source_event_id,
            created_at=result.created_at,
            message_id=None,
            relation_error=result.error or "relation invalid",
        )
    return conversation_message_link(result.relation, conversation_id=conversation_id)


def conversation_window_message(
    entry: RelationAdjacencyEntry,
    *,
    session: ConversationStorageSession,
    conversation_id: str,
    object_store: StructuredContentStore,
    include_content: bool,
) -> ConversationWindowMessageResult:
    if entry.peer_role != "message" or entry.peer_target_type != RelationTargetType.BRANE.value:
        return conversation_window_relation_error(
            entry,
            message_id=None,
            relation_error="message participant missing",
        )

    message_id = entry.peer_target_id
    try:
        membership_relation = session.relations.get_relation(entry.relation_id)
    except RelationReadError:
        return conversation_window_relation_error(
            entry,
            message_id=None,
            relation_error="conversation membership relation unavailable",
        )
    if not valid_conversation_membership_relation(
        membership_relation,
        conversation_id=conversation_id,
        message_id=message_id,
    ):
        return conversation_window_relation_error(
            entry,
            message_id=None,
            relation_error="conversation membership relation mismatch",
        )

    try:
        parent = owned_message_parent(session, message_id)
        if parent is None or parent.id != conversation_id:
            return conversation_window_relation_error(
                entry, message_id=None, relation_error="Private message is unavailable."
            )
        message_brane = session.branes.get_brane(message_id)
    except BraneReadError, BraneValidationError:
        return conversation_window_relation_error(
            entry,
            message_id=None,
            relation_error="message brane unavailable",
        )
    if message_brane is None or message_brane.brane_type != CORE_MESSAGE_BRANE_TYPE:
        return conversation_window_relation_error(
            entry,
            message_id=None,
            relation_error="message brane unavailable",
        )

    try:
        relations = session.relations.list_relations_for_target_by_types(
            relation_types=(CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,),
            target_type=RelationTargetType.BRANE.value,
            target_id=message_id,
            limit=MAX_CONVERSATION_LIMIT,
        )
    except RelationReadError, BraneValidationError:
        return ConversationWindowMessageResult(
            relation_id=entry.relation_id,
            relation_type=entry.relation_type,
            source_event_id=entry.source_event_id,
            source_event_sequence=entry.source_event_sequence,
            message_id=message_id,
            relation_error="message content relations unavailable",
            content_object_count=0,
            content_objects=(),
        )

    content_objects = tuple(
        _checked_content_relation(
            relation,
            object_store,
            session=session,
            message_id=message_id,
            include_content=include_content,
        )
        for relation in relations
        if relation.relation_type == CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE
    )
    return ConversationWindowMessageResult(
        relation_id=entry.relation_id,
        relation_type=entry.relation_type,
        source_event_id=entry.source_event_id,
        source_event_sequence=entry.source_event_sequence,
        message_id=message_id,
        relation_error=None,
        content_object_count=len(content_objects),
        content_objects=content_objects,
    )


def _owned_message_link(session, result, *, conversation_id):
    link = conversation_message_link_from_read_result(result, conversation_id=conversation_id)
    if link.message_id is not None:
        parent = owned_message_parent(session, link.message_id)
        if parent is None or parent.id != conversation_id:
            return replace(link, message_id=None, relation_error="Private message is unavailable.")
    return link


def _checked_content_object(result, object_store, *, session, message_id, include_content):
    if result.relation is not None:
        return _checked_content_relation(
            result.relation,
            object_store,
            session=session,
            message_id=message_id,
            include_content=include_content,
        )
    return message_content_object_from_read_result(
        result, object_store, message_id=message_id, include_content=include_content
    )


def _checked_content_relation(relation, object_store, *, session, message_id, include_content):
    require_relation_fact(
        relation,
        session.events.get_event(relation.source_event_id),
        relation_type=CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
        participants=relation.participants,
    )
    return message_content_object(
        relation, object_store, message_id=message_id, include_content=include_content
    )


def valid_conversation_membership_relation(
    relation: Relation | None,
    *,
    conversation_id: str,
    message_id: str,
) -> bool:
    if relation is None or relation.relation_type != CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE:
        return False
    conversation_participant = participant_for(
        relation,
        role="conversation",
        target_type=RelationTargetType.BRANE.value,
        target_id=conversation_id,
    )
    message_participant = participant_for(
        relation,
        role="message",
        target_type=RelationTargetType.BRANE.value,
        target_id=message_id,
    )
    return conversation_participant is not None and message_participant is not None


def conversation_window_relation_error(
    entry: RelationAdjacencyEntry,
    *,
    message_id: str | None,
    relation_error: str,
) -> ConversationWindowMessageResult:
    return ConversationWindowMessageResult(
        relation_id=entry.relation_id,
        relation_type=entry.relation_type,
        source_event_id=entry.source_event_id,
        source_event_sequence=entry.source_event_sequence,
        message_id=message_id,
        relation_error=relation_error,
        content_object_count=0,
        content_objects=(),
    )


def message_content_object(
    relation: Relation,
    object_store: StructuredContentStore,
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
        reader = MessageContentReader(object_store, message_id)
        stored_object = reader.inspect_metadata(object_id)
    except ObjectNotFoundError:
        return content_result(
            relation,
            object_id=object_id.value,
            content_state="unavailable",
            size_bytes=None,
            content_error="content object is unavailable",
        )
    except OSError, ObjectStoreIntegrityError:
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
        payload = message_content_payload_from_bytes(reader.get(object_id))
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
    except OSError, ObjectStoreIntegrityError:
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


def message_content_object_from_read_result(
    result: RelationReadResult,
    object_store: StructuredContentStore,
    *,
    message_id: str,
    include_content: bool,
) -> MessageContentObjectResult:
    if result.relation is None:
        return MessageContentObjectResult(
            relation_id=result.relation_id,
            relation_type=result.relation_type,
            source_event_id=result.source_event_id,
            created_at=result.created_at,
            object_id=None,
            content_state="relation_invalid",
            size_bytes=None,
            content_error=result.error or "relation invalid",
            content_schema_id=None,
            text_blocks=(),
        )
    return message_content_object(
        result.relation,
        object_store,
        message_id=message_id,
        include_content=include_content,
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


def empty_conversation_message_window(
    *,
    app_home: Path,
    conversation_id: str,
    limit: int,
    after_cursor: int | None,
    include_content: bool,
    database_error: str | None,
) -> ConversationMessageWindowResult:
    return ConversationMessageWindowResult(
        app_home=app_home,
        database_error=database_error,
        conversation_id=conversation_id,
        found=False,
        brane_type=None,
        source_event_id=None,
        created_at=None,
        type_error=None,
        limit=limit,
        after_cursor=after_cursor,
        returned_count=0,
        next_cursor=after_cursor,
        has_more=False,
        include_content=include_content,
        messages=(),
    )


def conversation_message_window_type_mismatch(
    *,
    app_home: Path,
    brane: Brane,
    expected_type: str,
    limit: int,
    after_cursor: int | None,
    include_content: bool,
) -> ConversationMessageWindowResult:
    return ConversationMessageWindowResult(
        app_home=app_home,
        database_error=None,
        conversation_id=brane.id,
        found=True,
        brane_type=brane.brane_type,
        source_event_id=brane.source_event_id,
        created_at=brane.created_at,
        type_error=f"expected {expected_type}",
        limit=limit,
        after_cursor=after_cursor,
        returned_count=0,
        next_cursor=after_cursor,
        has_more=False,
        include_content=include_content,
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
