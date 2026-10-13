from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_EVENT_SOURCE,
    ModelInvocationValidationError,
    parse_model_invocation_terminal_payload,
)
from branespace.kernel.domain.substrate.branes import (
    BraneValidationError,
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.events import EventValidationError, require_non_empty
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationEventStore,
    ConversationStorageError,
    ConversationStorageProvider,
    ConversationStorageSession,
)
from branespace.kernel.ports.substrate.events import EventReadError
from branespace.kernel.ports.substrate.relations import RelationReadError
from branespace.kernel.ports.substrate.transactions import TransactionError
from branespace.kernel.services.branes.identity_facts import require_relation_fact

from ._invocation_event_inspection import (
    _MODEL_INVOCATION_TERMINAL_EVENT_TYPES,
    capability_trace_event_not_found,
    delegation_intent_event_not_found,
    inspect_capability_invocation_trace_event,
    inspect_delegation_intent_event,
    inspect_terminal_model_invocation_event,
    terminal_event_not_found,
)
from .contracts import CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE
from .dtos import (
    CapabilityInvocationTraceInspectResult,
    DelegatedModelInferenceRelationInspectResult,
    DelegatedModelInferenceTraceParentLinksInspectResult,
    ModelInferenceDelegationIntentInspectResult,
    ModelInvocationDelegatedModelInferenceLinksInspectResult,
    TerminalModelInvocationEventInspectResult,
)

_DELEGATED_MODEL_INFERENCE_RELATION_TYPES = (
    CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE,
)
_DELEGATED_MODEL_INFERENCE_RELATION_LIMIT = 100
_CHILD_TRACE_STATES_REQUIRING_INVOCATION_ID = frozenset(
    {"provider_failed", "response_invalid", "succeeded"}
)
_DELEGATION_INTENT_EVENT_ROLE = "delegation_intent_event"

_MODEL_INSPECTION_ERRORS = (
    BraneValidationError,
    CoreStorageUnavailable,
    ConversationStorageError,
    EventReadError,
    EventValidationError,
    RelationReadError,
    ResourceAuthorityError,
    TransactionError,
)


@dataclass(frozen=True)
class _RelationParticipantShape:
    role: str
    target_type: RelationTargetType
    target_id: str | None
    position: int
    missing_error: str


@dataclass(frozen=True)
class ModelInvocationTerminalEventResult:
    sequence: int
    event_id: str
    event_type: str
    terminal_state: str
    provider_failure_code: str | None


def read_model_invocation_terminal_event_after(
    *,
    storage_provider: ConversationStorageProvider,
    invocation_id: str,
    after_sequence: int,
) -> ModelInvocationTerminalEventResult | None:
    normalized_invocation_id = require_non_empty("invocation_id", invocation_id)
    if type(after_sequence) is not int or after_sequence < 0:
        raise ValueError("after_sequence must be a non-negative integer.")
    latest: ModelInvocationTerminalEventResult | None = None
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            events = session.events.list_events_by_type(
                event_types=_MODEL_INVOCATION_TERMINAL_EVENT_TYPES,
                invocation_id=normalized_invocation_id,
                after_sequence=after_sequence,
            )
            for event in events:
                if event.source != MODEL_INVOCATION_EVENT_SOURCE:
                    continue
                try:
                    payload = parse_model_invocation_terminal_payload(event.payload)
                except ModelInvocationValidationError:
                    continue
                if (
                    payload["invocation_id"] != normalized_invocation_id
                    or event.event_type != f"kernel.model.invocation.{payload['terminal_state']}"
                ):
                    continue
                latest = ModelInvocationTerminalEventResult(
                    sequence=event.sequence,
                    event_id=event.id,
                    event_type=event.event_type,
                    terminal_state=payload["terminal_state"],
                    provider_failure_code=payload["provider_error_reason"],
                )
        return latest
    except _MODEL_INSPECTION_ERRORS:
        raise EventReadError("Model invocation storage is unavailable.") from None


