from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import (
    EventReadError,
    SQLiteEventStore,
    read_event_result_by_id,
)
from branespace.data_layer.sqlite.substrate.relations.store import (
    RelationReadError,
    RelationReadResult,
    SQLiteRelationStore,
    read_relation_results_for_target_by_types,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import (
    SQLiteUnitOfWork,
    TransactionError,
)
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
    BraneValidationError,
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.events import (
    Event,
    EventValidationError,
    require_non_empty,
)
from branespace.kernel.services.branes.service import BraneRegistryService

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
    _require_initialized_database,
    require_conversation_command_allowed,
)
from ..messages.queries import MAX_CONVERSATION_LIMIT
from .capability_result_provenance_queries import (
    capability_trace_event_not_found,
    inspect_capability_invocation_trace_event,
)
from .model_provenance_queries import (
    inspect_terminal_model_invocation_event,
    terminal_event_not_found,
)
from .relation_shapes import (
    RelationParticipantShape,
    participant_for_shape,
    relation_shape_error,
)

MODEL_CAPABILITY_REQUEST_CAUSALITY_RELATION_TYPES = (
    CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,
)

CAUSALITY_OPERATION_ERRORS = (
    BraneValidationError,
    EventValidationError,
    TransactionError,
    *DATABASE_OPERATION_ERRORS,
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
    source_roots = tuple(plugin_source_roots)

    _require_initialized_database(app_home)
    _require_core_conversations_source_contract(
        source_roots,
        extra_required_relation_types=(
            CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,
        ),
    )
    model_invocation = read_completed_model_invocation_for_causality(
        app_home=app_home,
        event_id=model_invocation_event_id,
    )
    trace = read_capability_invocation_trace_for_causality(
        app_home=app_home,
        trace_event_id=capability_invocation_trace_event_id,
    )

    existing_relation = find_existing_model_capability_request_relation(
        app_home=app_home,
        model_invocation_event_id=model_invocation.event.id,
        capability_invocation_trace_event_id=trace.event.id,
    )
    if existing_relation is not None:
        return model_capability_request_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            state="found",
            relation=existing_relation,
            model_invocation=model_invocation,
            trace=trace,
        )

    relation, created = create_model_capability_request_relation(
        app_home=app_home,
        model_invocation_event_id=model_invocation.event.id,
        capability_invocation_trace_event_id=trace.event.id,
        actor_id=actor_id,
    )
    return model_capability_request_result(
        app_home=app_home,
        command_origin=effective_command_origin,
        state="created" if created else "found",
        relation=relation,
        model_invocation=model_invocation,
        trace=trace,
    )


def read_completed_model_invocation_for_causality(
    *,
    app_home: Path,
    event_id: str,
) -> CompletedModelInvocationForCausality:
    try:
        result = read_event_result_by_id(database_path(app_home), event_id=event_id)
    except EventReadError, EventValidationError:
        raise ConversationCommandError("model invocation event could not be read.") from None

    if result is None:
        raise ConversationCommandError("model invocation event was not found.")
    if result.event is None:
        raise ConversationCommandError("model invocation event is invalid.")
    if result.event.event_type != MODEL_INVOCATION_COMPLETED_EVENT_TYPE:
        raise ConversationCommandError("expected kernel.model.invocation.completed.")
    if result.event.source != MODEL_INVOCATION_EVENT_SOURCE:
        raise ConversationCommandError("model invocation event is invalid.")

    try:
        payload = parse_model_invocation_terminal_payload(result.event.payload)
    except ModelInvocationValidationError:
        raise ConversationCommandError("model invocation event is invalid.") from None
    if payload["terminal_state"] != "completed":
        raise ConversationCommandError("model invocation event is invalid.")

    return CompletedModelInvocationForCausality(event=result.event, payload=payload)


