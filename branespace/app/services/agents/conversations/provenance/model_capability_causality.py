from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    CapabilityInvocationTraceValidationError,
    parse_capability_invocation_trace_payload,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    ModelInvocationValidationError,
    parse_model_invocation_terminal_payload,
)
from branespace.kernel.domain.substrate.branes import (
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.events import Event, EventValidationError, require_non_empty
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationEventStore,
    ConversationStorageProvider,
    ConversationStorageSession,
)
from branespace.kernel.ports.substrate.events import EventReadError
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.branes.identity_facts import require_relation_fact

from ..contracts.dtos import (
    CapabilityInvocationModelRequestLinksInspectResult,
    CapabilityInvocationTraceInspectResult,
    ModelCapabilityRequestCausalityRecordResult,
    ModelCapabilityRequestCausalityRelationResult,
    ModelInvocationCapabilityRequestLinksInspectResult,
    TerminalModelInvocationEventInspectResult,
)
from ..contracts.identities import (
    CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,
)
from ..messages.commands import (
    CONVERSATION_RECORD_MODEL_CAPABILITY_REQUEST_COMMAND,
    ConversationCommandError,
    _require_core_conversations_source_contract,
    require_conversation_command_allowed,
)
from ..messages.queries import MAX_CONVERSATION_LIMIT
from ..messages.storage import registry_for
from .capability_result_provenance_queries import (
    capability_trace_event_not_found,
    inspect_capability_invocation_trace_event,
)
from .model_provenance_queries import (
    PROVENANCE_READ_ERRORS,
    inspect_terminal_model_invocation_event,
    terminal_event_not_found,
)
from .relation_shapes import RelationParticipantShape, participant_for_shape, relation_shape_error

MODEL_CAPABILITY_REQUEST_CAUSALITY_RELATION_TYPES = (
    CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,
)


@dataclass(frozen=True)
class CompletedModelInvocationForCausality:
    event: Event
    payload: Mapping[str, Any]


@dataclass(frozen=True)
class CapabilityTraceForCausality:
    event: Event
    payload: Mapping[str, Any]


def record_model_capability_request_causality(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    plugin_source_roots: Iterable[Path],
    model_invocation_event_id: str,
    capability_invocation_trace_event_id: str,
    command_origin: str | None,
    actor_id: str | None = None,
) -> ModelCapabilityRequestCausalityRecordResult:
    effective_command_origin = require_conversation_command_allowed(
        CONVERSATION_RECORD_MODEL_CAPABILITY_REQUEST_COMMAND,
        command_origin,
        actor_id,
    )
    app_home = resolve_home(home)
    _require_core_conversations_source_contract(
        tuple(plugin_source_roots),
        extra_required_relation_types=MODEL_CAPABILITY_REQUEST_CAUSALITY_RELATION_TYPES,
    )
    committed = False
    try:
        with storage_provider.session() as session:
            with session.transaction() as scope:
                session.require_participants(scope)
                history = session.history.current()
                model_invocation = read_completed_model_invocation_for_causality(
                    events=session.events,
                    event_id=model_invocation_event_id,
                )
                trace = read_capability_invocation_trace_for_causality(
                    events=session.events,
                    trace_event_id=capability_invocation_trace_event_id,
                )
                participants = causality_participants(model_invocation.event.id, trace.event.id)
                relation = session.relations.find_relation_by_type_and_participants(
                    relation_type=CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,
                    participants=participants,
                )
                created = relation is None
                if relation is None:
                    relation = registry_for(session).create_relation_in_current_transaction(
                        scope=scope,
                        relation_type=CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,
                        participants=participants,
                        actor_id=actor_id,
                    )
                require_relation_fact(
                    relation,
                    session.events.get_event(relation.source_event_id),
                    relation_type=CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,
                    participants=participants,
                )
            committed = True
    except TransactionOutcomeUnknownError:
        raise ConversationCommandError(
            "Causality change is unconfirmed; inspect before retrying."
        ) from None
    except PROVENANCE_READ_ERRORS:
        if committed:
            raise ConversationCommandError(
                "Causality change is unconfirmed; inspect before retrying."
            ) from None
        raise ConversationCommandError(
            "Model capability causality relation could not be recorded."
        ) from None

    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            session.history.require_current(history)
            actual = session.relations.get_relation(relation.id)
            if (
                actual != relation
                or session.events.get_event(model_invocation.event.id) != model_invocation.event
                or session.events.get_event(trace.event.id) != trace.event
            ):
                raise ConversationCommandError(
                    "Causality change is unconfirmed; inspect before retrying."
                )
            require_relation_fact(
                actual,
                session.events.get_event(actual.source_event_id),
                relation_type=CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,
                participants=participants,
            )
    except PROVENANCE_READ_ERRORS:
        raise ConversationCommandError(
            "Causality change is unconfirmed; inspect before retrying."
        ) from None
    return model_capability_request_result(
        app_home=app_home,
        command_origin=effective_command_origin,
        state="created" if created else "found",
        relation=relation,
        model_invocation=model_invocation,
        trace=trace,
    )


