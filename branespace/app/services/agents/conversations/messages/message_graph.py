from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import batched
from pathlib import Path

from branespace.kernel.domain.governance.identity import (
    LocalIdentityUnavailable,
    ResourceAuthorityError,
)
from branespace.kernel.domain.substrate.branes import (
    BraneValidationError,
    Relation,
    RelationDraft,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.events import Event, EventValidationError
from branespace.kernel.domain.substrate.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    MessageContentValidationError,
    message_content_bytes_from_text_blocks,
)
from branespace.kernel.domain.substrate.objects import (
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
)
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
)
from branespace.kernel.ports.substrate.branes import BraneCommands, BraneReadError
from branespace.kernel.ports.substrate.events import EventReadError
from branespace.kernel.ports.substrate.objects import StructuredContentStore
from branespace.kernel.ports.substrate.relations import RelationReadError
from branespace.kernel.ports.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionError,
    TransactionOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScope,
)
from branespace.kernel.services.branes.identity_facts import require_relation_fact

from ..contracts.identities import (
    CORE_CONVERSATION_BRANE_TYPE,
    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
    CORE_MESSAGE_BRANE_TYPE,
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
)
from .content import PreparedMessageContent
from .storage import (
    owned_message_parent,
    registry_for,
    require_owned_conversation,
    require_owned_messages,
)

MESSAGE_GRAPH_OPERATION_ERRORS = (
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
    BraneValidationError,
    EventValidationError,
    TransactionError,
    BraneReadError,
    RelationReadError,
    EventReadError,
    ConversationStorageError,
    LocalIdentityUnavailable,
    ResourceAuthorityError,
)


class MessageGraphWriteError(RuntimeError):
    """Raised when trusted local message graph facts cannot be recorded."""


class MessageGraphWriteUnconfirmedError(RuntimeError):
    """A write may have committed; do not automatically repeat the operation."""


@dataclass(frozen=True, slots=True)
class PreparedModelInputLineage:
    message_ids: tuple[str, ...]
    terminal_event_id: str
    relation_type: str
    actor_id: str | None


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
    storage_provider,
    expected_history=None,
    conversation_id: str,
    text_blocks: Sequence[str],
    actor_id: str | None,
) -> MessageGraphRecord:
    try:
        with storage_provider.session() as session, session.transaction() as scope:
            session.require_participants(scope)
            session.history.require_current(
                (session.admitted_history if expected_history is None else expected_history),
                scope=scope,
            )
            registry = registry_for(session)
            require_owned_conversation(session, conversation_id)
            stored_object = prepare_text_blocks_content(text_blocks)
            record = record_message_graph_in_current_transaction(
                registry=registry,
                scope=scope,
                conversation_id=conversation_id,
                content=stored_object,
                content_store=session.structured_content,
                actor_id=actor_id,
            )
    except TransactionCommitOutcomeUnknownError, TransactionRollbackOutcomeUnknownError:
        raise MessageGraphWriteUnconfirmedError("Conversation write is unconfirmed.") from None
    except MESSAGE_GRAPH_OPERATION_ERRORS:
        raise MessageGraphWriteError("conversation graph could not be recorded.") from None

    return record


def record_text_blocks_message_with_model_invocation_relation_for_conversation(
    *,
    app_home: Path,
    storage_provider,
    expected_history=None,
    conversation_id: str,
    text_blocks: Sequence[str],
    terminal_event_id: str,
    relation_type: str,
    actor_id: str | None,
) -> tuple[MessageGraphRecord, str]:
    try:
        with storage_provider.session() as session, session.transaction() as scope:
            session.require_participants(scope)
            session.history.require_current(
                (session.admitted_history if expected_history is None else expected_history),
                scope=scope,
            )
            registry = registry_for(session)
            require_owned_conversation(session, conversation_id)
            stored_object = prepare_text_blocks_content(text_blocks)
            record, (provenance_relation,) = record_message_graph_with_links(
                registry=registry,
                scope=scope,
                conversation_id=conversation_id,
                content=stored_object,
                content_store=session.structured_content,
                actor_id=actor_id,
                planned_links=True,
                links_for_message=lambda message: (
                    _event_link(
                        message, terminal_event_id, "model_invocation_event", relation_type
                    ),
                ),
            )
    except TransactionCommitOutcomeUnknownError, TransactionRollbackOutcomeUnknownError:
        raise MessageGraphWriteUnconfirmedError("Conversation write is unconfirmed.") from None
    except MessageGraphWriteError:
        raise
    except MESSAGE_GRAPH_OPERATION_ERRORS:
        raise MessageGraphWriteError("conversation graph could not be recorded.") from None

    return record, provenance_relation.id


