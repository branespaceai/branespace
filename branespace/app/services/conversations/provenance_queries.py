from __future__ import annotations

from pathlib import Path
from typing import Any

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.branes.store import BraneReadError, read_brane
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.events.store import (
    EventReadError,
    EventReadResult,
    read_event_result_by_id,
)
from branespace.data_layer.sqlite.relations.store import (
    RelationReadError,
    RelationReadResult,
    read_relation_results_for_target_by_types,
)
from branespace.kernel.domain.branes import Brane, Relation, RelationTargetType
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    CapabilityInvocationTraceValidationError,
    parse_capability_invocation_trace_payload,
)
from branespace.kernel.domain.events import require_non_empty
from branespace.kernel.domain.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    ModelInvocationValidationError,
    parse_model_invocation_terminal_payload,
)

from .contracts import (
    CORE_MESSAGE_BRANE_TYPE,
    CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
    CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
    CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,
)
from .dtos import (
    CapabilityInvocationMessageLinksInspectResult,
    CapabilityInvocationModelRequestLinksInspectResult,
    CapabilityInvocationTraceInspectResult,
    MessageCapabilityResultProvenanceInspectResult,
    MessageCapabilityResultProvenanceRelationResult,
    MessageModelProvenanceInspectResult,
    MessageModelProvenanceRelationResult,
    ModelCapabilityRequestCausalityRelationResult,
    ModelInvocationCapabilityRequestLinksInspectResult,
    ModelInvocationMessageLinksInspectResult,
    TerminalModelInvocationEventInspectResult,
)
from .queries import MAX_CONVERSATION_LIMIT
from .relation_shapes import (
    RelationParticipantShape,
    participant_for_shape,
    relation_shape_error,
)

PROVENANCE_RELATION_TYPES = (
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
    CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
)
CAPABILITY_RESULT_PROVENANCE_RELATION_TYPES = (
    CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
)
MODEL_CAPABILITY_REQUEST_CAUSALITY_RELATION_TYPES = (
    CORE_MODEL_INVOCATION_REQUESTED_CAPABILITY_INVOCATION_RELATION_TYPE,
)
TERMINAL_MODEL_INVOCATION_EVENT_TYPES = (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
)


def inspect_message_model_provenance(
    *,
    home: Path | None,
    message_id: str,
) -> MessageModelProvenanceInspectResult:
    app_home = resolve_home(home)
    normalized_message_id = require_non_empty("message_id", message_id)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return empty_message_model_provenance(
            app_home=app_home,
            message_id=normalized_message_id,
            database_error="database missing",
        )

    try:
        brane = read_brane(db_path, normalized_message_id)
    except BraneReadError as exc:
        return empty_message_model_provenance(
            app_home=app_home,
            message_id=normalized_message_id,
            database_error=str(exc),
        )
    if brane is None:
        return empty_message_model_provenance(
            app_home=app_home,
            message_id=normalized_message_id,
            database_error=None,
        )
    if brane.brane_type != CORE_MESSAGE_BRANE_TYPE:
        return message_model_provenance_type_mismatch(app_home, brane, CORE_MESSAGE_BRANE_TYPE)

    try:
        relation_results = read_relation_results_for_target_by_types(
            db_path,
            target_type=RelationTargetType.BRANE.value,
            target_id=normalized_message_id,
            relation_types=PROVENANCE_RELATION_TYPES,
            limit=MAX_CONVERSATION_LIMIT,
        )
    except RelationReadError as exc:
        return MessageModelProvenanceInspectResult(
            app_home=app_home,
            database_error=str(exc),
            message_id=normalized_message_id,
            found=True,
            brane_type=brane.brane_type,
            source_event_id=brane.source_event_id,
            created_at=brane.created_at,
            type_error=None,
            relation_count=0,
            relations=(),
        )

    provenance_relations = tuple(
        message_anchor_provenance_relation_result(
            result,
            db_path=db_path,
            message_id=normalized_message_id,
        )
        for result in relation_results
    )
    return MessageModelProvenanceInspectResult(
        app_home=app_home,
        database_error=None,
        message_id=normalized_message_id,
        found=True,
        brane_type=brane.brane_type,
        source_event_id=brane.source_event_id,
        created_at=brane.created_at,
        type_error=None,
        relation_count=len(provenance_relations),
        relations=provenance_relations,
    )