def inspect_model_invocation_delegated_model_inference_links(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    model_invocation_event_id: str,
) -> ModelInvocationDelegatedModelInferenceLinksInspectResult:
    app_home = resolve_home(home)
    event_id = require_non_empty("model_invocation_event_id", model_invocation_event_id)
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            parent = inspect_terminal_model_invocation_event(session.events, event_id=event_id)
            relations = tuple(
                parent_anchor_delegated_model_inference_relation(
                    relation,
                    events=session.events,
                    parent_event=parent,
                    parent_event_id=event_id,
                )
                for relation in read_delegation_relations(session, event_id)
            )
            return ModelInvocationDelegatedModelInferenceLinksInspectResult(
                app_home=app_home,
                database_error=None,
                model_invocation_event_id=event_id,
                model_invocation_event=parent,
                relation_count=len(relations),
                relations=relations,
            )
    except _MODEL_INSPECTION_ERRORS:
        return ModelInvocationDelegatedModelInferenceLinksInspectResult(
            app_home=app_home,
            database_error="Model invocation storage is unavailable.",
            model_invocation_event_id=event_id,
            model_invocation_event=terminal_event_not_found(event_id),
            relation_count=0,
            relations=(),
        )


def inspect_delegated_model_inference_trace_parent_links(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    trace_event_id: str,
) -> DelegatedModelInferenceTraceParentLinksInspectResult:
    app_home = resolve_home(home)
    event_id = require_non_empty("trace_event_id", trace_event_id)
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            trace = inspect_capability_invocation_trace_event(session.events, event_id=event_id)
            relations = tuple(
                child_anchor_delegated_model_inference_relation(
                    relation,
                    events=session.events,
                    trace_event=trace,
                    trace_event_id=event_id,
                )
                for relation in read_delegation_relations(session, event_id)
            )
            return DelegatedModelInferenceTraceParentLinksInspectResult(
                app_home=app_home,
                database_error=None,
                trace_event_id=event_id,
                trace_event=trace,
                relation_count=len(relations),
                relations=relations,
            )
    except _MODEL_INSPECTION_ERRORS:
        return DelegatedModelInferenceTraceParentLinksInspectResult(
            app_home=app_home,
            database_error="Model invocation storage is unavailable.",
            trace_event_id=event_id,
            trace_event=capability_trace_event_not_found(event_id),
            relation_count=0,
            relations=(),
        )


def read_delegation_relations(
    session: ConversationStorageSession, event_id: str
) -> tuple[Relation, ...]:
    relations = session.relations.list_relations_for_target_by_types(
        target_type=RelationTargetType.EVENT.value,
        target_id=event_id,
        relation_types=_DELEGATED_MODEL_INFERENCE_RELATION_TYPES,
        limit=_DELEGATED_MODEL_INFERENCE_RELATION_LIMIT,
    )
    for relation in relations:
        require_relation_fact(
            relation,
            session.events.get_event(relation.source_event_id),
            relation_type=CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE,
            participants=relation.participants,
        )
    return relations


def parent_anchor_delegated_model_inference_relation(
    relation: Relation,
    *,
    events: ConversationEventStore,
    parent_event: TerminalModelInvocationEventInspectResult,
    parent_event_id: str,
) -> DelegatedModelInferenceRelationInspectResult:
    parent_shape = _RelationParticipantShape(
        role="parent_model_invocation_event",
        target_type=RelationTargetType.EVENT,
        target_id=parent_event_id,
        position=1,
        missing_error="parent model invocation event participant missing",
    )
    child_shape = _RelationParticipantShape(
        role="child_model_inference_trace_event",
        target_type=RelationTargetType.EVENT,
        target_id=None,
        position=2,
        missing_error="child model inference trace event participant missing",
    )
    intent_shape = delegation_intent_participant_shape()
    shapes = delegated_relation_shapes(relation, parent_shape, child_shape, intent_shape)
    relation_error = relation_shape_error(relation, shapes)
    parent_participant = participant_for_shape(relation, parent_shape)
    child_participant = participant_for_shape(relation, child_shape)
    intent_participant = participant_for_shape(relation, intent_shape)

    child_trace_event_id = (
        None
        if relation_error is not None or child_participant is None
        else child_participant.target_id
    )
    intent_event_id = (
        None
        if relation_error is not None or intent_participant is None
        else intent_participant.target_id
    )
    child_trace_event = (
        capability_trace_event_not_found("")
        if child_trace_event_id is None
        else inspect_capability_invocation_trace_event(events, event_id=child_trace_event_id)
    )
    intent_event = (
        delegation_intent_event_not_found("")
        if intent_event_id is None
        else inspect_delegation_intent_event(events, event_id=intent_event_id)
    )
    relation_error = delegated_model_relation_error(
        relation_error,
        parent_event=parent_event,
        child_trace_event=child_trace_event,
        delegation_intent_event=(intent_event if intent_participant is not None else None),
    )
    return DelegatedModelInferenceRelationInspectResult(
        relation_id=relation.id,
        relation_type=relation.relation_type,
        source_event_id=relation.source_event_id,
        created_at=relation.created_at,
        parent_model_invocation_event_id=parent_event_id
        if parent_participant is not None
        else None,
        child_model_inference_trace_event_id=child_trace_event_id,
        delegation_intent_event_id=intent_event_id,
        relation_error=relation_error,
        parent_model_invocation_event=parent_event
        if parent_participant is not None
        else terminal_event_not_found(""),
        child_trace_event=child_trace_event,
        delegation_intent_event=intent_event,
    )