def causality_participants(model_id: str, trace_id: str) -> tuple[RelationParticipant, ...]:
    return (
        RelationParticipant("model_invocation_event", RelationTargetType.EVENT, model_id, 1),
        RelationParticipant("capability_invocation_event", RelationTargetType.EVENT, trace_id, 2),
    )


def read_completed_model_invocation_for_causality(
    *,
    events: ConversationEventStore,
    event_id: str,
) -> CompletedModelInvocationForCausality:
    try:
        result = events.get_event(event_id)
    except EventReadError, EventValidationError:
        raise ConversationCommandError("model invocation event could not be read.") from None

    if result is None:
        raise ConversationCommandError("model invocation event was not found.")
    if result.event_type != MODEL_INVOCATION_COMPLETED_EVENT_TYPE:
        raise ConversationCommandError("expected kernel.model.invocation.completed.")
    if result.source != MODEL_INVOCATION_EVENT_SOURCE:
        raise ConversationCommandError("model invocation event is invalid.")

    try:
        payload = parse_model_invocation_terminal_payload(result.payload)
    except ModelInvocationValidationError:
        raise ConversationCommandError("model invocation event is invalid.") from None
    if payload["terminal_state"] != "completed":
        raise ConversationCommandError("model invocation event is invalid.")

    return CompletedModelInvocationForCausality(event=result, payload=payload)


def read_capability_invocation_trace_for_causality(
    *,
    events: ConversationEventStore,
    trace_event_id: str,
) -> CapabilityTraceForCausality:
    try:
        result = events.get_event(trace_event_id)
    except EventReadError, EventValidationError:
        raise ConversationCommandError(
            "capability invocation trace event could not be read."
        ) from None

    if result is None:
        raise ConversationCommandError("capability invocation trace event was not found.")
    if result.event_type != CAPABILITY_INVOCATION_TRACED_EVENT_TYPE:
        raise ConversationCommandError("expected kernel.capability.invocation.traced.")
    if result.source != CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE:
        raise ConversationCommandError("capability invocation trace event is invalid.")

    try:
        payload = parse_capability_invocation_trace_payload(result.payload)
    except CapabilityInvocationTraceValidationError:
        raise ConversationCommandError("capability invocation trace event is invalid.") from None

    return CapabilityTraceForCausality(event=result, payload=payload)


def model_capability_request_result(
    *,
    app_home: Path,
    command_origin: str,
    state: str,
    relation: Relation,
    model_invocation: CompletedModelInvocationForCausality,
    trace: CapabilityTraceForCausality,
) -> ModelCapabilityRequestCausalityRecordResult:
    return ModelCapabilityRequestCausalityRecordResult(
        app_home=app_home,
        command_name=CONVERSATION_RECORD_MODEL_CAPABILITY_REQUEST_COMMAND,
        command_origin=command_origin,
        state=state,
        relation_id=relation.id,
        relation_type=relation.relation_type,
        relation_source_event_id=relation.source_event_id,
        relation_created_at=relation.created_at,
        model_invocation_event_id=model_invocation.event.id,
        model_invocation_event_type=model_invocation.event.event_type,
        model_invocation_id=model_invocation.payload["invocation_id"],
        selected_provider_id=model_invocation.payload["selected_provider_id"],
        selected_provider_plugin_id=model_invocation.payload["selected_provider_plugin_id"],
        selected_model_id=model_invocation.payload["selected_model_id"],
        capability_invocation_trace_event_id=trace.event.id,
        trace_event_type=trace.event.event_type,
        trace_invocation_id=trace.payload["invocation_id"],
        trace_invocation_state=trace.payload["invocation_state"],
        trace_capability_name=trace.payload["capability_name"],
        trace_selected_provider_id=trace.payload["selected_provider_id"],
        trace_selected_provider_plugin_id=trace.payload["selected_provider_plugin_id"],
    )