def record_text_blocks_message_with_capability_invocation_relation_for_conversation(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission,
    conversation_id: str,
    text_blocks: Sequence[str],
    expected_trace: Event,
    relation_type: str,
    actor_id: str | None,
) -> tuple[MessageGraphRecord, str]:
    try:
        with storage_provider.session() as session, session.transaction() as scope:
            session.require_participants(scope)
            session.history.require_current(expected_history, scope=scope)
            require_owned_conversation(session, conversation_id)
            if session.events.get_event(expected_trace.id) != expected_trace:
                raise MessageGraphWriteError("capability invocation trace is no longer current.")
            registry = registry_for(session)
            stored_object = prepare_text_blocks_content(text_blocks)
            record, (provenance_relation,) = record_message_graph_with_links(
                registry=registry,
                scope=scope,
                conversation_id=conversation_id,
                content=stored_object,
                content_store=session.structured_content,
                actor_id=actor_id,
                planned_links=True,
                links_for_message=lambda message: (
                    _event_link(
                        message, expected_trace.id, "capability_invocation_event", relation_type
                    ),
                ),
            )
            ids = record.conversation_message_relation_id, record.message_content_relation_id
            written = session.relations.get_relations(ids)
            required_relations = (written.get(ids[0]), written.get(ids[1]), provenance_relation)
            if any(relation is None for relation in required_relations):
                raise MessageGraphWriteError("conversation graph could not be recorded.")
    except TransactionOutcomeUnknownError:
        raise MessageGraphWriteUnconfirmedError("Conversation write is unconfirmed.") from None
    except MessageGraphWriteError:
        raise
    except MESSAGE_GRAPH_OPERATION_ERRORS:
        raise MessageGraphWriteError("conversation graph could not be recorded.") from None

    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            session.history.require_current(expected_history)
            parent = owned_message_parent(session, record.message_id)
            if (
                parent is None
                or parent.id != conversation_id
                or session.events.get_event(expected_trace.id) != expected_trace
            ):
                raise MessageGraphWriteUnconfirmedError("Conversation write is unconfirmed.")
            confirmed = session.relations.get_relations(
                tuple(relation.id for relation in required_relations)
            )
            events = session.events.get_events(
                tuple(relation.source_event_id for relation in required_relations)
            )
            for expected, event in zip(required_relations, events, strict=True):
                actual = confirmed.get(expected.id)
                if actual != expected:
                    raise MessageGraphWriteUnconfirmedError("Conversation write is unconfirmed.")
                require_relation_fact(
                    actual,
                    event,
                    relation_type=expected.relation_type,
                    participants=expected.participants,
                )
    except MESSAGE_GRAPH_OPERATION_ERRORS:
        raise MessageGraphWriteUnconfirmedError("Conversation write is unconfirmed.") from None

    return record, provenance_relation.id


def prepare_text_blocks_content(text_blocks: Sequence[str]) -> PreparedMessageContent:
    """Validate bytes in memory; the graph writer publishes them transactionally."""
    try:
        return PreparedMessageContent(message_content_bytes_from_text_blocks(tuple(text_blocks)))
    except MessageContentValidationError:
        raise MessageGraphWriteError("message content is invalid.") from None


