from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.events import require_non_empty
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageProvider,
    ConversationStorageSession,
)

from ..contracts.dtos import (
    ModelCapabilityRequestCausalityRelationResult,
    TerminalModelInvocationEventInspectResult,
    TurnStepChainInspectResult,
)
from ..contracts.identities import CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE
from .capability_result_provenance_queries import (
    capability_invocation_message_links_in_session,
    capability_trace_event_not_found,
)
from .model_capability_causality import model_invocation_capability_request_links_in_session
from .model_provenance_queries import (
    PROVENANCE_READ_ERRORS,
    model_invocation_message_links_in_session,
    terminal_event_not_found,
)


def inspect_turn_step_chain(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    model_invocation_event_id: str,
    capability_invocation_trace_event_id: str,
    capability_result_message_id: str | None = None,
    follow_up_model_invocation_event_id: str | None = None,
) -> TurnStepChainInspectResult:
    app_home = resolve_home(home)
    normalized_model_event_id = require_non_empty(
        "model_invocation_event_id",
        model_invocation_event_id,
    )
    normalized_trace_event_id = require_non_empty(
        "capability_invocation_trace_event_id",
        capability_invocation_trace_event_id,
    )
    normalized_result_message_id = optional_non_empty(
        "capability_result_message_id",
        capability_result_message_id,
    )
    normalized_follow_up_event_id = optional_non_empty(
        "follow_up_model_invocation_event_id",
        follow_up_model_invocation_event_id,
    )

    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            return turn_step_chain_in_session(
                app_home=app_home,
                session=session,
                normalized_model_event_id=normalized_model_event_id,
                normalized_trace_event_id=normalized_trace_event_id,
                normalized_result_message_id=normalized_result_message_id,
                normalized_follow_up_event_id=normalized_follow_up_event_id,
            )
    except PROVENANCE_READ_ERRORS:
        return TurnStepChainInspectResult(
            app_home=app_home,
            database_error="Conversation storage is unavailable.",
            model_invocation_event_id=normalized_model_event_id,
            capability_invocation_trace_event_id=normalized_trace_event_id,
            capability_result_message_id=normalized_result_message_id,
            follow_up_model_invocation_event_id=normalized_follow_up_event_id,
            model_invocation_event=terminal_event_not_found(normalized_model_event_id),
            trace_event=capability_trace_event_not_found(normalized_trace_event_id),
            causality_relation_count=0,
            causality_relations=(),
            causality_diagnostic=None,
            capability_result_message_relation_ids=(),
            capability_result_message_ids=(),
            capability_result_message_selected=None,
            capability_result_message_diagnostic=None,
            follow_up_model_invocation_event=None,
            follow_up_input_relation_ids=(),
            follow_up_input_message_ids=(),
            follow_up_result_input_message_ids=(),
            follow_up_diagnostic=None,
        )


def turn_step_chain_in_session(
    *,
    app_home: Path,
    session: ConversationStorageSession,
    normalized_model_event_id: str,
    normalized_trace_event_id: str,
    normalized_result_message_id: str | None,
    normalized_follow_up_event_id: str | None,
) -> TurnStepChainInspectResult:
    causality = model_invocation_capability_request_links_in_session(
        app_home=app_home,
        session=session,
        model_invocation_event_id=normalized_model_event_id,
    )
    capability_results = capability_invocation_message_links_in_session(
        app_home=app_home,
        session=session,
        trace_event_id=normalized_trace_event_id,
    )
    database_error = causality.database_error or capability_results.database_error
    matched_causality_relations = tuple(
        relation
        for relation in causality.relations
        if relation.capability_invocation_trace_event_id == normalized_trace_event_id
    )
    valid_capability_result_relations = tuple(
        relation
        for relation in capability_results.relations
        if relation.relation_error is None and relation.message_id is not None
    )
    result_message_ids = tuple(
        relation.message_id
        for relation in valid_capability_result_relations
        if relation.message_id is not None
    )
    result_message_relation_ids = tuple(
        relation.relation_id for relation in valid_capability_result_relations
    )
    selected_result_message = (
        None
        if normalized_result_message_id is None
        else normalized_result_message_id in result_message_ids
    )

    follow_up_event = None
    follow_up_input_relation_ids: tuple[str, ...] = ()
    follow_up_input_message_ids: tuple[str, ...] = ()
    follow_up_result_input_message_ids: tuple[str, ...] = ()
    follow_up_diagnostic = None
    if normalized_follow_up_event_id is not None and database_error is None:
        (
            follow_up_event,
            follow_up_input_relation_ids,
            follow_up_input_message_ids,
            follow_up_result_input_message_ids,
            follow_up_diagnostic,
        ) = inspect_follow_up_input_links(
            home=app_home,
            session=session,
            follow_up_model_invocation_event_id=normalized_follow_up_event_id,
            candidate_result_message_ids=candidate_result_message_ids(
                selected_result_message_id=normalized_result_message_id,
                selected_result_message=selected_result_message,
                result_message_ids=result_message_ids,
            ),
            selected_result_message_id=normalized_result_message_id,
        )

    return TurnStepChainInspectResult(
        app_home=app_home,
        database_error=database_error,
        model_invocation_event_id=normalized_model_event_id,
        capability_invocation_trace_event_id=normalized_trace_event_id,
        capability_result_message_id=normalized_result_message_id,
        follow_up_model_invocation_event_id=normalized_follow_up_event_id,
        model_invocation_event=causality.model_invocation_event,
        trace_event=capability_results.trace_event,
        causality_relation_count=len(matched_causality_relations),
        causality_relations=matched_causality_relations,
        causality_diagnostic=causality_diagnostic(
            database_error=database_error,
            relations=matched_causality_relations,
        ),
        capability_result_message_relation_ids=result_message_relation_ids,
        capability_result_message_ids=result_message_ids,
        capability_result_message_selected=selected_result_message,
        capability_result_message_diagnostic=capability_result_message_diagnostic(
            database_error=database_error,
            result_message_ids=result_message_ids,
            selected_result_message_id=normalized_result_message_id,
            selected_result_message=selected_result_message,
        ),
        follow_up_model_invocation_event=follow_up_event,
        follow_up_input_relation_ids=follow_up_input_relation_ids,
        follow_up_input_message_ids=follow_up_input_message_ids,
        follow_up_result_input_message_ids=follow_up_result_input_message_ids,
        follow_up_diagnostic=follow_up_diagnostic,
    )