def inspect_message_capability_result_provenance(
    *,
    home: Path | None,
    message_id: str,
) -> MessageCapabilityResultProvenanceInspectResult:
    app_home = resolve_home(home)
    normalized_message_id = require_non_empty("message_id", message_id)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return empty_message_capability_result_provenance(
            app_home=app_home,
            message_id=normalized_message_id,
            database_error="database missing",
        )

    try:
        brane = read_brane(db_path, normalized_message_id)
    except BraneReadError as exc:
        return empty_message_capability_result_provenance(
            app_home=app_home,
            message_id=normalized_message_id,
            database_error=str(exc),
        )
    if brane is None:
        return empty_message_capability_result_provenance(
            app_home=app_home,
            message_id=normalized_message_id,
            database_error=None,
        )
    if brane.brane_type != CORE_MESSAGE_BRANE_TYPE:
        return message_capability_result_provenance_type_mismatch(
            app_home,
            brane,
            CORE_MESSAGE_BRANE_TYPE,
        )

    try:
        relation_results = read_relation_results_for_target_by_types(
            db_path,
            target_type=RelationTargetType.BRANE.value,
            target_id=normalized_message_id,
            relation_types=CAPABILITY_RESULT_PROVENANCE_RELATION_TYPES,
            limit=MAX_CONVERSATION_LIMIT,
        )
    except RelationReadError as exc:
        return MessageCapabilityResultProvenanceInspectResult(
            app_home=app_home,
            database_error=str(exc),
            message_id=normalized_message_id,
            found=True,
            brane_type=brane.brane_type,
            source_event_id=brane.source_event_id,
            created_at=brane.created_at,
            type_error=None,
            relation_count=0,
            relations=(),
        )

    provenance_relations = tuple(
        message_anchor_capability_result_relation_result(
            result,
            db_path=db_path,
            message_id=normalized_message_id,
        )
        for result in relation_results
    )
    return MessageCapabilityResultProvenanceInspectResult(
        app_home=app_home,
        database_error=None,
        message_id=normalized_message_id,
        found=True,
        brane_type=brane.brane_type,
        source_event_id=brane.source_event_id,
        created_at=brane.created_at,
        type_error=None,
        relation_count=len(provenance_relations),
        relations=provenance_relations,
    )


def inspect_model_invocation_message_links(
    *,
    home: Path | None,
    terminal_event_id: str,
) -> ModelInvocationMessageLinksInspectResult:
    app_home = resolve_home(home)
    normalized_terminal_event_id = require_non_empty("terminal_event_id", terminal_event_id)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return ModelInvocationMessageLinksInspectResult(
            app_home=app_home,
            database_error="database missing",
            terminal_event_id=normalized_terminal_event_id,
            terminal_event=terminal_event_not_found(normalized_terminal_event_id),
            relation_count=0,
            relations=(),
        )

    terminal_event = inspect_terminal_model_invocation_event(
        db_path,
        event_id=normalized_terminal_event_id,
    )
    try:
        relation_results = read_relation_results_for_target_by_types(
            db_path,
            target_type=RelationTargetType.EVENT.value,
            target_id=normalized_terminal_event_id,
            relation_types=PROVENANCE_RELATION_TYPES,
            limit=MAX_CONVERSATION_LIMIT,
        )
    except RelationReadError as exc:
        return ModelInvocationMessageLinksInspectResult(
            app_home=app_home,
            database_error=str(exc),
            terminal_event_id=normalized_terminal_event_id,
            terminal_event=terminal_event,
            relation_count=0,
            relations=(),
        )

    provenance_relations = tuple(
        invocation_anchor_provenance_relation_result(
            result,
            terminal_event=terminal_event,
            terminal_event_id=normalized_terminal_event_id,
        )
        for result in relation_results
    )
    return ModelInvocationMessageLinksInspectResult(
        app_home=app_home,
        database_error=None,
        terminal_event_id=normalized_terminal_event_id,
        terminal_event=terminal_event,
        relation_count=len(provenance_relations),
        relations=provenance_relations,
    )