def child_anchor_delegated_model_inference_relation(
    relation: Relation,
    *,
    events: ConversationEventStore,
    trace_event: CapabilityInvocationTraceInspectResult,
    trace_event_id: str,
) -> DelegatedModelInferenceRelationInspectResult:
    parent_shape = _RelationParticipantShape(
        role="parent_model_invocation_event",
        target_type=RelationTargetType.EVENT,
        target_id=None,
        position=1,
        missing_error="parent model invocation event participant missing",
    )
    child_shape = _RelationParticipantShape(
        role="child_model_inference_trace_event",
        target_type=RelationTargetType.EVENT,
        target_id=trace_event_id,
        position=2,
        missing_error="child model inference trace event participant missing",
    )
    intent_shape = delegation_intent_participant_shape()
    shapes = delegated_relation_shapes(relation, parent_shape, child_shape, intent_shape)
    relation_error = relation_shape_error(relation, shapes)
    parent_participant = participant_for_shape(relation, parent_shape)
    child_participant = participant_for_shape(relation, child_shape)
    intent_participant = participant_for_shape(relation, intent_shape)

    parent_event_id = (
        None
        if relation_error is not None or parent_participant is None
        else parent_participant.target_id
    )
    intent_event_id = (
        None
        if relation_error is not None or intent_participant is None
        else intent_participant.target_id
    )
    parent_event = (
        terminal_event_not_found("")
        if parent_event_id is None
        else inspect_terminal_model_invocation_event(events, event_id=parent_event_id)
    )
    relation_trace_event = (
        trace_event if child_participant is not None else capability_trace_event_not_found("")
    )
    intent_event = (
        delegation_intent_event_not_found("")
        if intent_event_id is None
        else inspect_delegation_intent_event(events, event_id=intent_event_id)
    )
    relation_error = delegated_model_relation_error(
        relation_error,
        parent_event=parent_event,
        child_trace_event=relation_trace_event,
        delegation_intent_event=(intent_event if intent_participant is not None else None),
    )
    return DelegatedModelInferenceRelationInspectResult(
        relation_id=relation.id,
        relation_type=relation.relation_type,
        source_event_id=relation.source_event_id,
        created_at=relation.created_at,
        parent_model_invocation_event_id=parent_event_id,
        child_model_inference_trace_event_id=trace_event_id
        if child_participant is not None
        else None,
        delegation_intent_event_id=intent_event_id,
        relation_error=relation_error,
        parent_model_invocation_event=parent_event,
        child_trace_event=relation_trace_event,
        delegation_intent_event=intent_event,
    )


def delegation_intent_participant_shape() -> _RelationParticipantShape:
    return _RelationParticipantShape(
        role=_DELEGATION_INTENT_EVENT_ROLE,
        target_type=RelationTargetType.EVENT,
        target_id=None,
        position=3,
        missing_error="delegation intent event participant missing",
    )


def delegated_relation_shapes(
    relation: Relation,
    parent_shape: _RelationParticipantShape,
    child_shape: _RelationParticipantShape,
    intent_shape: _RelationParticipantShape,
) -> tuple[_RelationParticipantShape, ...]:
    if len(relation.participants) == 2:
        return (parent_shape, child_shape)
    return (parent_shape, child_shape, intent_shape)


def relation_shape_error(
    relation: Relation,
    shapes: tuple[_RelationParticipantShape, ...],
    *,
    invalid_error: str = "relation participants invalid",
) -> str | None:
    if len(relation.participants) != len(shapes):
        return invalid_error
    for shape in shapes:
        participant = participant_for_shape(relation, shape)
        if participant is None:
            return shape.missing_error
        if participant.position != shape.position:
            return invalid_error
    return None


def participant_for_shape(
    relation: Relation,
    shape: _RelationParticipantShape,
) -> RelationParticipant | None:
    for participant in relation.participants:
        if (
            participant.role == shape.role
            and participant.target_type == shape.target_type
            and (shape.target_id is None or participant.target_id == shape.target_id)
        ):
            return participant
    return None


