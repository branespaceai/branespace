from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import (
    EventReadError,
    SQLiteEventStore,
    read_event_result_by_id,
)
from branespace.data_layer.sqlite.relations.store import (
    RelationReadError,
    SQLiteRelationStore,
    read_relation_results_for_target_by_types,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import (
    SQLiteUnitOfWork,
    TransactionError,
)
from branespace.kernel.domain.branes import (
    BraneValidationError,
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    CapabilityInvocationTraceValidationError,
    parse_capability_invocation_trace_payload,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.events import Event, EventValidationError
from branespace.kernel.domain.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    ModelInvocationValidationError,
    parse_model_invocation_terminal_payload,
)
from branespace.kernel.services.branes.service import BraneRegistryService

from .commands import (
    CONVERSATION_RECORD_MODEL_CAPABILITY_REQUEST_COMMAND,
    ConversationCommandError,
    _require_core_conversations_source_contract,
    _require_initialized_database,
    require_conversation_command_allowed,
)
from .contracts import CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE
from .dtos import ModelCapabilityRequestCausalityRecordResult
from .queries import MAX_CONVERSATION_LIMIT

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
    require_conversation_command_allowed(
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
            command_origin=command_origin,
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
        command_origin=command_origin,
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
            registry = BraneRegistryService(
                branes=SQLiteBraneStore(connection),
                relations=relation_store,
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            )
            with SQLiteUnitOfWork(connection).transaction():
                existing_relation = find_existing_model_capability_request_relation_in_connection(
                    relation_store,
                    model_invocation_event_id=model_invocation_event_id,
                    capability_invocation_trace_event_id=capability_invocation_trace_event_id,
                )
                if existing_relation is not None:
                    return existing_relation, False
                relation = registry.create_relation_in_current_transaction(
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
    command_origin: str | None,
    state: str,
    relation: Relation,
    model_invocation: CompletedModelInvocationForCausality,
    trace: CapabilityTraceForCausality,
) -> ModelCapabilityRequestCausalityRecordResult:
    return ModelCapabilityRequestCausalityRecordResult(
        app_home=app_home,
        command_name=CONVERSATION_RECORD_MODEL_CAPABILITY_REQUEST_COMMAND,
        command_origin=command_origin if command_origin is not None else LOCAL_CLI_COMMAND_ORIGIN,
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