def record_message_graph_in_current_transaction(
    *,
    registry: BraneCommands,
    scope: TransactionScope,
    conversation_id: str,
    content: PreparedMessageContent,
    content_store: StructuredContentStore,
    actor_id: str | None,
) -> MessageGraphRecord:
    """Message graph and exact body share the caller's selected database writer."""
    record, _ = record_message_graph_with_links(
        registry=registry,
        scope=scope,
        conversation_id=conversation_id,
        content=content,
        content_store=content_store,
        actor_id=actor_id,
    )
    return record


def record_message_graph_with_links(
    *,
    registry,
    scope,
    conversation_id,
    content,
    content_store,
    actor_id,
    links_for_message=None,
    planned_links=False,
    preceding_branes=(),
    preceding_input=None,
):
    """Publish the message and its caller's adjacent canonical links in the same writer."""
    if type(content) is not PreparedMessageContent:
        raise MessageGraphWriteError("message content is invalid.")
    supports = getattr(registry, "supports_linked_content", None)
    publication = None
    if (
        callable(supports)
        and (links_for_message is None or planned_links)
        and supports(scope, content_store) is True
    ):
        publication = (content_store, MESSAGE_CONTENT_SCHEMA_ID, content.content)
    record, links = _record_linked_message(
        registry=registry,
        scope=scope,
        conversation_id=conversation_id,
        content_object_id=content.object_id.value,
        content_size_bytes=content.size_bytes,
        actor_id=actor_id,
        links_for_message=links_for_message,
        planned_links=planned_links,
        preceding_branes=preceding_branes,
        preceding_input=preceding_input,
        publication=publication,
    )
    if publication is not None:
        return record, links
    stored = content_store.publish(
        brane_id=record.message_id,
        schema_id=MESSAGE_CONTENT_SCHEMA_ID,
        content=content.content,
        scope=scope,
    )
    if stored.object_id != content.object_id or stored.size_bytes != content.size_bytes:
        raise ObjectStoreIntegrityError("Message publication identity differs.")
    return record, links


def _record_message_graph_in_current_transaction(
    *,
    registry,
    scope,
    conversation_id,
    content_object_id,
    content_size_bytes,
    actor_id,
):
    record, _ = _record_linked_message(
        registry=registry,
        scope=scope,
        conversation_id=conversation_id,
        content_object_id=content_object_id,
        content_size_bytes=content_size_bytes,
        actor_id=actor_id,
        links_for_message=None,
    )
    return record


def supports_message_graph(registry, scope):
    check = getattr(type(registry), "supports_linked_brane_creation", None)
    return check is not None and registry.supports_linked_brane_creation(scope) is True


def prepare_turn_message(
    conversation_id, content, links, *, preceding_branes=(), preceding_input=None
):
    from branespace.kernel.ports.agents.personal_turns import PersonalTurnMessage
    from branespace.kernel.services.branes.service import new_id

    if type(content) is not PreparedMessageContent:
        raise MessageGraphWriteError("message content is invalid.")
    key = new_id()
    return PersonalTurnMessage(
        message_id=key,
        parent=(conversation_id, CORE_CONVERSATION_BRANE_TYPE),
        nodes=(*preceding_branes, (key, CORE_MESSAGE_BRANE_TYPE)),
        relations=_message_relations(conversation_id, key, content.object_id.value, links(key)),
        schema=MESSAGE_CONTENT_SCHEMA_ID,
        content=content.content,
        preceding_relations=(
            ()
            if preceding_input is None
            else model_input_links(
                preceding_input.message_ids,
                preceding_input.terminal_event_id,
                preceding_input.relation_type,
            )
        ),
        preceding_actor_id=None if preceding_input is None else preceding_input.actor_id,
        required_branes=(
            ()
            if preceding_input is None
            else tuple(
                (identity, CORE_MESSAGE_BRANE_TYPE) for identity in preceding_input.message_ids
            )
        ),
    )


