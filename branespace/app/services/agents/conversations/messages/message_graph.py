from __future__ import annotations

from collections.abc import Iterable, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import (
    SQLiteUnitOfWork,
    TransactionError,
)
from branespace.kernel.domain.substrate.branes import (
    BraneValidationError,
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.domain.substrate.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    MessageContentValidationError,
    message_content_bytes_from_text_blocks,
)
from branespace.kernel.domain.substrate.objects import (
    ObjectStoreIntegrityError,
    StoredObject,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.branes.service import BraneRegistryService

from ..contracts.identities import (
    CORE_CONVERSATION_BRANE_TYPE,
    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
    CORE_MESSAGE_BRANE_TYPE,
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
)

MESSAGE_GRAPH_OPERATION_ERRORS = (
    BraneValidationError,
    EventValidationError,
    TransactionError,
    *DATABASE_OPERATION_ERRORS,
)


class MessageGraphWriteError(RuntimeError):
    """Raised when trusted local message graph facts cannot be recorded."""


@dataclass(frozen=True)
class MessageGraphRecord:
    message_id: str
    content_object_id: str
    content_size_bytes: int
    conversation_message_relation_id: str
    message_content_relation_id: str
    content_schema_id: str = MESSAGE_CONTENT_SCHEMA_ID


def record_text_blocks_message_for_conversation(
    *,
    app_home: Path,
    conversation_id: str,
    text_blocks: Sequence[str],
    actor_id: str | None,
) -> MessageGraphRecord:
    try:
        with closing(connect_database(database_path(app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            registry = _brane_registry(connection, transactions=transactions)
            with transactions.transaction() as scope:
                stored_object = store_text_blocks_content(app_home, text_blocks)
                record = _record_message_graph_in_current_transaction(
                    registry=registry,
                    scope=scope,
                    conversation_id=conversation_id,
                    content_object_id=stored_object.object_id.value,
                    content_size_bytes=stored_object.size_bytes,
                    actor_id=actor_id,
                )
    except MESSAGE_GRAPH_OPERATION_ERRORS:
        raise MessageGraphWriteError("conversation graph could not be recorded.") from None

    return record


def record_text_blocks_message_with_model_invocation_relation_for_conversation(
    *,
    app_home: Path,
    conversation_id: str,
    text_blocks: Sequence[str],
    terminal_event_id: str,
    relation_type: str,
    actor_id: str | None,
) -> tuple[MessageGraphRecord, str]:
    try:
        with closing(connect_database(database_path(app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            registry = _brane_registry(connection, transactions=transactions)
            with transactions.transaction() as scope:
                stored_object = store_text_blocks_content(app_home, text_blocks)
                record = _record_message_graph_in_current_transaction(
                    registry=registry,
                    scope=scope,
                    conversation_id=conversation_id,
                    content_object_id=stored_object.object_id.value,
                    content_size_bytes=stored_object.size_bytes,
                    actor_id=actor_id,
                )
                try:
                    provenance_relation = (
                        _record_message_model_invocation_relation_in_current_transaction(
                            registry=registry,
                            scope=scope,
                            message_id=record.message_id,
                            terminal_event_id=terminal_event_id,
                            relation_type=relation_type,
                            actor_id=actor_id,
                        )
                    )
                except MESSAGE_GRAPH_OPERATION_ERRORS:
                    raise MessageGraphWriteError(
                        "message provenance relation could not be recorded.",
                    ) from None
    except MessageGraphWriteError:
        raise
    except MESSAGE_GRAPH_OPERATION_ERRORS:
        raise MessageGraphWriteError("conversation graph could not be recorded.") from None

    return record, provenance_relation.id


def record_text_blocks_message_with_capability_invocation_relation_for_conversation(
    *,
    app_home: Path,
    conversation_id: str,
    text_blocks: Sequence[str],
    trace_event_id: str,
    relation_type: str,
    actor_id: str | None,
) -> tuple[MessageGraphRecord, str]:
    try:
        with closing(connect_database(database_path(app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            registry = _brane_registry(connection, transactions=transactions)
            with transactions.transaction() as scope:
                stored_object = store_text_blocks_content(app_home, text_blocks)
                record = _record_message_graph_in_current_transaction(
                    registry=registry,
                    scope=scope,
                    conversation_id=conversation_id,
                    content_object_id=stored_object.object_id.value,
                    content_size_bytes=stored_object.size_bytes,
                    actor_id=actor_id,
                )
                try:
                    provenance_relation = _record_message_event_relation_in_current_transaction(
                        registry=registry,
                        scope=scope,
                        message_id=record.message_id,
                        event_id=trace_event_id,
                        event_role="capability_invocation_event",
                        relation_type=relation_type,
                        actor_id=actor_id,
                    )
                except MESSAGE_GRAPH_OPERATION_ERRORS:
                    raise MessageGraphWriteError(
                        "message provenance relation could not be recorded.",
                    ) from None
    except MessageGraphWriteError:
        raise
    except MESSAGE_GRAPH_OPERATION_ERRORS:
        raise MessageGraphWriteError("conversation graph could not be recorded.") from None

    return record, provenance_relation.id


def store_text_blocks_content(app_home: Path, text_blocks: Sequence[str]) -> StoredObject:
    """Publish content under the caller's graph write transaction to fence deletion."""

    try:
        content_bytes = message_content_bytes_from_text_blocks(tuple(text_blocks))
    except MessageContentValidationError:
        raise MessageGraphWriteError("message content is invalid.") from None

    object_store = LocalObjectStore(root=app_home / "objects")
    try:
        stored_object = object_store.put(content_bytes)
    except (
        OSError,
        ObjectStoreIntegrityError,
    ):
        raise MessageGraphWriteError("message content object could not be stored.") from None

    return stored_object


def record_message_graph_in_current_transaction(
    *,
    registry: BraneRegistryService,
    scope: TransactionScope,
    conversation_id: str,
    content_object_id: str,
    content_size_bytes: int,
    actor_id: str | None,
) -> MessageGraphRecord:
    """Record one object-backed message inside the caller's exact transaction."""

    return _record_message_graph_in_current_transaction(
        registry=registry,
        scope=scope,
        conversation_id=conversation_id,
        content_object_id=content_object_id,
        content_size_bytes=content_size_bytes,
        actor_id=actor_id,
    )


def _brane_registry(
    connection,
    *,
    transactions: SQLiteUnitOfWork,
) -> BraneRegistryService:
    return BraneRegistryService(
        branes=SQLiteBraneStore(connection),
        relations=SQLiteRelationStore(connection),
        events=SQLiteEventStore(connection),
        transactions=transactions,
    )


def _record_message_graph_in_current_transaction(
    *,
    registry: BraneRegistryService,
    scope: TransactionScope,
    conversation_id: str,
    content_object_id: str,
    content_size_bytes: int,
    actor_id: str | None,
) -> MessageGraphRecord:
    conversation = registry.get_brane(conversation_id)
    if conversation is None:
        raise BraneValidationError("conversation was not found.")
    if conversation.brane_type != CORE_CONVERSATION_BRANE_TYPE:
        raise BraneValidationError("expected core.conversation.")

    message = registry.create_brane_in_current_transaction(
        scope=scope,
        brane_type=CORE_MESSAGE_BRANE_TYPE,
        actor_id=actor_id,
    )
    conversation_message_relation = registry.create_relation_in_current_transaction(
        scope=scope,
        relation_type=CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
        participants=(
            RelationParticipant(
                role="conversation",
                target_type=RelationTargetType.BRANE,
                target_id=conversation.id,
                position=1,
            ),
            RelationParticipant(
                role="message",
                target_type=RelationTargetType.BRANE,
                target_id=message.id,
                position=2,
            ),
        ),
        actor_id=actor_id,
    )
    message_content_relation = registry.create_relation_in_current_transaction(
        scope=scope,
        relation_type=CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
        participants=(
            RelationParticipant(
                role="message",
                target_type=RelationTargetType.BRANE,
                target_id=message.id,
                position=1,
            ),
            RelationParticipant(
                role="content",
                target_type=RelationTargetType.OBJECT,
                target_id=content_object_id,
                position=2,
            ),
        ),
        actor_id=actor_id,
    )
    return MessageGraphRecord(
        message_id=message.id,
        content_object_id=content_object_id,
        content_size_bytes=content_size_bytes,
        conversation_message_relation_id=conversation_message_relation.id,
        message_content_relation_id=message_content_relation.id,
    )


def record_message_model_invocation_relation(
    *,
    app_home: Path,
    message_id: str,
    terminal_event_id: str,
    relation_type: str,
    actor_id: str | None,
) -> str:
    try:
        with closing(connect_database(database_path(app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            registry = _brane_registry(connection, transactions=transactions)
            with transactions.transaction() as scope:
                relation = _record_message_model_invocation_relation_in_current_transaction(
                    registry=registry,
                    scope=scope,
                    message_id=message_id,
                    terminal_event_id=terminal_event_id,
                    relation_type=relation_type,
                    actor_id=actor_id,
                )
    except MESSAGE_GRAPH_OPERATION_ERRORS:
        raise MessageGraphWriteError("message provenance relation could not be recorded.") from None

    return relation.id


def record_message_model_invocation_relations(
    *,
    app_home: Path,
    message_ids: Iterable[str],
    terminal_event_id: str,
    relation_type: str,
    actor_id: str | None,
) -> tuple[str, ...]:
    try:
        with closing(connect_database(database_path(app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            registry = _brane_registry(connection, transactions=transactions)
            with transactions.transaction() as scope:
                relation_ids: list[str] = []
                for message_id in message_ids:
                    relation = _record_message_model_invocation_relation_in_current_transaction(
                        registry=registry,
                        scope=scope,
                        message_id=message_id,
                        terminal_event_id=terminal_event_id,
                        relation_type=relation_type,
                        actor_id=actor_id,
                    )
                    relation_ids.append(relation.id)
    except MESSAGE_GRAPH_OPERATION_ERRORS:
        raise MessageGraphWriteError("message provenance relation could not be recorded.") from None

    return tuple(relation_ids)


def record_message_model_invocation_relations_in_current_transaction(
    *,
    registry: BraneRegistryService,
    scope: TransactionScope,
    message_ids: Iterable[str],
    terminal_event_id: str,
    relation_type: str,
    actor_id: str | None,
) -> tuple[str, ...]:
    """Record an ordered input-message provenance batch in the caller's transaction."""

    relation_ids: list[str] = []
    for message_id in message_ids:
        relation = _record_message_model_invocation_relation_in_current_transaction(
            registry=registry,
            scope=scope,
            message_id=message_id,
            terminal_event_id=terminal_event_id,
            relation_type=relation_type,
            actor_id=actor_id,
        )
        relation_ids.append(relation.id)
    return tuple(relation_ids)


def _record_message_model_invocation_relation_in_current_transaction(
    *,
    registry: BraneRegistryService,
    scope: TransactionScope,
    message_id: str,
    terminal_event_id: str,
    relation_type: str,
    actor_id: str | None,
) -> Relation:
    return _record_message_event_relation_in_current_transaction(
        registry=registry,
        scope=scope,
        message_id=message_id,
        event_id=terminal_event_id,
        event_role="model_invocation_event",
        relation_type=relation_type,
        actor_id=actor_id,
    )


def _record_message_event_relation_in_current_transaction(
    *,
    registry: BraneRegistryService,
    scope: TransactionScope,
    message_id: str,
    event_id: str,
    event_role: str,
    relation_type: str,
    actor_id: str | None,
) -> Relation:
    message = registry.get_brane(message_id)
    if message is None or message.brane_type != CORE_MESSAGE_BRANE_TYPE:
        raise BraneValidationError("expected core.message.")

    return registry.create_relation_in_current_transaction(
        scope=scope,
        relation_type=relation_type,
        participants=(
            RelationParticipant(
                role="message",
                target_type=RelationTargetType.BRANE,
                target_id=message_id,
                position=1,
            ),
            RelationParticipant(
                role=event_role,
                target_type=RelationTargetType.EVENT,
                target_id=event_id,
                position=2,
            ),
        ),
        actor_id=actor_id,
    )