def inspect_model_invocation_capability_request_links(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    model_invocation_event_id: str,
) -> ModelInvocationCapabilityRequestLinksInspectResult:
    app_home = resolve_home(home)
    event_id = require_non_empty("model_invocation_event_id", model_invocation_event_id)
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            return model_invocation_capability_request_links_in_session(
                app_home=app_home, session=session, model_invocation_event_id=event_id
            )
    except PROVENANCE_READ_ERRORS:
        return ModelInvocationCapabilityRequestLinksInspectResult(
            app_home=app_home,
            database_error="Conversation storage is unavailable.",
            model_invocation_event_id=event_id,
            model_invocation_event=terminal_event_not_found(event_id),
            relation_count=0,
            relations=(),
        )


def model_invocation_capability_request_links_in_session(
    *,
    app_home: Path,
    session: ConversationStorageSession,
    model_invocation_event_id: str,
) -> ModelInvocationCapabilityRequestLinksInspectResult:
    event_id = model_invocation_event_id
    event = inspect_terminal_model_invocation_event(session.events, event_id=event_id)
    relations = session.relations.list_relations_for_target_by_types(
        target_type="event",
        target_id=event_id,
        relation_types=MODEL_CAPABILITY_REQUEST_CAUSALITY_RELATION_TYPES,
        limit=MAX_CONVERSATION_LIMIT,
    )
    results = []
    for relation in relations:
        require_relation_fact(
            relation,
            session.events.get_event(relation.source_event_id),
            relation_type=CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,
            participants=relation.participants,
        )
        results.append(
            model_invocation_anchor_capability_request_relation(
                relation,
                events=session.events,
                model_invocation_event=event,
                model_invocation_event_id=event_id,
            )
        )
    return ModelInvocationCapabilityRequestLinksInspectResult(
        app_home=app_home,
        database_error=None,
        model_invocation_event_id=event_id,
        model_invocation_event=event,
        relation_count=len(results),
        relations=tuple(results),
    )


def inspect_capability_invocation_model_request_links(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    capability_invocation_trace_event_id: str,
) -> CapabilityInvocationModelRequestLinksInspectResult:
    app_home = resolve_home(home)
    event_id = require_non_empty(
        "capability_invocation_trace_event_id", capability_invocation_trace_event_id
    )
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            return capability_invocation_model_request_links_in_session(
                app_home=app_home, session=session, capability_invocation_trace_event_id=event_id
            )
    except PROVENANCE_READ_ERRORS:
        return CapabilityInvocationModelRequestLinksInspectResult(
            app_home=app_home,
            database_error="Conversation storage is unavailable.",
            capability_invocation_trace_event_id=event_id,
            trace_event=capability_trace_event_not_found(event_id),
            relation_count=0,
            relations=(),
        )


def capability_invocation_model_request_links_in_session(
    *,
    app_home: Path,
    session: ConversationStorageSession,
    capability_invocation_trace_event_id: str,
) -> CapabilityInvocationModelRequestLinksInspectResult:
    event_id = capability_invocation_trace_event_id
    event = inspect_capability_invocation_trace_event(session.events, event_id=event_id)
    relations = session.relations.list_relations_for_target_by_types(
        target_type="event",
        target_id=event_id,
        relation_types=MODEL_CAPABILITY_REQUEST_CAUSALITY_RELATION_TYPES,
        limit=MAX_CONVERSATION_LIMIT,
    )
    results = []
    for relation in relations:
        require_relation_fact(
            relation,
            session.events.get_event(relation.source_event_id),
            relation_type=CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,
            participants=relation.participants,
        )
        results.append(
            capability_invocation_anchor_model_request_relation(
                relation,
                events=session.events,
                trace_event=event,
                trace_event_id=event_id,
            )
        )
    return CapabilityInvocationModelRequestLinksInspectResult(
        app_home=app_home,
        database_error=None,
        capability_invocation_trace_event_id=event_id,
        trace_event=event,
        relation_count=len(results),
        relations=tuple(results),
    )