def inspect_capability_invocation_message_links(
    *,
    home: Path | None,
    trace_event_id: str,
) -> CapabilityInvocationMessageLinksInspectResult:
    app_home = resolve_home(home)
    normalized_trace_event_id = require_non_empty("trace_event_id", trace_event_id)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return CapabilityInvocationMessageLinksInspectResult(
            app_home=app_home,
            database_error="database missing",
            trace_event_id=normalized_trace_event_id,
            trace_event=capability_trace_event_not_found(normalized_trace_event_id),
            relation_count=0,
            relations=(),
        )

    trace_event = inspect_capability_invocation_trace_event(
        db_path,
        event_id=normalized_trace_event_id,
    )
    try:
        relation_results = read_relation_results_for_target_by_types(
            db_path,
            target_type=RelationTargetType.EVENT.value,
            target_id=normalized_trace_event_id,
            relation_types=CAPABILITY_RESULT_PROVENANCE_RELATION_TYPES,
            limit=MAX_CONVERSATION_LIMIT,
        )
    except RelationReadError as exc:
        return CapabilityInvocationMessageLinksInspectResult(
            app_home=app_home,
            database_error=str(exc),
            trace_event_id=normalized_trace_event_id,
            trace_event=trace_event,
            relation_count=0,
            relations=(),
        )

    provenance_relations = tuple(
        capability_invocation_anchor_provenance_relation_result(
            result,
            trace_event=trace_event,
            trace_event_id=normalized_trace_event_id,
        )
        for result in relation_results
    )
    return CapabilityInvocationMessageLinksInspectResult(
        app_home=app_home,
        database_error=None,
        trace_event_id=normalized_trace_event_id,
        trace_event=trace_event,
        relation_count=len(provenance_relations),
        relations=provenance_relations,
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


def message_anchor_capability_result_relation_result(
    result: RelationReadResult,
    *,
    db_path: Path,
    message_id: str,
) -> MessageCapabilityResultProvenanceRelationResult:
    if result.relation is None:
        return invalid_message_anchor_capability_result_relation(
            result,
            message_id=message_id,
        )
    return message_anchor_capability_result_relation(
        result.relation,
        db_path=db_path,
        message_id=message_id,
    )


def message_anchor_capability_result_relation(
    relation: Relation,
    *,
    db_path: Path,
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

    trace_event_id = None if event_participant is None else event_participant.target_id
    trace_event = (
        capability_trace_event_not_found("")
        if trace_event_id is None
        else inspect_capability_invocation_trace_event(db_path, event_id=trace_event_id)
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


def capability_invocation_anchor_provenance_relation_result(
    result: RelationReadResult,
    *,
    trace_event: CapabilityInvocationTraceInspectResult,
    trace_event_id: str,
) -> MessageCapabilityResultProvenanceRelationResult:
    if result.relation is None:
        return invalid_capability_invocation_anchor_provenance_relation(
            result,
            trace_event=trace_event,
            trace_event_id=trace_event_id,
        )
    return capability_invocation_anchor_provenance_relation(
        result.relation,
        trace_event=trace_event,
        trace_event_id=trace_event_id,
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


def message_anchor_provenance_relation_result(
    result: RelationReadResult,
    *,
    db_path: Path,
    message_id: str,
) -> MessageModelProvenanceRelationResult:
    if result.relation is None:
        return invalid_message_anchor_provenance_relation(
            result,
            message_id=message_id,
        )
    return message_anchor_provenance_relation(
        result.relation,
        db_path=db_path,
        message_id=message_id,
    )


def message_anchor_provenance_relation(
    relation: Relation,
    *,
    db_path: Path,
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

    terminal_event_id = None if event_participant is None else event_participant.target_id
    terminal_event = (
        terminal_event_not_found("")
        if terminal_event_id is None
        else inspect_terminal_model_invocation_event(db_path, event_id=terminal_event_id)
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


def invocation_anchor_provenance_relation_result(
    result: RelationReadResult,
    *,
    terminal_event: TerminalModelInvocationEventInspectResult,
    terminal_event_id: str,
) -> MessageModelProvenanceRelationResult:
    if result.relation is None:
        return invalid_invocation_anchor_provenance_relation(
            result,
            terminal_event=terminal_event,
            terminal_event_id=terminal_event_id,
        )
    return invocation_anchor_provenance_relation(
        result.relation,
        terminal_event=terminal_event,
        terminal_event_id=terminal_event_id,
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


def invalid_message_anchor_capability_result_relation(
    result: RelationReadResult,
    *,
    message_id: str,
) -> MessageCapabilityResultProvenanceRelationResult:
    return MessageCapabilityResultProvenanceRelationResult(
        relation_id=result.relation_id,
        relation_type=result.relation_type,
        source_event_id=result.source_event_id,
        created_at=result.created_at,
        message_id=message_id,
        trace_event_id=None,
        relation_error=result.error or "relation invalid",
        trace_event=capability_trace_event_not_found(""),
    )


def invalid_message_anchor_provenance_relation(
    result: RelationReadResult,
    *,
    message_id: str,
) -> MessageModelProvenanceRelationResult:
    return MessageModelProvenanceRelationResult(
        relation_id=result.relation_id,
        relation_type=result.relation_type,
        source_event_id=result.source_event_id,
        created_at=result.created_at,
        message_id=message_id,
        terminal_event_id=None,
        relation_error=result.error or "relation invalid",
        terminal_event=terminal_event_not_found(""),
    )


def invalid_capability_invocation_anchor_provenance_relation(
    result: RelationReadResult,
    *,
    trace_event: CapabilityInvocationTraceInspectResult,
    trace_event_id: str,
) -> MessageCapabilityResultProvenanceRelationResult:
    return MessageCapabilityResultProvenanceRelationResult(
        relation_id=result.relation_id,
        relation_type=result.relation_type,
        source_event_id=result.source_event_id,
        created_at=result.created_at,
        message_id=None,
        trace_event_id=trace_event_id,
        relation_error=result.error or "relation invalid",
        trace_event=trace_event,
    )


def invalid_invocation_anchor_provenance_relation(
    result: RelationReadResult,
    *,
    terminal_event: TerminalModelInvocationEventInspectResult,
    terminal_event_id: str,
) -> MessageModelProvenanceRelationResult:
    return MessageModelProvenanceRelationResult(
        relation_id=result.relation_id,
        relation_type=result.relation_type,
        source_event_id=result.source_event_id,
        created_at=result.created_at,
        message_id=None,
        terminal_event_id=terminal_event_id,
        relation_error=result.error or "relation invalid",
        terminal_event=terminal_event,
    )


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


def message_capability_result_provenance_type_mismatch(
    app_home: Path,
    brane: Brane,
    expected_type: str,
) -> MessageCapabilityResultProvenanceInspectResult:
    return MessageCapabilityResultProvenanceInspectResult(
        app_home=app_home,
        database_error=None,
        message_id=brane.id,
        found=True,
        brane_type=brane.brane_type,
        source_event_id=brane.source_event_id,
        created_at=brane.created_at,
        type_error=f"expected {expected_type}",
        relation_count=0,
        relations=(),
    )


def message_model_provenance_type_mismatch(
    app_home: Path,
    brane: Brane,
    expected_type: str,
) -> MessageModelProvenanceInspectResult:
    return MessageModelProvenanceInspectResult(
        app_home=app_home,
        database_error=None,
        message_id=brane.id,
        found=True,
        brane_type=brane.brane_type,
        source_event_id=brane.source_event_id,
        created_at=brane.created_at,
        type_error=f"expected {expected_type}",
        relation_count=0,
        relations=(),
    )


def text_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def bool_or_none(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None
