from __future__ import annotations

from pathlib import Path
from typing import Any

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    ModelInvocationValidationError,
    parse_model_invocation_terminal_payload,
)
from branespace.kernel.domain.substrate.branes import Relation, RelationTargetType
from branespace.kernel.domain.substrate.events import EventValidationError, require_non_empty
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationEventStore,
    ConversationStorageProvider,
    ConversationStorageSession,
)
from branespace.kernel.ports.substrate.events import EventReadError, EventReadResult
from branespace.kernel.ports.substrate.transactions import TransactionError
from branespace.kernel.services.branes.identity_facts import require_relation_fact

from ..contracts.dtos import (
    MessageModelProvenanceInspectResult,
    MessageModelProvenanceRelationResult,
    ModelInvocationMessageLinksInspectResult,
    TerminalModelInvocationEventInspectResult,
)
from ..contracts.identities import (
    CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from ..messages.queries import MAX_CONVERSATION_LIMIT, QUERY_ERRORS
from ..messages.storage import owned_message_parent, personal_scope
from .relation_shapes import RelationParticipantShape, participant_for_shape, relation_shape_error

PROVENANCE_RELATION_TYPES = (
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
    CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
)
TERMINAL_MODEL_INVOCATION_EVENT_TYPES = (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
)
PROVENANCE_READ_ERRORS = (*QUERY_ERRORS, EventReadError, EventValidationError, TransactionError)


def inspect_message_model_provenance(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    message_id: str,
) -> MessageModelProvenanceInspectResult:
    app_home = resolve_home(home)
    message_id = require_non_empty("message_id", message_id)
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            if owned_message_parent(session, message_id) is None:
                return empty_message_model_provenance(
                    app_home=app_home, message_id=message_id, database_error=None
                )
            brane = session.branes.get_brane(message_id)
            relations = session.relations.list_relations_for_target_by_types(
                target_type="brane",
                target_id=message_id,
                relation_types=PROVENANCE_RELATION_TYPES,
                limit=MAX_CONVERSATION_LIMIT,
            )
            results = []
            for relation in relations:
                require_relation_fact(
                    relation,
                    session.events.get_event(relation.source_event_id),
                    relation_type=relation.relation_type,
                    participants=relation.participants,
                )
                results.append(
                    message_anchor_provenance_relation(
                        relation, events=session.events, message_id=message_id
                    )
                )
            return MessageModelProvenanceInspectResult(
                app_home=app_home,
                database_error=None,
                message_id=message_id,
                found=True,
                brane_type=brane.brane_type,
                source_event_id=brane.source_event_id,
                created_at=brane.created_at,
                type_error=None,
                relation_count=len(results),
                relations=tuple(results),
            )
    except PROVENANCE_READ_ERRORS:
        return empty_message_model_provenance(
            app_home=app_home,
            message_id=message_id,
            database_error="Conversation storage is unavailable.",
        )


def inspect_model_invocation_message_links(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    terminal_event_id: str,
) -> ModelInvocationMessageLinksInspectResult:
    app_home = resolve_home(home)
    terminal_event_id = require_non_empty("terminal_event_id", terminal_event_id)
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            return model_invocation_message_links_in_session(
                app_home=app_home,
                session=session,
                terminal_event_id=terminal_event_id,
            )
    except PROVENANCE_READ_ERRORS:
        return ModelInvocationMessageLinksInspectResult(
            app_home=app_home,
            database_error="Conversation storage is unavailable.",
            terminal_event_id=terminal_event_id,
            terminal_event=terminal_event_not_found(terminal_event_id),
            relation_count=0,
            relations=(),
        )


def model_invocation_message_links_in_session(
    *,
    app_home: Path,
    session: ConversationStorageSession,
    terminal_event_id: str,
) -> ModelInvocationMessageLinksInspectResult:
    """Compose private links in the caller's already admitted read snapshot."""
    principal = personal_scope(session)
    relations = []
    for relation_type in PROVENANCE_RELATION_TYPES:
        for relation_id in session.conversations.private_message_relation_ids(
            principal,
            event_id=terminal_event_id,
            relation_type=relation_type,
            limit=MAX_CONVERSATION_LIMIT,
        ):
            relation = session.relations.get_relation(relation_id)
            if relation is not None:
                relations.append(relation)
    # Each native query scopes before LIMIT; this bounded merge retains the shared order.
    relations.sort(key=lambda relation: (relation.created_at, relation.id))
    terminal_event = inspect_terminal_model_invocation_event(
        session.events, event_id=terminal_event_id
    )
    results = []
    for relation in relations[:MAX_CONVERSATION_LIMIT]:
        require_relation_fact(
            relation,
            session.events.get_event(relation.source_event_id),
            relation_type=relation.relation_type,
            participants=relation.participants,
        )
        result = invocation_anchor_provenance_relation(
            relation,
            terminal_event=terminal_event,
            terminal_event_id=terminal_event_id,
        )
        if (
            result.message_id is not None
            and owned_message_parent(session, result.message_id) is not None
        ):
            results.append(result)
    return ModelInvocationMessageLinksInspectResult(
        app_home=app_home,
        database_error=None,
        terminal_event_id=terminal_event_id,
        terminal_event=terminal_event,
        relation_count=len(results),
        relations=tuple(results),
    )


def inspect_terminal_model_invocation_event(
    events: ConversationEventStore,
    *,
    event_id: str,
) -> TerminalModelInvocationEventInspectResult:
    try:
        event = events.get_event(event_id)
    except EventReadError, EventValidationError:
        return terminal_event_error(
            event_id=event_id, found=False, event_error="terminal event unavailable"
        )
    if event is None:
        return terminal_event_not_found(event_id)
    return terminal_event_from_read_result(
        EventReadResult(
            event_id=event.id,
            sequence=event.sequence,
            event_type=event.event_type,
            created_at=event.created_at,
            event=event,
            error=None,
        )
    )


def message_anchor_provenance_relation(
    relation: Relation,
    *,
    events: ConversationEventStore,
    message_id: str,
) -> MessageModelProvenanceRelationResult:
    message_shape = RelationParticipantShape(
        role="message",
        target_type=RelationTargetType.BRANE,
        target_id=message_id,
        position=1,
        missing_error="message participant missing",
    )
    event_shape = RelationParticipantShape(
        role="model_invocation_event",
        target_type=RelationTargetType.EVENT,
        target_id=None,
        position=2,
        missing_error="model invocation event participant missing",
    )
    relation_error = relation_shape_error(relation, (message_shape, event_shape))
    message_participant = participant_for_shape(relation, message_shape)
    event_participant = participant_for_shape(relation, event_shape)

    terminal_event_id = (
        None
        if relation_error is not None or event_participant is None
        else event_participant.target_id
    )
    terminal_event = (
        terminal_event_not_found("")
        if terminal_event_id is None
        else inspect_terminal_model_invocation_event(events, event_id=terminal_event_id)
    )
    return MessageModelProvenanceRelationResult(
        relation_id=relation.id,
        relation_type=relation.relation_type,
        source_event_id=relation.source_event_id,
        created_at=relation.created_at,
        message_id=message_id if message_participant is not None else None,
        terminal_event_id=terminal_event_id,
        relation_error=relation_error,
        terminal_event=terminal_event,
    )


def invocation_anchor_provenance_relation(
    relation: Relation,
    *,
    terminal_event: TerminalModelInvocationEventInspectResult,
    terminal_event_id: str,
) -> MessageModelProvenanceRelationResult:
    message_shape = RelationParticipantShape(
        role="message",
        target_type=RelationTargetType.BRANE,
        target_id=None,
        position=1,
        missing_error="message participant missing",
    )
    event_shape = RelationParticipantShape(
        role="model_invocation_event",
        target_type=RelationTargetType.EVENT,
        target_id=terminal_event_id,
        position=2,
        missing_error="model invocation event participant missing",
    )
    relation_error = relation_shape_error(relation, (message_shape, event_shape))
    event_participant = participant_for_shape(relation, event_shape)
    message_participant = participant_for_shape(relation, message_shape)

    relation_terminal_event = (
        terminal_event_not_found("") if event_participant is None else terminal_event
    )
    return MessageModelProvenanceRelationResult(
        relation_id=relation.id,
        relation_type=relation.relation_type,
        source_event_id=relation.source_event_id,
        created_at=relation.created_at,
        message_id=None if message_participant is None else message_participant.target_id,
        terminal_event_id=terminal_event_id if event_participant is not None else None,
        relation_error=relation_error,
        terminal_event=relation_terminal_event,
    )


def terminal_event_from_read_result(
    result: EventReadResult,
) -> TerminalModelInvocationEventInspectResult:
    event = result.event
    if event is None:
        return terminal_event_error(
            event_id=result.event_id,
            found=True,
            event_type=result.event_type,
            sequence=result.sequence,
            created_at=result.created_at,
            event_error="terminal event invalid",
        )
    if event.event_type not in TERMINAL_MODEL_INVOCATION_EVENT_TYPES:
        return terminal_event_error(
            event_id=event.id,
            found=True,
            event_type=event.event_type,
            sequence=event.sequence,
            created_at=event.created_at,
            event_error="terminal event type unsupported",
        )
    if event.source != MODEL_INVOCATION_EVENT_SOURCE:
        return terminal_event_error(
            event_id=event.id,
            found=True,
            event_type=event.event_type,
            sequence=event.sequence,
            created_at=event.created_at,
            event_error="terminal event source unsupported",
        )
    try:
        payload = parse_model_invocation_terminal_payload(event.payload)
        if event.event_type != f"kernel.model.invocation.{payload['terminal_state']}":
            raise ModelInvocationValidationError("terminal event state is inconsistent.")
    except ModelInvocationValidationError:
        return terminal_event_error(
            event_id=event.id,
            found=True,
            event_type=event.event_type,
            sequence=event.sequence,
            created_at=event.created_at,
            event_error="terminal event payload invalid",
        )

    return TerminalModelInvocationEventInspectResult(
        event_id=event.id,
        found=True,
        event_type=event.event_type,
        sequence=event.sequence,
        created_at=event.created_at,
        terminal_state=text_or_none(payload["terminal_state"]),
        caller_plugin_id=text_or_none(payload["caller_plugin_id"]),
        selected_provider_id=text_or_none(payload["selected_provider_id"]),
        selected_provider_plugin_id=text_or_none(payload["selected_provider_plugin_id"]),
        selected_model_id=text_or_none(payload["selected_model_id"]),
        request_schema_id=text_or_none(payload["request_schema_id"]),
        response_schema_id=text_or_none(payload["response_schema_id"]),
        provider_class=text_or_none(payload["provider_class"]),
        data_egress_class=text_or_none(payload["data_egress_class"]),
        connection_type_id=text_or_none(payload["connection_type_id"]),
        authority_scope_schema_id=text_or_none(payload["authority_scope_schema_id"]),
        authority_scope_digest=text_or_none(payload["authority_scope_digest"]),
        terminal_reason=text_or_none(payload["terminal_reason"]),
        event_error=None,
    )


def terminal_event_not_found(event_id: str) -> TerminalModelInvocationEventInspectResult:
    return terminal_event_error(
        event_id=event_id,
        found=False,
        event_error="terminal event not found",
    )


def terminal_event_error(
    *,
    event_id: str,
    found: bool,
    event_error: str,
    event_type: str | None = None,
    sequence: int | None = None,
    created_at: str | None = None,
) -> TerminalModelInvocationEventInspectResult:
    return TerminalModelInvocationEventInspectResult(
        event_id=event_id,
        found=found,
        event_type=event_type,
        sequence=sequence,
        created_at=created_at,
        terminal_state=None,
        caller_plugin_id=None,
        selected_provider_id=None,
        selected_provider_plugin_id=None,
        selected_model_id=None,
        request_schema_id=None,
        response_schema_id=None,
        provider_class=None,
        data_egress_class=None,
        connection_type_id=None,
        authority_scope_schema_id=None,
        authority_scope_digest=None,
        terminal_reason=None,
        event_error=event_error,
    )


def empty_message_model_provenance(
    *,
    app_home: Path,
    message_id: str,
    database_error: str | None,
) -> MessageModelProvenanceInspectResult:
    return MessageModelProvenanceInspectResult(
        app_home=app_home,
        database_error=database_error,
        message_id=message_id,
        found=False,
        brane_type=None,
        source_event_id=None,
        created_at=None,
        type_error=None,
        relation_count=0,
        relations=(),
    )


def text_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) else None