def delegated_model_relation_error(
    current_error: str | None,
    *,
    parent_event: TerminalModelInvocationEventInspectResult,
    child_trace_event: CapabilityInvocationTraceInspectResult,
    delegation_intent_event: ModelInferenceDelegationIntentInspectResult | None,
) -> str | None:
    if current_error is not None:
        return current_error
    if not parent_event.found:
        return "parent model invocation event not found"
    if parent_event.event_error is not None:
        return "parent model invocation event invalid"
    if not child_trace_event.found:
        return "child trace event not found"
    if child_trace_event.event_error is not None:
        return "child trace event invalid"
    if child_trace_event.capability_name != MODEL_INFER_CAPABILITY_NAME:
        return "child trace event capability unsupported"
    if child_trace_event.selected_capability_name != MODEL_INFER_CAPABILITY_NAME:
        return "child trace selected capability unsupported"
    if parent_event.invocation_id is None:
        return "parent model invocation id missing"
    if (
        child_trace_event.invocation_id is None
        and child_trace_event.invocation_state in _CHILD_TRACE_STATES_REQUIRING_INVOCATION_ID
    ):
        return "child trace invocation id missing"
    if (
        child_trace_event.invocation_id is not None
        and parent_event.invocation_id == child_trace_event.invocation_id
    ):
        return "parent and child invocation ids must be distinct"
    if parent_event.selected_provider_plugin_id is None:
        return "parent selected provider plugin missing"
    if child_trace_event.caller_plugin_id != parent_event.selected_provider_plugin_id:
        return "child trace caller does not match parent selected provider plugin"
    if parent_event.selected_provider_id is None:
        return "parent selected provider missing"
    if child_trace_event.selected_provider_id is None:
        return "child trace selected provider missing"
    if child_trace_event.selected_provider_id == parent_event.selected_provider_id:
        return "child trace provider matches parent selected provider"
    if child_trace_event.requested_provider_id != child_trace_event.selected_provider_id:
        return "child trace requested provider does not match selected provider"
    if child_trace_event.selected_provider_plugin_id is None:
        return "child trace selected provider plugin missing"
    if parent_event.sequence is None or child_trace_event.sequence is None:
        return "parent or child event sequence missing"
    if child_trace_event.sequence >= parent_event.sequence:
        return "child trace event must precede parent terminal event"
    if (
        child_trace_event.invocation_state != "succeeded"
        and parent_event.terminal_state == "completed"
    ):
        return "completed parent requires a successful child trace"
    if delegation_intent_event is None:
        return None
    if not delegation_intent_event.found:
        return "delegation intent event not found"
    if delegation_intent_event.event_error is not None:
        return "delegation intent event invalid"
    if delegation_intent_event.parent_invocation_id != parent_event.invocation_id:
        return "delegation intent parent invocation does not match parent event"
    if delegation_intent_event.original_caller_plugin_id != parent_event.caller_plugin_id:
        return "delegation intent caller does not match parent caller"
    if delegation_intent_event.actor_id != parent_event.caller_plugin_id:
        return "delegation intent actor does not match parent caller"
    if delegation_intent_event.delegator_plugin_id != child_trace_event.caller_plugin_id:
        return "delegation intent delegator does not match child caller"
    if delegation_intent_event.primary_provider_id != parent_event.selected_provider_id:
        return "delegation intent primary provider does not match parent provider"
    if (
        delegation_intent_event.primary_provider_plugin_id
        != parent_event.selected_provider_plugin_id
    ):
        return "delegation intent primary plugin does not match parent provider plugin"
    if delegation_intent_event.downstream_provider_id != child_trace_event.selected_provider_id:
        return "delegation intent downstream provider does not match child provider"
    if (
        delegation_intent_event.downstream_provider_plugin_id
        != child_trace_event.selected_provider_plugin_id
    ):
        return "delegation intent downstream plugin does not match child provider plugin"
    if delegation_intent_event.selected_model_id != parent_event.selected_model_id:
        return "delegation intent model does not match parent model"
    if delegation_intent_event.payload_persisted is not False:
        return "delegation intent payload persistence marker invalid"
    if delegation_intent_event.response_data_persisted is not False:
        return "delegation intent response persistence marker invalid"
    if delegation_intent_event.sequence is None:
        return "delegation intent event sequence missing"
    if delegation_intent_event.sequence >= child_trace_event.sequence:
        return "delegation intent event must precede child trace event"
    return None
