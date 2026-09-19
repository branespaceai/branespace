from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.events.store import (
    EventReadError,
    EventReadResult,
    read_event_result_by_id,
    read_event_results_by_types_after,
)
from branespace.data_layer.sqlite.substrate.relations.store import (
    RelationReadError,
    RelationReadResult,
    read_relation_results_for_target_by_types,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    CapabilityInvocationTraceValidationError,
    parse_capability_invocation_trace_payload,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_delegation import (
    MODEL_INFERENCE_DELEGATION_EVENT_SOURCE,
    MODEL_INFERENCE_DELEGATION_INTENT_EVENT_TYPE,
    ModelInferenceDelegationValidationError,
    parse_model_inference_delegation_intent_payload,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    ModelInvocationValidationError,
    parse_model_invocation_terminal_payload,
)
from branespace.kernel.domain.substrate.branes import (
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.events import require_non_empty

from .contracts import CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE
from .dtos import (
    CapabilityInvocationTraceInspectResult,
    DelegatedModelInferenceRelationInspectResult,
    DelegatedModelInferenceTraceParentLinksInspectResult,
    ModelInferenceDelegationIntentInspectResult,
    ModelInvocationDelegatedModelInferenceLinksInspectResult,
    TerminalModelInvocationEventInspectResult,
)

_MODEL_INVOCATION_TERMINAL_EVENT_TYPES = (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
)
_DELEGATED_MODEL_INFERENCE_RELATION_TYPES = (
    CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE,
)
_DELEGATED_MODEL_INFERENCE_RELATION_LIMIT = 100
_CHILD_TRACE_STATES_REQUIRING_INVOCATION_ID = frozenset(
    {"provider_failed", "response_invalid", "succeeded"}
)
_DELEGATION_INTENT_EVENT_ROLE = "delegation_intent_event"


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
    path: Path,
    *,
    invocation_id: str,
    after_sequence: int,
) -> ModelInvocationTerminalEventResult | None:
    normalized_invocation_id = require_non_empty("invocation_id", invocation_id)
    latest: ModelInvocationTerminalEventResult | None = None
    results = read_event_results_by_types_after(
        path,
        event_types=_MODEL_INVOCATION_TERMINAL_EVENT_TYPES,
        after_sequence=after_sequence,
        limit=50,
    )
    for result in results:
        event = result.event
        if event is None:
            continue
        if event.source != MODEL_INVOCATION_EVENT_SOURCE:
            continue
        try:
            payload = parse_model_invocation_terminal_payload(event.payload)
        except ModelInvocationValidationError:
            continue
        if payload["invocation_id"] != normalized_invocation_id:
            continue
        latest = ModelInvocationTerminalEventResult(
            sequence=result.sequence,
            event_id=result.event_id,
            event_type=result.event_type,
            terminal_state=payload["terminal_state"],
            provider_failure_code=payload["provider_error_reason"],
        )
    return latest


def inspect_model_invocation_delegated_model_inference_links(
    *,
    home: Path | None,
    model_invocation_event_id: str,
) -> ModelInvocationDelegatedModelInferenceLinksInspectResult:
    app_home = resolve_home(home)
    normalized_event_id = require_non_empty("model_invocation_event_id", model_invocation_event_id)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return ModelInvocationDelegatedModelInferenceLinksInspectResult(
            app_home=app_home,
            database_error="database missing",
            model_invocation_event_id=normalized_event_id,
            model_invocation_event=terminal_event_not_found(normalized_event_id),
            relation_count=0,
            relations=(),
        )
    parent_event = inspect_terminal_model_invocation_event(
        db_path,
        event_id=normalized_event_id,
    )
    try:
        relation_results = read_relation_results_for_target_by_types(
            db_path,
            target_type=RelationTargetType.EVENT.value,
            target_id=normalized_event_id,
            relation_types=_DELEGATED_MODEL_INFERENCE_RELATION_TYPES,
            limit=_DELEGATED_MODEL_INFERENCE_RELATION_LIMIT,
        )
    except RelationReadError as exc:
        return ModelInvocationDelegatedModelInferenceLinksInspectResult(
            app_home=app_home,
            database_error=str(exc),
            model_invocation_event_id=normalized_event_id,
            model_invocation_event=parent_event,
            relation_count=0,
            relations=(),
        )

    relations = tuple(
        parent_anchor_delegated_model_inference_relation_result(
            result,
            db_path=db_path,
            parent_event=parent_event,
            parent_event_id=normalized_event_id,
        )
        for result in relation_results
    )
    return ModelInvocationDelegatedModelInferenceLinksInspectResult(
        app_home=app_home,
        database_error=None,
        model_invocation_event_id=normalized_event_id,
        model_invocation_event=parent_event,
        relation_count=len(relations),
        relations=relations,
    )


def inspect_delegated_model_inference_trace_parent_links(
    *,
    home: Path | None,
    trace_event_id: str,
) -> DelegatedModelInferenceTraceParentLinksInspectResult:
    app_home = resolve_home(home)
    normalized_event_id = require_non_empty("trace_event_id", trace_event_id)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return DelegatedModelInferenceTraceParentLinksInspectResult(
            app_home=app_home,
            database_error="database missing",
            trace_event_id=normalized_event_id,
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
            relation_types=_DELEGATED_MODEL_INFERENCE_RELATION_TYPES,
            limit=_DELEGATED_MODEL_INFERENCE_RELATION_LIMIT,
        )
    except RelationReadError as exc:
        return DelegatedModelInferenceTraceParentLinksInspectResult(
            app_home=app_home,
            database_error=str(exc),
            trace_event_id=normalized_event_id,
            trace_event=trace_event,
            relation_count=0,
            relations=(),
        )

    relations = tuple(
        child_anchor_delegated_model_inference_relation_result(
            result,
            db_path=db_path,
            trace_event=trace_event,
            trace_event_id=normalized_event_id,
        )
        for result in relation_results
    )
    return DelegatedModelInferenceTraceParentLinksInspectResult(
        app_home=app_home,
        database_error=None,
        trace_event_id=normalized_event_id,
        trace_event=trace_event,
        relation_count=len(relations),
        relations=relations,
    )


def parent_anchor_delegated_model_inference_relation_result(
    result: RelationReadResult,
    *,
    db_path: Path,
    parent_event: TerminalModelInvocationEventInspectResult,
    parent_event_id: str,
) -> DelegatedModelInferenceRelationInspectResult:
    if result.relation is None:
        return invalid_parent_anchor_delegated_model_inference_relation(
            result,
            parent_event=parent_event,
            parent_event_id=parent_event_id,
        )
    return parent_anchor_delegated_model_inference_relation(
        result.relation,
        db_path=db_path,
        parent_event=parent_event,
        parent_event_id=parent_event_id,
    )


def parent_anchor_delegated_model_inference_relation(
    relation: Relation,
    *,
    db_path: Path,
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

    child_trace_event_id = None if child_participant is None else child_participant.target_id
    intent_event_id = None if intent_participant is None else intent_participant.target_id
    child_trace_event = (
        capability_trace_event_not_found("")
        if child_trace_event_id is None
        else inspect_capability_invocation_trace_event(db_path, event_id=child_trace_event_id)
    )
    intent_event = (
        delegation_intent_event_not_found("")
        if intent_event_id is None
        else inspect_delegation_intent_event(db_path, event_id=intent_event_id)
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


def child_anchor_delegated_model_inference_relation_result(
    result: RelationReadResult,
    *,
    db_path: Path,
    trace_event: CapabilityInvocationTraceInspectResult,
    trace_event_id: str,
) -> DelegatedModelInferenceRelationInspectResult:
    if result.relation is None:
        return invalid_child_anchor_delegated_model_inference_relation(
            result,
            trace_event=trace_event,
            trace_event_id=trace_event_id,
        )
    return child_anchor_delegated_model_inference_relation(
        result.relation,
        db_path=db_path,
        trace_event=trace_event,
        trace_event_id=trace_event_id,
    )


def child_anchor_delegated_model_inference_relation(
    relation: Relation,
    *,
    db_path: Path,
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

    parent_event_id = None if parent_participant is None else parent_participant.target_id
    intent_event_id = None if intent_participant is None else intent_participant.target_id
    parent_event = (
        terminal_event_not_found("")
        if parent_event_id is None
        else inspect_terminal_model_invocation_event(db_path, event_id=parent_event_id)
    )
    relation_trace_event = (
        trace_event if child_participant is not None else capability_trace_event_not_found("")
    )
    intent_event = (
        delegation_intent_event_not_found("")
        if intent_event_id is None
        else inspect_delegation_intent_event(db_path, event_id=intent_event_id)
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


def invalid_parent_anchor_delegated_model_inference_relation(
    result: RelationReadResult,
    *,
    parent_event: TerminalModelInvocationEventInspectResult,
    parent_event_id: str,
) -> DelegatedModelInferenceRelationInspectResult:
    return DelegatedModelInferenceRelationInspectResult(
        relation_id=result.relation_id,
        relation_type=result.relation_type,
        source_event_id=result.source_event_id,
        created_at=result.created_at,
        parent_model_invocation_event_id=parent_event_id,
        child_model_inference_trace_event_id=None,
        delegation_intent_event_id=None,
        relation_error=result.error or "relation invalid",
        parent_model_invocation_event=parent_event,
        child_trace_event=capability_trace_event_not_found(""),
        delegation_intent_event=delegation_intent_event_not_found(""),
    )


def invalid_child_anchor_delegated_model_inference_relation(
    result: RelationReadResult,
    *,
    trace_event: CapabilityInvocationTraceInspectResult,
    trace_event_id: str,
) -> DelegatedModelInferenceRelationInspectResult:
    return DelegatedModelInferenceRelationInspectResult(
        relation_id=result.relation_id,
        relation_type=result.relation_type,
        source_event_id=result.source_event_id,
        created_at=result.created_at,
        parent_model_invocation_event_id=None,
        child_model_inference_trace_event_id=trace_event_id,
        delegation_intent_event_id=None,
        relation_error=result.error or "relation invalid",
        parent_model_invocation_event=terminal_event_not_found(""),
        child_trace_event=trace_event,
        delegation_intent_event=delegation_intent_event_not_found(""),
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


def inspect_capability_invocation_trace_event(
    db_path: Path,
    *,
    event_id: str,
) -> CapabilityInvocationTraceInspectResult:
    try:
        result = read_event_result_by_id(db_path, event_id=event_id)
    except EventReadError:
        return capability_trace_event_error(
            event_id=event_id,
            found=False,
            event_error="trace event unavailable",
        )
    if result is None:
        return capability_trace_event_not_found(event_id)
    return capability_trace_event_from_read_result(result)


def inspect_delegation_intent_event(
    db_path: Path,
    *,
    event_id: str,
) -> ModelInferenceDelegationIntentInspectResult:
    try:
        result = read_event_result_by_id(db_path, event_id=event_id)
    except EventReadError:
        return delegation_intent_event_error(
            event_id=event_id,
            found=False,
            event_error="delegation intent event unavailable",
        )
    if result is None:
        return delegation_intent_event_not_found(event_id)
    return delegation_intent_event_from_read_result(result)


def inspect_terminal_model_invocation_event(
    db_path: Path,
    *,
    event_id: str,
) -> TerminalModelInvocationEventInspectResult:
    try:
        result = read_event_result_by_id(db_path, event_id=event_id)
    except EventReadError:
        return terminal_event_error(
            event_id=event_id,
            found=False,
            event_error="terminal event unavailable",
        )
    if result is None:
        return terminal_event_not_found(event_id)
    return terminal_event_from_read_result(result)


def delegation_intent_event_from_read_result(
    result: EventReadResult,
) -> ModelInferenceDelegationIntentInspectResult:
    event = result.event
    if event is None:
        return delegation_intent_event_error(
            event_id=result.event_id,
            found=True,
            event_type=result.event_type,
            sequence=result.sequence,
            created_at=result.created_at,
            event_error="delegation intent event invalid",
        )
    if event.event_type != MODEL_INFERENCE_DELEGATION_INTENT_EVENT_TYPE:
        return delegation_intent_event_error(
            event_id=event.id,
            found=True,
            event_type=event.event_type,
            sequence=event.sequence,
            created_at=event.created_at,
            actor_id=event.actor_id,
            event_error="delegation intent event type unsupported",
        )
    if event.source != MODEL_INFERENCE_DELEGATION_EVENT_SOURCE:
        return delegation_intent_event_error(
            event_id=event.id,
            found=True,
            event_type=event.event_type,
            sequence=event.sequence,
            created_at=event.created_at,
            actor_id=event.actor_id,
            event_error="delegation intent event source unsupported",
        )
    try:
        payload = parse_model_inference_delegation_intent_payload(event.payload)
    except ModelInferenceDelegationValidationError:
        return delegation_intent_event_error(
            event_id=event.id,
            found=True,
            event_type=event.event_type,
            sequence=event.sequence,
            created_at=event.created_at,
            actor_id=event.actor_id,
            event_error="delegation intent event payload invalid",
        )

    return ModelInferenceDelegationIntentInspectResult(
        event_id=event.id,
        found=True,
        event_type=event.event_type,
        sequence=event.sequence,
        created_at=event.created_at,
        actor_id=event.actor_id,
        parent_invocation_id=text_or_none(payload["parent_invocation_id"]),
        original_caller_plugin_id=text_or_none(payload["original_caller_plugin_id"]),
        delegator_plugin_id=text_or_none(payload["delegator_plugin_id"]),
        capability_name=text_or_none(payload["capability_name"]),
        primary_provider_id=text_or_none(payload["primary_provider_id"]),
        primary_provider_plugin_id=text_or_none(payload["primary_provider_plugin_id"]),
        downstream_provider_id=text_or_none(payload["downstream_provider_id"]),
        downstream_provider_plugin_id=text_or_none(payload["downstream_provider_plugin_id"]),
        selected_model_id=text_or_none(payload["selected_model_id"]),
        execution_profile=text_or_none(payload["execution_profile"]),
        binding_digest=text_or_none(payload["binding_digest"]),
        payload_persisted=bool_or_none(payload["payload_persisted"]),
        response_data_persisted=bool_or_none(payload["response_data_persisted"]),
        event_error=None,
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
    if event.event_type not in _MODEL_INVOCATION_TERMINAL_EVENT_TYPES:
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
        invocation_id=text_or_none(payload["invocation_id"]),
    )


def capability_trace_event_not_found(event_id: str) -> CapabilityInvocationTraceInspectResult:
    return capability_trace_event_error(
        event_id=event_id,
        found=False,
        event_error="trace event not found",
    )


def terminal_event_not_found(event_id: str) -> TerminalModelInvocationEventInspectResult:
    return terminal_event_error(
        event_id=event_id,
        found=False,
        event_error="terminal event not found",
    )


def delegation_intent_event_not_found(
    event_id: str,
) -> ModelInferenceDelegationIntentInspectResult:
    return delegation_intent_event_error(
        event_id=event_id,
        found=False,
        event_error="delegation intent event not found",
    )


def delegation_intent_event_error(
    *,
    event_id: str,
    found: bool,
    event_error: str,
    event_type: str | None = None,
    sequence: int | None = None,
    created_at: str | None = None,
    actor_id: str | None = None,
) -> ModelInferenceDelegationIntentInspectResult:
    return ModelInferenceDelegationIntentInspectResult(
        event_id=event_id,
        found=found,
        event_type=event_type,
        sequence=sequence,
        created_at=created_at,
        actor_id=actor_id,
        parent_invocation_id=None,
        original_caller_plugin_id=None,
        delegator_plugin_id=None,
        capability_name=None,
        primary_provider_id=None,
        primary_provider_plugin_id=None,
        downstream_provider_id=None,
        downstream_provider_plugin_id=None,
        selected_model_id=None,
        execution_profile=None,
        binding_digest=None,
        payload_persisted=None,
        response_data_persisted=None,
        event_error=event_error,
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


def text_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def bool_or_none(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None