def read_capability_invocation_trace_for_causality(
    *,
    app_home: Path,
    trace_event_id: str,
) -> CapabilityTraceForCausality:
    try:
        result = read_event_result_by_id(database_path(app_home), event_id=trace_event_id)
    except EventReadError, EventValidationError:
        raise ConversationCommandError(
            "capability invocation trace event could not be read."
        ) from None

    if result is None:
        raise ConversationCommandError("capability invocation trace event was not found.")
    if result.event is None:
        raise ConversationCommandError("capability invocation trace event is invalid.")
    if result.event.event_type != CAPABILITY_INVOCATION_TRACED_EVENT_TYPE:
        raise ConversationCommandError("expected kernel.capability.invocation.traced.")
    if result.event.source != CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE:
        raise ConversationCommandError("capability invocation trace event is invalid.")

    try:
        payload = parse_capability_invocation_trace_payload(result.event.payload)
    except CapabilityInvocationTraceValidationError:
        raise ConversationCommandError("capability invocation trace event is invalid.") from None

    return CapabilityTraceForCausality(event=result.event, payload=payload)


def find_existing_model_capability_request_relation(
    *,
    app_home: Path,
    model_invocation_event_id: str,
    capability_invocation_trace_event_id: str,
) -> Relation | None:
    try:
        relation_results = read_relation_results_for_target_by_types(
            database_path(app_home),
            target_type=RelationTargetType.EVENT.value,
            target_id=model_invocation_event_id,
            relation_types=(CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,),
            limit=MAX_CONVERSATION_LIMIT,
        )
    except RelationReadError:
        raise ConversationCommandError(
            "model capability causality relation could not be read."
        ) from None

    for result in relation_results:
        relation = result.relation
        if relation is not None and relation_participants_match_causality(
            relation,
            model_invocation_event_id=model_invocation_event_id,
            capability_invocation_trace_event_id=capability_invocation_trace_event_id,
        ):
            return relation
    return None


def relation_participants_match_causality(
    relation: Relation,
    *,
    model_invocation_event_id: str,
    capability_invocation_trace_event_id: str,
) -> bool:
    return relation.participants == (
        RelationParticipant(
            role="model_invocation_event",
            target_type=RelationTargetType.EVENT,
            target_id=model_invocation_event_id,
            position=1,
        ),
        RelationParticipant(
            role="capability_invocation_event",
            target_type=RelationTargetType.EVENT,
            target_id=capability_invocation_trace_event_id,
            position=2,
        ),
    )


def create_model_capability_request_relation(
    *,
    app_home: Path,
    model_invocation_event_id: str,
    capability_invocation_trace_event_id: str,
    actor_id: str | None,
) -> tuple[Relation, bool]:
    try:
        with closing(connect_database(database_path(app_home))) as connection:
            relation_store = SQLiteRelationStore(connection)
            transactions = SQLiteUnitOfWork(connection)
            registry = BraneRegistryService(
                branes=SQLiteBraneStore(connection),
                relations=relation_store,
                events=SQLiteEventStore(connection),
                transactions=transactions,
            )
            with transactions.transaction() as scope:
                existing_relation = find_existing_model_capability_request_relation_in_connection(
                    relation_store,
                    model_invocation_event_id=model_invocation_event_id,
                    capability_invocation_trace_event_id=capability_invocation_trace_event_id,
                )
                if existing_relation is not None:
                    return existing_relation, False
                relation = registry.create_relation_in_current_transaction(
                    scope=scope,
                    relation_type=(
                        CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE
                    ),
                    participants=(
                        RelationParticipant(
                            role="model_invocation_event",
                            target_type=RelationTargetType.EVENT,
                            target_id=model_invocation_event_id,
                            position=1,
                        ),
                        RelationParticipant(
                            role="capability_invocation_event",
                            target_type=RelationTargetType.EVENT,
                            target_id=capability_invocation_trace_event_id,
                            position=2,
                        ),
                    ),
                    actor_id=actor_id,
                )
    except CAUSALITY_OPERATION_ERRORS:
        raise ConversationCommandError(
            "model capability causality relation could not be recorded."
        ) from None

    return relation, True