def inspect_follow_up_input_links(
    *,
    home: Path,
    session: ConversationStorageSession,
    follow_up_model_invocation_event_id: str,
    candidate_result_message_ids: tuple[str, ...],
    selected_result_message_id: str | None,
) -> tuple[
    TerminalModelInvocationEventInspectResult,
    tuple[str, ...],
    tuple[str, ...],
    tuple[str, ...],
    str | None,
]:
    follow_up = model_invocation_message_links_in_session(
        app_home=home,
        session=session,
        terminal_event_id=follow_up_model_invocation_event_id,
    )
    input_relations = tuple(
        relation
        for relation in follow_up.relations
        if relation.relation_error is None
        and relation.relation_type == CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE
        and relation.message_id is not None
    )
    input_relation_ids = tuple(relation.relation_id for relation in input_relations)
    input_message_ids = tuple(
        dedupe_preserving_order(relation.message_id for relation in input_relations)
    )
    result_input_message_ids = tuple(
        message_id for message_id in input_message_ids if message_id in candidate_result_message_ids
    )
    return (
        follow_up.terminal_event,
        input_relation_ids,
        input_message_ids,
        result_input_message_ids,
        follow_up_diagnostic(
            follow_up_event=follow_up.terminal_event,
            candidate_result_message_ids=candidate_result_message_ids,
            result_input_message_ids=result_input_message_ids,
            selected_result_message_id=selected_result_message_id,
        ),
    )


def candidate_result_message_ids(
    *,
    selected_result_message_id: str | None,
    selected_result_message: bool | None,
    result_message_ids: tuple[str, ...],
) -> tuple[str, ...]:
    if selected_result_message_id is None:
        return result_message_ids
    if selected_result_message:
        return (selected_result_message_id,)
    return ()


def causality_diagnostic(
    *,
    database_error: str | None,
    relations: tuple[ModelCapabilityRequestCausalityRelationResult, ...],
) -> str | None:
    if database_error is not None:
        return None
    if not relations:
        return "causality relation missing"
    if any(relation.relation_error is not None for relation in relations):
        return "causality relation invalid"
    if len(relations) > 1:
        return "multiple causality relations"
    return None


def capability_result_message_diagnostic(
    *,
    database_error: str | None,
    result_message_ids: tuple[str, ...],
    selected_result_message_id: str | None,
    selected_result_message: bool | None,
) -> str | None:
    if database_error is not None:
        return None
    if selected_result_message_id is not None and not selected_result_message:
        return "capability result message link missing"
    if selected_result_message_id is None and not result_message_ids:
        return "capability result message missing"
    return None


def follow_up_diagnostic(
    *,
    follow_up_event: TerminalModelInvocationEventInspectResult,
    candidate_result_message_ids: tuple[str, ...],
    result_input_message_ids: tuple[str, ...],
    selected_result_message_id: str | None,
) -> str | None:
    if follow_up_event.event_error is not None:
        return "follow-up model invocation event invalid"
    if not candidate_result_message_ids:
        return "capability result message missing"
    if result_input_message_ids:
        return None
    if selected_result_message_id is not None:
        return "capability result message not used as follow-up input"
    return "no capability result messages used as follow-up input"


def optional_non_empty(name: str, value: str | None) -> str | None:
    if value is None:
        return None
    return require_non_empty(name, value)


def dedupe_preserving_order(values: Iterable[str | None]) -> tuple[str, ...]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        if value is None or value in seen:
            continue
        seen.add(value)
        ordered.append(value)
    return tuple(ordered)