def _record_linked_message(
    *,
    registry,
    scope,
    conversation_id,
    content_object_id,
    content_size_bytes,
    actor_id,
    links_for_message,
    planned_links=False,
    preceding_branes=(),
    preceding_input=None,
    publication=None,
):
    if (
        publication
        or preceding_input
        or preceding_branes
        or (links_for_message is None or planned_links)
        and supports_message_graph(registry, scope)
    ):
        from branespace.kernel.services.branes.service import new_id

        message_id = new_id()
        additional = () if links_for_message is None else tuple(links_for_message(message_id))
        drafts = _message_relations(conversation_id, message_id, content_object_id, additional)
        prefix = {}
        if publication is not None:
            store, schema, raw = publication
            prefix["structured_content"] = (store, message_id, schema, raw)
        if preceding_input is not None:
            prefix.update(
                preceding_relations=model_input_links(
                    preceding_input.message_ids,
                    preceding_input.terminal_event_id,
                    preceding_input.relation_type,
                ),
                preceding_actor_id=preceding_input.actor_id,
                required_branes=tuple(
                    (identity, CORE_MESSAGE_BRANE_TYPE) for identity in preceding_input.message_ids
                ),
            )
        _, relations = registry.create_linked_branes_in_current_transaction(
            scope=scope,
            nodes=(*preceding_branes, (message_id, CORE_MESSAGE_BRANE_TYPE)),
            relations=drafts,
            parent=(conversation_id, CORE_CONVERSATION_BRANE_TYPE),
            actor_id=actor_id,
            **prefix,
        )
    else:
        conversation = registry.get_brane(conversation_id)
        if conversation is None:
            raise BraneValidationError("conversation was not found.")
        if conversation.brane_type != CORE_CONVERSATION_BRANE_TYPE:
            raise BraneValidationError("expected core.conversation.")
        message = registry.create_brane_in_current_transaction(
            scope=scope, brane_type=CORE_MESSAGE_BRANE_TYPE, actor_id=actor_id
        )
        message_id = message.id
        additional = () if links_for_message is None else tuple(links_for_message(message_id))
        drafts = _message_relations(conversation.id, message_id, content_object_id, additional)
        relations = registry.create_relations_in_current_transaction(
            scope=scope, actor_id=actor_id, relations=drafts
        )
    message_link, content_link, *links = relations
    return MessageGraphRecord(
        message_id=message_id,
        content_object_id=content_object_id,
        content_size_bytes=content_size_bytes,
        conversation_message_relation_id=message_link.id,
        message_content_relation_id=content_link.id,
    ), tuple(links)


def _message_relations(conversation_id, message_id, content_object_id, additional):
    return (
        RelationDraft(
            CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
            (
                RelationParticipant(
                    role="conversation",
                    target_type=RelationTargetType.BRANE,
                    target_id=conversation_id,
                    position=1,
                ),
                RelationParticipant(
                    role="message",
                    target_type=RelationTargetType.BRANE,
                    target_id=message_id,
                    position=2,
                ),
            ),
        ),
        RelationDraft(
            CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
            (
                RelationParticipant(
                    role="message",
                    target_type=RelationTargetType.BRANE,
                    target_id=message_id,
                    position=1,
                ),
                RelationParticipant(
                    role="content",
                    target_type=RelationTargetType.OBJECT,
                    target_id=content_object_id,
                    position=2,
                ),
            ),
        ),
        *additional,
    )


def record_message_model_invocation_relation(
    *,
    app_home: Path,
    storage_provider,
    expected_history=None,
    message_id: str,
    terminal_event_id: str,
    relation_type: str,
    actor_id: str | None,
) -> str:
    try:
        with storage_provider.session() as session, session.transaction() as scope:
            session.require_participants(scope)
            session.history.require_current(
                (session.admitted_history if expected_history is None else expected_history),
                scope=scope,
            )
            registry = registry_for(session)
            if owned_message_parent(session, message_id) is None:
                raise ResourceAuthorityError("Private message is unavailable.")
            relation = _record_message_model_invocation_relation_in_current_transaction(
                registry=registry,
                scope=scope,
                message_id=message_id,
                terminal_event_id=terminal_event_id,
                relation_type=relation_type,
                actor_id=actor_id,
            )
    except TransactionCommitOutcomeUnknownError, TransactionRollbackOutcomeUnknownError:
        raise MessageGraphWriteUnconfirmedError("Conversation write is unconfirmed.") from None
    except MESSAGE_GRAPH_OPERATION_ERRORS:
        raise MessageGraphWriteError("message provenance relation could not be recorded.") from None

    return relation.id