def find_existing_model_capability_request_relation_in_connection(
    relation_store: SQLiteRelationStore,
    *,
    model_invocation_event_id: str,
    capability_invocation_trace_event_id: str,
) -> Relation | None:
    relations = relation_store.list_relations_for_target_by_types(
        target_type=RelationTargetType.EVENT.value,
        target_id=model_invocation_event_id,
        relation_types=(CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,),
        limit=MAX_CONVERSATION_LIMIT,
    )
    for relation in relations:
        if relation_participants_match_causality(
            relation,
            model_invocation_event_id=model_invocation_event_id,
            capability_invocation_trace_event_id=capability_invocation_trace_event_id,
        ):
            return relation
    return None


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
    model_invocation_event_id: str,
) -> ModelInvocationCapabilityRequestLinksInspectResult:
    app_home = resolve_home(home)
    normalized_event_id = require_non_empty(
        "model_invocation_event_id",
        model_invocation_event_id,
    )
    db_path = database_path(app_home)
    if not db_path.is_file():
        return ModelInvocationCapabilityRequestLinksInspectResult(
            app_home=app_home,
            database_error="database missing",
            model_invocation_event_id=normalized_event_id,
            model_invocation_event=terminal_event_not_found(normalized_event_id),
            relation_count=0,
            relations=(),
        )

    model_invocation_event = inspect_terminal_model_invocation_event(
        db_path,
        event_id=normalized_event_id,
    )
    try:
        relation_results = read_relation_results_for_target_by_types(
            db_path,
            target_type=RelationTargetType.EVENT.value,
            target_id=normalized_event_id,
            relation_types=MODEL_CAPABILITY_REQUEST_CAUSALITY_RELATION_TYPES,
            limit=MAX_CONVERSATION_LIMIT,
        )
    except RelationReadError as exc:
        return ModelInvocationCapabilityRequestLinksInspectResult(
            app_home=app_home,
            database_error=str(exc),
            model_invocation_event_id=normalized_event_id,
            model_invocation_event=model_invocation_event,
            relation_count=0,
            relations=(),
        )

    causality_relations = tuple(
        model_invocation_anchor_capability_request_relation_result(
            result,
            db_path=db_path,
            model_invocation_event=model_invocation_event,
            model_invocation_event_id=normalized_event_id,
        )
        for result in relation_results
    )
    return ModelInvocationCapabilityRequestLinksInspectResult(
        app_home=app_home,
        database_error=None,
        model_invocation_event_id=normalized_event_id,
        model_invocation_event=model_invocation_event,
        relation_count=len(causality_relations),
        relations=causality_relations,
    )


def inspect_capability_invocation_model_request_links(
    *,
    home: Path | None,
    capability_invocation_trace_event_id: str,
) -> CapabilityInvocationModelRequestLinksInspectResult:
    app_home = resolve_home(home)
    normalized_event_id = require_non_empty(
        "capability_invocation_trace_event_id",
        capability_invocation_trace_event_id,
    )
    db_path = database_path(app_home)
    if not db_path.is_file():
        return CapabilityInvocationModelRequestLinksInspectResult(
            app_home=app_home,
            database_error="database missing",
            capability_invocation_trace_event_id=normalized_event_id,
            trace_event=capability_trace_event_not_found(normalized_event_id),
            relation_count=0,
            relations=(),
        )

    trace_event = inspect_capability_invocation_trace_event(
        db_path,
        event_id=normalized_event_id,
    )
    try:
        relation_results = read_relation_results_for_target_by_types(
            db_path,
            target_type=RelationTargetType.EVENT.value,
            target_id=normalized_event_id,
            relation_types=MODEL_CAPABILITY_REQUEST_CAUSALITY_RELATION_TYPES,
            limit=MAX_CONVERSATION_LIMIT,
        )
    except RelationReadError as exc:
        return CapabilityInvocationModelRequestLinksInspectResult(
            app_home=app_home,
            database_error=str(exc),
            capability_invocation_trace_event_id=normalized_event_id,
            trace_event=trace_event,
            relation_count=0,
            relations=(),
        )

    causality_relations = tuple(
        capability_invocation_anchor_model_request_relation_result(
            result,
            db_path=db_path,
            trace_event=trace_event,
            trace_event_id=normalized_event_id,
        )
        for result in relation_results
    )
    return CapabilityInvocationModelRequestLinksInspectResult(
        app_home=app_home,
        database_error=None,
        capability_invocation_trace_event_id=normalized_event_id,
        trace_event=trace_event,
        relation_count=len(causality_relations),
        relations=causality_relations,
    )