def model_invocation_anchor_capability_request_relation(
    relation: Relation,
    *,
    events: ConversationEventStore,
    model_invocation_event: TerminalModelInvocationEventInspectResult,
    model_invocation_event_id: str,
) -> ModelCapabilityRequestCausalityRelationResult:
    model_shape = RelationParticipantShape(
        role="model_invocation_event",
        target_type=RelationTargetType.EVENT,
        target_id=model_invocation_event_id,
        position=1,
        missing_error="model invocation event participant missing",
    )
    trace_shape = RelationParticipantShape(
        role="capability_invocation_event",
        target_type=RelationTargetType.EVENT,
        target_id=None,
        position=2,
        missing_error="capability invocation event participant missing",
    )
    relation_error = relation_shape_error(relation, (model_shape, trace_shape))
    model_participant = participant_for_shape(relation, model_shape)
    trace_participant = participant_for_shape(relation, trace_shape)

    trace_event_id = (
        None
        if relation_error is not None or trace_participant is None
        else trace_participant.target_id
    )
    trace_event = (
        capability_trace_event_not_found("")
        if trace_event_id is None
        else inspect_capability_invocation_trace_event(events, event_id=trace_event_id)
    )
    relation_model_event = (
        terminal_event_not_found("") if model_participant is None else model_invocation_event
    )
    return ModelCapabilityRequestCausalityRelationResult(
        relation_id=relation.id,
        relation_type=relation.relation_type,
        source_event_id=relation.source_event_id,
        created_at=relation.created_at,
        model_invocation_event_id=(
            model_invocation_event_id if model_participant is not None else None
        ),
        capability_invocation_trace_event_id=trace_event_id,
        relation_error=relation_error,
        model_invocation_event=relation_model_event,
        trace_event=trace_event,
    )


def capability_invocation_anchor_model_request_relation(
    relation: Relation,
    *,
    events: ConversationEventStore,
    trace_event: CapabilityInvocationTraceInspectResult,
    trace_event_id: str,
) -> ModelCapabilityRequestCausalityRelationResult:
    model_shape = RelationParticipantShape(
        role="model_invocation_event",
        target_type=RelationTargetType.EVENT,
        target_id=None,
        position=1,
        missing_error="model invocation event participant missing",
    )
    trace_shape = RelationParticipantShape(
        role="capability_invocation_event",
        target_type=RelationTargetType.EVENT,
        target_id=trace_event_id,
        position=2,
        missing_error="capability invocation event participant missing",
    )
    relation_error = relation_shape_error(relation, (model_shape, trace_shape))
    trace_participant = participant_for_shape(relation, trace_shape)
    model_participant = participant_for_shape(relation, model_shape)

    model_invocation_event_id = (
        None
        if relation_error is not None or model_participant is None
        else model_participant.target_id
    )
    model_invocation_event = (
        terminal_event_not_found("")
        if model_invocation_event_id is None
        else inspect_terminal_model_invocation_event(events, event_id=model_invocation_event_id)
    )
    relation_trace_event = (
        capability_trace_event_not_found("") if trace_participant is None else trace_event
    )
    return ModelCapabilityRequestCausalityRelationResult(
        relation_id=relation.id,
        relation_type=relation.relation_type,
        source_event_id=relation.source_event_id,
        created_at=relation.created_at,
        model_invocation_event_id=model_invocation_event_id,
        capability_invocation_trace_event_id=(
            trace_event_id if trace_participant is not None else None
        ),
        relation_error=relation_error,
        model_invocation_event=model_invocation_event,
        trace_event=relation_trace_event,
    )