def record_message_model_invocation_relations(
    *,
    app_home: Path,
    storage_provider,
    expected_history=None,
    message_ids: Iterable[str],
    terminal_event_id: str,
    relation_type: str,
    actor_id: str | None,
) -> tuple[str, ...]:
    try:
        with storage_provider.session() as session, session.transaction() as scope:
            session.require_participants(scope)
            session.history.require_current(
                (session.admitted_history if expected_history is None else expected_history),
                scope=scope,
            )
            registry = registry_for(session)
            relation_ids = []
            for group in batched(message_ids, 100, strict=False):
                require_owned_messages(session, group)
                relation_ids.extend(
                    _write_model_invocation_links(
                        registry,
                        scope,
                        group,
                        terminal_event_id,
                        relation_type,
                        actor_id,
                    )
                )
    except TransactionCommitOutcomeUnknownError, TransactionRollbackOutcomeUnknownError:
        raise MessageGraphWriteUnconfirmedError("Conversation write is unconfirmed.") from None
    except MESSAGE_GRAPH_OPERATION_ERRORS:
        raise MessageGraphWriteError("message provenance relation could not be recorded.") from None

    return tuple(relation_ids)


def record_message_model_invocation_relations_in_current_transaction(
    *,
    registry: BraneCommands,
    scope: TransactionScope,
    message_ids: Iterable[str],
    terminal_event_id: str,
    relation_type: str,
    actor_id: str | None,
) -> tuple[str, ...]:
    """Record an ordered input-message provenance batch in the caller's transaction."""

    relation_ids = []
    for group in batched(message_ids, 100, strict=False):
        read = getattr(registry, "get_branes", None)
        messages = (
            tuple(registry.get_brane(identity) for identity in group)
            if read is None
            else read(group)
        )
        if any(
            message is None
            or message.id != identity
            or message.brane_type != CORE_MESSAGE_BRANE_TYPE
            for identity, message in zip(group, messages, strict=True)
        ):
            raise BraneValidationError("expected core.message.")
        relation_ids.extend(
            _write_model_invocation_links(
                registry,
                scope,
                group,
                terminal_event_id,
                relation_type,
                actor_id,
            )
        )
    return tuple(relation_ids)


def model_input_links(message_ids, terminal_event_id, relation_type):
    return tuple(
        _event_link(identity, terminal_event_id, "model_invocation_event", relation_type)
        for identity in message_ids
    )


def _write_model_invocation_links(
    registry, scope, message_ids, terminal_event_id, relation_type, actor_id
):
    drafts = model_input_links(message_ids, terminal_event_id, relation_type)
    write = getattr(registry, "create_relations_in_current_transaction", None)
    if callable(write):
        results = write(scope=scope, actor_id=actor_id, relations=drafts)
    else:
        results = tuple(
            registry.create_relation_in_current_transaction(
                scope=scope,
                actor_id=actor_id,
                relation_type=draft.relation_type,
                participants=draft.participants,
            )
            for draft in drafts
        )
    return tuple(relation.id for relation in results)


def _event_link(message, event, role, kind):
    return RelationDraft(
        kind,
        (
            RelationParticipant("message", RelationTargetType.BRANE, message, 1),
            RelationParticipant(role, RelationTargetType.EVENT, event, 2),
        ),
    )


def _record_message_model_invocation_relation_in_current_transaction(
    *,
    registry: BraneCommands,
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
    registry: BraneCommands,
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
