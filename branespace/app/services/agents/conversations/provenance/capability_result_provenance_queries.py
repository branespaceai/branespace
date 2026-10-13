from __future__ import annotations

from pathlib import Path
from typing import Any

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    CapabilityInvocationTraceValidationError,
    parse_capability_invocation_trace_payload,
)
from branespace.kernel.domain.substrate.branes import (
    Relation,
    RelationTargetType,
)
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
    CapabilityInvocationMessageLinksInspectResult,
    CapabilityInvocationTraceInspectResult,
    MessageCapabilityResultProvenanceInspectResult,
    MessageCapabilityResultProvenanceRelationResult,
)
from ..contracts.identities import (
    CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
)
from ..messages.queries import MAX_CONVERSATION_LIMIT, QUERY_ERRORS
from ..messages.storage import owned_message_parent, personal_scope
from .relation_shapes import (
    RelationParticipantShape,
    participant_for_shape,
    relation_shape_error,
)

CAPABILITY_RESULT_PROVENANCE_RELATION_TYPES = (
    CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
)


def inspect_message_capability_result_provenance(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    message_id: str,
) -> MessageCapabilityResultProvenanceInspectResult:
    app_home = resolve_home(home)
    message_id = require_non_empty("message_id", message_id)
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            if owned_message_parent(session, message_id) is None:
                return empty_message_capability_result_provenance(
                    app_home=app_home, message_id=message_id, database_error=None
                )
            brane = session.branes.get_brane(message_id)
            relations = session.relations.list_relations_for_target_by_types(
                target_type="brane",
                target_id=message_id,
                relation_types=CAPABILITY_RESULT_PROVENANCE_RELATION_TYPES,
                limit=MAX_CONVERSATION_LIMIT,
            )
            results = []
            for relation in relations:
                require_relation_fact(
                    relation,
                    session.events.get_event(relation.source_event_id),
                    relation_type=CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
                    participants=relation.participants,
                )
                results.append(
                    message_anchor_capability_result_relation(
                        relation, events=session.events, message_id=message_id
                    )
                )
            return MessageCapabilityResultProvenanceInspectResult(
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
    except (*QUERY_ERRORS, EventReadError, EventValidationError, TransactionError):
        return empty_message_capability_result_provenance(
            app_home=app_home,
            message_id=message_id,
            database_error="Conversation storage is unavailable.",
        )


def inspect_capability_invocation_message_links(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    trace_event_id: str,
) -> CapabilityInvocationMessageLinksInspectResult:
    app_home = resolve_home(home)
    trace_event_id = require_non_empty("trace_event_id", trace_event_id)
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            return capability_invocation_message_links_in_session(
                app_home=app_home,
                session=session,
                trace_event_id=trace_event_id,
            )
    except (*QUERY_ERRORS, EventReadError, EventValidationError, TransactionError):
        return CapabilityInvocationMessageLinksInspectResult(
            app_home=app_home,
            database_error="Conversation storage is unavailable.",
            trace_event_id=trace_event_id,
            trace_event=capability_trace_event_not_found(trace_event_id),
            relation_count=0,
            relations=(),
        )


def capability_invocation_message_links_in_session(
    *,
    app_home: Path,
    session: ConversationStorageSession,
    trace_event_id: str,
) -> CapabilityInvocationMessageLinksInspectResult:
    """Compose private links in the caller's already admitted read snapshot."""
    principal = personal_scope(session)
    relation_ids = session.conversations.private_message_relation_ids(
        principal,
        event_id=trace_event_id,
        relation_type=CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
        limit=MAX_CONVERSATION_LIMIT,
    )
    trace_event = inspect_capability_invocation_trace_event(session.events, event_id=trace_event_id)
    results = []
    for relation_id in relation_ids:
        relation = session.relations.get_relation(relation_id)
        if relation is None:
            continue
        require_relation_fact(
            relation,
            session.events.get_event(relation.source_event_id),
            relation_type=CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
            participants=relation.participants,
        )
        result = capability_invocation_anchor_provenance_relation(
            relation, trace_event=trace_event, trace_event_id=trace_event_id
        )
        if result.message_id is None or owned_message_parent(session, result.message_id) is None:
            continue
        results.append(result)
    return CapabilityInvocationMessageLinksInspectResult(
        app_home=app_home,
        database_error=None,
        trace_event_id=trace_event_id,
        trace_event=trace_event,
        relation_count=len(results),
        relations=tuple(results),
    )


def message_anchor_capability_result_relation(
    relation: Relation,
    *,
    events: ConversationEventStore,
    message_id: str,
) -> MessageCapabilityResultProvenanceRelationResult:
    message_shape = RelationParticipantShape(
        role="message",
        target_type=RelationTargetType.BRANE,
        target_id=message_id,
        position=1,
        missing_error="message participant missing",
    )
    event_shape = RelationParticipantShape(
        role="capability_invocation_event",
        target_type=RelationTargetType.EVENT,
        target_id=None,
        position=2,
        missing_error="capability invocation event participant missing",
    )
    relation_error = relation_shape_error(relation, (message_shape, event_shape))
    message_participant = participant_for_shape(relation, message_shape)
    event_participant = participant_for_shape(relation, event_shape)

    trace_event_id = (
        None
        if relation_error is not None or event_participant is None
        else event_participant.target_id
    )
    trace_event = (
        capability_trace_event_not_found("")
        if trace_event_id is None
        else inspect_capability_invocation_trace_event(events, event_id=trace_event_id)
    )
    return MessageCapabilityResultProvenanceRelationResult(
        relation_id=relation.id,
        relation_type=relation.relation_type,
        source_event_id=relation.source_event_id,
        created_at=relation.created_at,
        message_id=message_id if message_participant is not None else None,
        trace_event_id=trace_event_id,
        relation_error=relation_error,
        trace_event=trace_event,
    )


def capability_invocation_anchor_provenance_relation(
    relation: Relation,
    *,
    trace_event: CapabilityInvocationTraceInspectResult,
    trace_event_id: str,
) -> MessageCapabilityResultProvenanceRelationResult:
    message_shape = RelationParticipantShape(
        role="message",
        target_type=RelationTargetType.BRANE,
        target_id=None,
        position=1,
        missing_error="message participant missing",
    )
    event_shape = RelationParticipantShape(
        role="capability_invocation_event",
        target_type=RelationTargetType.EVENT,
        target_id=trace_event_id,
        position=2,
        missing_error="capability invocation event participant missing",
    )
    relation_error = relation_shape_error(relation, (message_shape, event_shape))
    event_participant = participant_for_shape(relation, event_shape)
    message_participant = participant_for_shape(relation, message_shape)

    relation_trace_event = (
        capability_trace_event_not_found("") if event_participant is None else trace_event
    )
    return MessageCapabilityResultProvenanceRelationResult(
        relation_id=relation.id,
        relation_type=relation.relation_type,
        source_event_id=relation.source_event_id,
        created_at=relation.created_at,
        message_id=None if message_participant is None else message_participant.target_id,
        trace_event_id=trace_event_id if event_participant is not None else None,
        relation_error=relation_error,
        trace_event=relation_trace_event,
    )


def inspect_capability_invocation_trace_event(
    events: ConversationEventStore,
    *,
    event_id: str,
) -> CapabilityInvocationTraceInspectResult:
    try:
        event = events.get_event(event_id)
    except EventReadError, EventValidationError:
        return capability_trace_event_error(
            event_id=event_id, found=False, event_error="trace event unavailable"
        )
    if event is None:
        return capability_trace_event_not_found(event_id)
    return capability_trace_event_from_read_result(
        EventReadResult(
            sequence=event.sequence,
            event_id=event.id,
            event_type=event.event_type,
            created_at=event.created_at,
            event=event,
            error=None,
        )
    )


def capability_trace_event_from_read_result(
    result: EventReadResult,
) -> CapabilityInvocationTraceInspectResult:
    event = result.event
    if event is None:
        return capability_trace_event_error(
            event_id=result.event_id,
            found=True,
            event_type=result.event_type,
            sequence=result.sequence,
            created_at=result.created_at,
            event_error="trace event invalid",
        )
    if event.event_type != CAPABILITY_INVOCATION_TRACED_EVENT_TYPE:
        return capability_trace_event_error(
            event_id=event.id,
            found=True,
            event_type=event.event_type,
            sequence=event.sequence,
            created_at=event.created_at,
            event_error="trace event type unsupported",
        )
    if event.source != CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE:
        return capability_trace_event_error(
            event_id=event.id,
            found=True,
            event_type=event.event_type,
            sequence=event.sequence,
            created_at=event.created_at,
            event_error="trace event source unsupported",
        )
    try:
        payload = parse_capability_invocation_trace_payload(event.payload)
    except CapabilityInvocationTraceValidationError:
        return capability_trace_event_error(
            event_id=event.id,
            found=True,
            event_type=event.event_type,
            sequence=event.sequence,
            created_at=event.created_at,
            event_error="trace event payload invalid",
        )

    return CapabilityInvocationTraceInspectResult(
        event_id=event.id,
        found=True,
        event_type=event.event_type,
        sequence=event.sequence,
        created_at=event.created_at,
        invocation_id=text_or_none(payload["invocation_id"]),
        command_name=text_or_none(payload["command_name"]),
        command_origin=text_or_none(payload["command_origin"]),
        caller_plugin_id=text_or_none(payload["caller_plugin_id"]),
        capability_name=text_or_none(payload["capability_name"]),
        requested_provider_id=text_or_none(payload["requested_provider_id"]),
        selected_provider_id=text_or_none(payload["selected_provider_id"]),
        selected_provider_plugin_id=text_or_none(payload["selected_provider_plugin_id"]),
        selected_capability_name=text_or_none(payload["selected_capability_name"]),
        selected_risk_class=text_or_none(payload["selected_risk_class"]),
        invocation_state=text_or_none(payload["invocation_state"]),
        invocation_reason=text_or_none(payload["invocation_reason"]),
        provider_error_type=text_or_none(payload["provider_error_type"]),
        provider_error_reason=text_or_none(payload["provider_error_reason"]),
        response_error=text_or_none(payload["response_error"]),
        payload_persisted=bool_or_none(payload["payload_persisted"]),
        response_data_persisted=bool_or_none(payload["response_data_persisted"]),
        event_error=None,
    )


def capability_trace_event_not_found(event_id: str) -> CapabilityInvocationTraceInspectResult:
    return capability_trace_event_error(
        event_id=event_id,
        found=False,
        event_error="trace event not found",
    )


def capability_trace_event_error(
    *,
    event_id: str,
    found: bool,
    event_error: str,
    event_type: str | None = None,
    sequence: int | None = None,
    created_at: str | None = None,
) -> CapabilityInvocationTraceInspectResult:
    return CapabilityInvocationTraceInspectResult(
        event_id=event_id,
        found=found,
        event_type=event_type,
        sequence=sequence,
        created_at=created_at,
        invocation_id=None,
        command_name=None,
        command_origin=None,
        caller_plugin_id=None,
        capability_name=None,
        requested_provider_id=None,
        selected_provider_id=None,
        selected_provider_plugin_id=None,
        selected_capability_name=None,
        selected_risk_class=None,
        invocation_state=None,
        invocation_reason=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
        payload_persisted=None,
        response_data_persisted=None,
        event_error=event_error,
    )


def empty_message_capability_result_provenance(
    *,
    app_home: Path,
    message_id: str,
    database_error: str | None,
) -> MessageCapabilityResultProvenanceInspectResult:
    return MessageCapabilityResultProvenanceInspectResult(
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


def bool_or_none(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None