def model_invocation_anchor_capability_request_relation_result(
    result: RelationReadResult,
    *,
    db_path: Path,
    model_invocation_event: TerminalModelInvocationEventInspectResult,
    model_invocation_event_id: str,
) -> ModelCapabilityRequestCausalityRelationResult:
    if result.relation is None:
        return invalid_model_invocation_anchor_capability_request_relation(
            result,
            model_invocation_event=model_invocation_event,
            model_invocation_event_id=model_invocation_event_id,
        )
    return model_invocation_anchor_capability_request_relation(
        result.relation,
        db_path=db_path,
        model_invocation_event=model_invocation_event,
        model_invocation_event_id=model_invocation_event_id,
    )


def model_invocation_anchor_capability_request_relation(
    relation: Relation,
    *,
    db_path: Path,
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

    trace_event_id = None if trace_participant is None else trace_participant.target_id
    trace_event = (
        capability_trace_event_not_found("")
        if trace_event_id is None
        else inspect_capability_invocation_trace_event(db_path, event_id=trace_event_id)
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


def capability_invocation_anchor_model_request_relation_result(
    result: RelationReadResult,
    *,
    db_path: Path,
    trace_event: CapabilityInvocationTraceInspectResult,
    trace_event_id: str,
) -> ModelCapabilityRequestCausalityRelationResult:
    if result.relation is None:
        return invalid_capability_invocation_anchor_model_request_relation(
            result,
            trace_event=trace_event,
            trace_event_id=trace_event_id,
        )
    return capability_invocation_anchor_model_request_relation(
        result.relation,
        db_path=db_path,
        trace_event=trace_event,
        trace_event_id=trace_event_id,
    )


def capability_invocation_anchor_model_request_relation(
    relation: Relation,
    *,
    db_path: Path,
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

    model_invocation_event_id = None if model_participant is None else model_participant.target_id
    model_invocation_event = (
        terminal_event_not_found("")
        if model_invocation_event_id is None
        else inspect_terminal_model_invocation_event(db_path, event_id=model_invocation_event_id)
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


def invalid_model_invocation_anchor_capability_request_relation(
    result: RelationReadResult,
    *,
    model_invocation_event: TerminalModelInvocationEventInspectResult,
    model_invocation_event_id: str,
) -> ModelCapabilityRequestCausalityRelationResult:
    return ModelCapabilityRequestCausalityRelationResult(
        relation_id=result.relation_id,
        relation_type=result.relation_type,
        source_event_id=result.source_event_id,
        created_at=result.created_at,
        model_invocation_event_id=model_invocation_event_id,
        capability_invocation_trace_event_id=None,
        relation_error=result.error or "relation invalid",
        model_invocation_event=model_invocation_event,
        trace_event=capability_trace_event_not_found(""),
    )


def invalid_capability_invocation_anchor_model_request_relation(
    result: RelationReadResult,
    *,
    trace_event: CapabilityInvocationTraceInspectResult,
    trace_event_id: str,
) -> ModelCapabilityRequestCausalityRelationResult:
    return ModelCapabilityRequestCausalityRelationResult(
        relation_id=result.relation_id,
        relation_type=result.relation_type,
        source_event_id=result.source_event_id,
        created_at=result.created_at,
        model_invocation_event_id=None,
        capability_invocation_trace_event_id=trace_event_id,
        relation_error=result.error or "relation invalid",
        model_invocation_event=terminal_event_not_found(""),
        trace_event=trace_event,
    )
