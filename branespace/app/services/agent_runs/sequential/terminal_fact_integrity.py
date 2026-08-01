"""Exact metadata-only Move fact and relation integrity for ADR-123."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from branespace.app.services.agent_runs.sequential.lifecycle_types import (
    SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
    SequentialMoveLifecycleSnapshot,
    SequentialMoveRecord,
    SequentialMoveRole,
)
from branespace.app.services.agent_runs.sequential.memory_callback_contracts import (
    SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE,
)
from branespace.app.services.agent_runs.sequential.model_callback_contracts import (
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
)
from branespace.kernel.domain.agents.agent_run_facts import (
    agent_run_model_inference_relation_participants,
)
from branespace.kernel.domain.agents.agent_run_primitives import (
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.kernel.domain.agents.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    parse_capability_invocation_trace_payload_union,
)
from branespace.kernel.domain.agents.sequential_contracts import (
    validate_agent_run_sequential_model_inference_intent_payload,
    validate_agent_run_sequential_model_input_selection_payload,
    validate_agent_run_sequential_move_metadata_payload,
)
from branespace.kernel.domain.agents.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
)
from branespace.kernel.domain.extensions.runtime import Move, MoveState
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    parse_memory_operation_intent_payload,
    parse_memory_operation_outcome_payload,
)
from branespace.kernel.domain.memory.memory_operations import MEMORY_RECALL_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    parse_model_invocation_started_payload,
    parse_model_invocation_terminal_payload,
)
from branespace.kernel.domain.substrate.branes import (
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.events import Event

_MODEL_TERMINAL_EVENT_TYPES = (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
)
_FACT_EVENT_TYPES = (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    *_MODEL_TERMINAL_EVENT_TYPES,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)


class SequentialTerminalIntegrityError(RuntimeError):
    """A required exact terminal fact/currentness proof failed."""


class SequentialTerminalIntegrityEvents(Protocol):
    def get_event(self, event_id: str) -> Event | None: ...

    def list_events_by_type(self, *, event_types: tuple[str, ...]) -> tuple[Event, ...]: ...


class SequentialTerminalIntegrityRelations(Protocol):
    def get_relation(self, relation_id: str) -> Relation | None: ...

    def list_relations_for_target_by_types(
        self,
        *,
        target_type: str,
        target_id: str,
        relation_types: Sequence[str],
        limit: int,
    ) -> tuple[Relation, ...]: ...


@dataclass(frozen=True, slots=True)
class SequentialMoveFactEvidence:
    move: Move
    selection_event_id: str | None
    intent_event_id: str
    started_event_id: str | None
    terminal_event_id: str | None
    trace_event_id: str | None
    relation_id: str | None


def require_sequential_inspection_move_facts(
    *,
    evidence: SequentialMoveFactEvidence,
    events: tuple[Event, ...],
    relations: SequentialTerminalIntegrityRelations,
    metadata: Mapping[str, Any],
    delegation: SequentialRunDelegation,
    prior_recall_move: Move | None,
) -> None:
    """Validate one bounded inspection item's exact durable fact rows."""

    if type(evidence) is not SequentialMoveFactEvidence or any(
        type(event) is not Event for event in events
    ):
        raise SequentialTerminalIntegrityError("inspection Move evidence is invalid.")
    by_id = {event.id: event for event in events}
    expected_ids = {
        value
        for value in (
            evidence.selection_event_id,
            evidence.intent_event_id,
            evidence.started_event_id,
            evidence.terminal_event_id,
            evidence.trace_event_id,
        )
        if value is not None
    }
    if len(by_id) != len(events) or set(by_id) != expected_ids:
        raise SequentialTerminalIntegrityError("inspection Move fact cardinality is invalid.")
    move_metadata = _require_move_metadata(evidence.move, metadata, delegation)
    if evidence.move.move_type == SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE:
        if prior_recall_move is not None:
            raise SequentialTerminalIntegrityError("Memory Move has a prior Recall reference.")
        _require_memory_facts(
            evidence,
            by_id=by_id,
            relations=relations,
            metadata=metadata,
        )
        return
    earlier = () if prior_recall_move is None else (prior_recall_move,)
    _require_model_facts(
        evidence,
        by_id=by_id,
        all_events=events,
        relations=relations,
        metadata=metadata,
        move_metadata=move_metadata,
        earlier_moves=earlier,
        expected_job_id=delegation.scope.job_id,
    )


def _require_lifecycle_facts(
    *,
    events: SequentialTerminalIntegrityEvents,
    relations: SequentialTerminalIntegrityRelations,
    metadata: Mapping[str, Any],
    delegation: SequentialRunDelegation,
    moves: tuple[Move, ...],
    lifecycle: SequentialMoveLifecycleSnapshot,
) -> None:
    if len(moves) != len(lifecycle.records):
        raise SequentialTerminalIntegrityError("Move prefix cardinality changed.")
    all_events = events.list_events_by_type(event_types=_FACT_EVENT_TYPES)
    by_id = {event.id: event for event in all_events}
    if len(by_id) != len(all_events):
        raise SequentialTerminalIntegrityError("fact event identifiers are not unique.")
    evidence = tuple(
        _evidence_from_record(record, events=all_events) for record in lifecycle.records
    )
    _require_outer_fact_cardinality(
        all_events,
        evidence=evidence,
        invocation_id=metadata["invocation_id"],
    )
    seen_ids: set[str] = set()
    memory_count = 0
    for expected_sequence, (move, record, facts) in enumerate(
        zip(moves, lifecycle.records, evidence, strict=True),
        start=1,
    ):
        if move != record.move or move.sequence != expected_sequence:
            raise SequentialTerminalIntegrityError("Move prefix is not canonical.")
        move_metadata = _require_move_metadata(move, metadata, delegation)
        ids = tuple(
            item
            for item in (
                facts.selection_event_id,
                facts.intent_event_id,
                facts.started_event_id,
                facts.terminal_event_id,
                facts.trace_event_id,
                facts.relation_id,
            )
            if item is not None
        )
        if seen_ids.intersection(ids) or len(ids) != len(set(ids)):
            raise SequentialTerminalIntegrityError("Move fact identifiers are reused.")
        seen_ids.update(ids)
        if record.role is SequentialMoveRole.MEMORY_RECALL:
            memory_count += 1
            _require_memory_facts(facts, by_id=by_id, relations=relations, metadata=metadata)
        else:
            _require_model_facts(
                facts,
                by_id=by_id,
                all_events=all_events,
                relations=relations,
                metadata=metadata,
                move_metadata=move_metadata,
                earlier_moves=moves[: expected_sequence - 1],
                expected_job_id=delegation.scope.job_id,
            )
    if memory_count > 1 or (metadata["binding"]["memory_mode"] == "disabled" and memory_count):
        raise SequentialTerminalIntegrityError("Memory Recall Move cardinality is invalid.")


def _evidence_from_record(
    record: SequentialMoveRecord,
    *,
    events: tuple[Event, ...],
) -> SequentialMoveFactEvidence:
    if type(record) is not SequentialMoveRecord or record.terminal is None:
        raise SequentialTerminalIntegrityError("terminal Move lacks lifecycle evidence.")
    terminal_ids = record.terminal.terminal_event_ids
    selection_id = (
        record.intent.supporting_event_ids[0] if record.intent.supporting_event_ids else None
    )
    started_id = None
    if record.role is SequentialMoveRole.MODEL_INFERENCE:
        intent = next((item for item in events if item.id == record.intent.intent_event_id), None)
        child_id = None if intent is None else intent.payload.get("child_model_invocation_id")
        started = tuple(
            item
            for item in events
            if item.event_type == MODEL_INVOCATION_STARTED_EVENT_TYPE
            and item.payload.get("invocation_id") == child_id
        )
        if len(started) > 1:
            raise SequentialTerminalIntegrityError("model started fact is duplicated.")
        started_id = None if not started else started[0].id
    return SequentialMoveFactEvidence(
        move=record.move,
        selection_event_id=selection_id,
        intent_event_id=record.intent.intent_event_id,
        started_event_id=started_id,
        terminal_event_id=terminal_ids[0] if terminal_ids else None,
        trace_event_id=terminal_ids[1] if len(terminal_ids) > 1 else None,
        relation_id=record.terminal.relation_id,
    )


def _require_move_metadata(
    move: Move,
    metadata: Mapping[str, Any],
    delegation: SequentialRunDelegation,
) -> Mapping[str, Any]:
    try:
        value = validate_agent_run_sequential_move_metadata_payload(move.payload)
    except Exception as exc:
        raise SequentialTerminalIntegrityError("Move metadata is invalid.") from exc
    binding = metadata["binding"]
    if delegation.state is SequentialRunDelegationState.REVOKED:
        expected_revision = delegation.revision - 1
    elif delegation.state is SequentialRunDelegationState.CLOSED:
        expected_revision = delegation.revision - (
            2
            if delegation.terminal_reason is SequentialRunDelegationTerminalReason.RUN_CANCELLED
            else 1
        )
    else:
        expected_revision = delegation.revision
    common = (
        value["invocation_id"] == metadata["invocation_id"]
        and value["agent_provider_id"] == metadata["agent_provider_id"]
        and value["agent_provider_plugin_id"] == metadata["agent_provider_plugin_id"]
        and value["execution_profile"] == metadata["execution_profile"]
        and value["binding_digest"] == metadata["binding_digest"]
        and value["authority_scope_schema_id"] == metadata["authority_scope_schema_id"]
        and value["authority_scope_digest"] == metadata["authority_scope_digest"]
        and value["delegation_id"] == delegation.delegation_id
        and value["delegation_scope_digest"] == delegation.delegation_scope_digest
        and value["delegation_revision_at_admission"] == expected_revision
    )
    if move.move_type == SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE:
        exact_role = (
            value["move_role"] == "memory_recall"
            and value["role_binding_digest"] == binding["memory_recall_binding_digest"]
            and value["memory_provider_id"] == binding["memory_recall_provider_id"]
            and value["memory_plugin_id"] == binding["memory_plugin_id"]
            and value["memory_authority_scope_digest"]
            == binding["memory_recall_authority_scope_digest"]
        )
    elif move.move_type == SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE:
        exact_role = (
            value["move_role"] == "model_inference"
            and value["role_binding_digest"] == metadata["binding_digest"]
            and value["model_provider_id"] == binding["model_provider_id"]
            and value["model_provider_plugin_id"] == binding["model_provider_plugin_id"]
            and value["model_id"] == binding["model_id"]
            and value["model_authority_scope_digest"] == binding["model_authority_scope_digest"]
        )
    else:
        raise SequentialTerminalIntegrityError("computer Moves are not admitted in Sub-goal 1.")
    if not common or not exact_role:
        raise SequentialTerminalIntegrityError("Move lineage does not match the Run.")
    return value


def _require_memory_facts(
    facts: SequentialMoveFactEvidence,
    *,
    by_id: Mapping[str, Event],
    relations: SequentialTerminalIntegrityRelations,
    metadata: Mapping[str, Any],
) -> None:
    if (
        facts.selection_event_id is not None
        or facts.started_event_id is not None
        or facts.trace_event_id is not None
    ):
        raise SequentialTerminalIntegrityError("Memory fact shape is invalid.")
    intent = by_id.get(facts.intent_event_id)
    try:
        payload = parse_memory_operation_intent_payload(intent.payload)  # type: ignore[union-attr]
    except Exception as exc:
        raise SequentialTerminalIntegrityError("Memory intent is invalid.") from exc
    binding = metadata["binding"]
    if (
        type(intent) is not Event
        or intent.event_type != MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE
        or intent.source != MEMORY_OPERATION_EVENT_SOURCE
        or intent.actor_id != metadata["agent_provider_plugin_id"]
        or payload["parent_operation_id"] != metadata["invocation_id"]
        or payload["capability_name"] != MEMORY_RECALL_CAPABILITY_NAME
        or payload["selected_provider_id"] != binding["memory_recall_provider_id"]
        or payload["selected_provider_plugin_id"] != binding["memory_plugin_id"]
        or payload["binding_digest"] != binding["memory_recall_binding_digest"]
        or payload["authority_scope_digest"] != binding["memory_recall_authority_scope_digest"]
    ):
        raise SequentialTerminalIntegrityError("Memory intent lineage is invalid.")
    outcome = None if facts.terminal_event_id is None else by_id.get(facts.terminal_event_id)
    if outcome is not None:
        try:
            outcome_payload = parse_memory_operation_outcome_payload(outcome.payload)
        except Exception as exc:
            raise SequentialTerminalIntegrityError("Memory outcome is invalid.") from exc
        common = set(payload) - {"payload_persisted", "response_data_persisted"}
        if (
            outcome.event_type != MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE
            or outcome.source != MEMORY_OPERATION_EVENT_SOURCE
            or outcome.actor_id != intent.actor_id
            or any(outcome_payload[field] != payload[field] for field in common)
            or not intent.sequence < outcome.sequence
        ):
            raise SequentialTerminalIntegrityError("Memory outcome lineage is invalid.")
    if facts.move.state is MoveState.COMPLETED:
        if outcome is None or facts.relation_id is None:
            raise SequentialTerminalIntegrityError("completed Memory Move lacks facts.")
        participants = _memory_participants(facts, outcome.id)
        _require_relation(relations, facts, SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE, participants)
    elif facts.move.state is MoveState.FAILED:
        _require_no_relation(relations, facts, SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE)
    elif facts.move.state is MoveState.RUNNING:
        if outcome is not None:
            raise SequentialTerminalIntegrityError("running Memory Move gained an outcome.")
        _require_no_relation(relations, facts, SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE)
    else:
        raise SequentialTerminalIntegrityError("terminal Memory Move state is invalid.")


def _require_model_facts(
    facts: SequentialMoveFactEvidence,
    *,
    by_id: Mapping[str, Event],
    all_events: tuple[Event, ...],
    relations: SequentialTerminalIntegrityRelations,
    metadata: Mapping[str, Any],
    move_metadata: Mapping[str, Any],
    earlier_moves: tuple[Move, ...],
    expected_job_id: str,
) -> None:
    selection = by_id.get(facts.selection_event_id or "")
    intent = by_id.get(facts.intent_event_id)
    try:
        selection_payload = validate_agent_run_sequential_model_input_selection_payload(
            selection.payload  # type: ignore[union-attr]
        )
        intent_payload = validate_agent_run_sequential_model_inference_intent_payload(
            intent.payload  # type: ignore[union-attr]
        )
    except Exception as exc:
        raise SequentialTerminalIntegrityError("model T1 facts are invalid.") from exc
    binding = metadata["binding"]
    if (
        type(selection) is not Event
        or type(intent) is not Event
        or selection.event_type != SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE
        or selection.source != AGENT_RUN_EVENT_SOURCE
        or selection.actor_id != metadata["agent_provider_plugin_id"]
        or intent.event_type != AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE
        or intent.source != AGENT_RUN_EVENT_SOURCE
        or intent.actor_id != metadata["agent_provider_plugin_id"]
        or not selection.sequence < intent.sequence
        or not _model_t1_identity(
            selection_payload,
            intent_payload,
            facts,
            metadata,
            expected_job_id=expected_job_id,
        )
        or intent_payload["model_provider_id"] != binding["model_provider_id"]
        or intent_payload["model_provider_plugin_id"] != binding["model_provider_plugin_id"]
        or intent_payload["model_id"] != binding["model_id"]
        or intent_payload["model_authority_scope_digest"] != binding["model_authority_scope_digest"]
        or move_metadata["model_provider_id"] != intent_payload["model_provider_id"]
    ):
        raise SequentialTerminalIntegrityError("model T1 lineage is invalid.")
    recall_id = selection_payload["memory_recall_move_id"]
    if recall_id is not None and not any(
        move.id == recall_id
        and move.move_type == SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE
        and move.state is MoveState.COMPLETED
        for move in earlier_moves
    ):
        raise SequentialTerminalIntegrityError("model selection cites a non-prior Recall Move.")
    child_id = intent_payload["child_model_invocation_id"]
    started = _matches(all_events, MODEL_INVOCATION_STARTED_EVENT_TYPE, child_id)
    terminals = tuple(
        item
        for item in all_events
        if item.event_type in _MODEL_TERMINAL_EVENT_TYPES
        and item.payload.get("invocation_id") == child_id
    )
    traces = _matches(all_events, CAPABILITY_INVOCATION_TRACED_EVENT_TYPE, child_id)
    if len(started) > 1 or len(terminals) > 1 or len(traces) > 1:
        raise SequentialTerminalIntegrityError("model child facts are duplicated.")
    started_event = None if not started else started[0]
    terminal = None if not terminals else terminals[0]
    trace = None if not traces else traces[0]
    if (
        facts.started_event_id != (None if started_event is None else started_event.id)
        or facts.terminal_event_id != (None if terminal is None else terminal.id)
        or facts.trace_event_id != (None if trace is None else trace.id)
    ):
        raise SequentialTerminalIntegrityError("model child evidence changed.")
    _require_model_child_identity(
        started_event,
        terminal,
        trace,
        intent_payload,
        metadata,
        outer_intent_sequence=intent.sequence,
        allow_terminal_without_trace=facts.move.state is MoveState.RUNNING,
    )
    if facts.move.state is MoveState.COMPLETED:
        if None in {
            facts.started_event_id,
            facts.terminal_event_id,
            facts.trace_event_id,
            facts.relation_id,
        }:
            raise SequentialTerminalIntegrityError("completed model Move lacks facts.")
        assert started_event is not None and terminal is not None and trace is not None
        participants = agent_run_model_inference_relation_participants(
            move_id=facts.move.id,
            model_inference_intent_event_id=intent.id,
            model_invocation_started_event_id=started_event.id,
            model_invocation_terminal_event_id=terminal.id,
            model_inference_trace_event_id=trace.id,
        )
        _require_relation(relations, facts, AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE, participants)
    elif facts.move.state in {MoveState.FAILED, MoveState.RUNNING}:
        _require_no_relation(relations, facts, AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE)
    else:
        raise SequentialTerminalIntegrityError("terminal model Move state is invalid.")


def _model_t1_identity(
    selection: Mapping[str, Any],
    intent: Mapping[str, Any],
    facts: SequentialMoveFactEvidence,
    metadata: Mapping[str, Any],
    *,
    expected_job_id: str,
) -> bool:
    return all(
        (
            selection["invocation_id"] == metadata["invocation_id"],
            selection["job_id"] == intent["job_id"] == expected_job_id,
            selection["run_id"] == facts.move.run_id == intent["run_id"],
            selection["move_id"] == facts.move.id == intent["move_id"],
            intent["model_input_selection_event_id"] == facts.selection_event_id,
            intent["initiator"] == metadata["initiator"],
            selection["binding_digest"] == intent["binding_digest"] == metadata["binding_digest"],
            selection["authority_scope_digest"]
            == intent["authority_scope_digest"]
            == metadata["authority_scope_digest"],
            selection["memory_mode"] == metadata["binding"]["memory_mode"],
        )
    )


def _require_model_child_identity(
    started: Event | None,
    terminal: Event | None,
    trace: Event | None,
    intent: Mapping[str, Any],
    metadata: Mapping[str, Any],
    *,
    outer_intent_sequence: int,
    allow_terminal_without_trace: bool = False,
) -> None:
    child_id = intent["child_model_invocation_id"]
    parsed_started = None
    parsed_terminal = None
    parsed_trace = None
    try:
        if started is not None:
            parsed_started = parse_model_invocation_started_payload(started.payload)
        if terminal is not None:
            parsed_terminal = parse_model_invocation_terminal_payload(terminal.payload)
        if trace is not None:
            parsed_trace = parse_capability_invocation_trace_payload_union(trace.payload)
    except Exception as exc:
        raise SequentialTerminalIntegrityError("model child fact payload is invalid.") from exc
    if (
        (trace is not None and terminal is None)
        or (terminal is not None and started is None)
        or (not allow_terminal_without_trace and (terminal is None) != (trace is None))
    ):
        raise SequentialTerminalIntegrityError("model child fact grammar is invalid.")
    binding = metadata["binding"]
    for event, parsed in (
        (started, parsed_started),
        (terminal, parsed_terminal),
        (trace, parsed_trace),
    ):
        if event is None:
            continue
        expected_source = (
            CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE
            if event is trace
            else MODEL_INVOCATION_EVENT_SOURCE
        )
        if (
            event.source != expected_source
            or event.actor_id != metadata["agent_provider_plugin_id"]
            or parsed["invocation_id"] != child_id
            or parsed["capability_name"] != MODEL_INFER_CAPABILITY_NAME
            or parsed["selected_provider_id"] != binding["model_provider_id"]
            or parsed["selected_provider_plugin_id"] != binding["model_provider_plugin_id"]
        ):
            raise SequentialTerminalIntegrityError("model child fact lineage is invalid.")
        if event is not trace and parsed["selected_model_id"] != binding["model_id"]:
            raise SequentialTerminalIntegrityError("model child model id changed.")
    if parsed_started is not None and (
        parsed_started["authority_scope_digest"] != binding["model_authority_scope_digest"]
        or parsed_started["command_origin"] != metadata["initiator"]["command_origin"]
    ):
        raise SequentialTerminalIntegrityError("model started authority changed.")
    if parsed_terminal is not None and (
        parsed_terminal["authority_scope_digest"] != binding["model_authority_scope_digest"]
        or {
            "completed": MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
            "failed": MODEL_INVOCATION_FAILED_EVENT_TYPE,
            "response_invalid": MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
        }[parsed_terminal["terminal_state"]]
        != terminal.event_type
    ):
        raise SequentialTerminalIntegrityError("model terminal state changed.")
    if parsed_trace is not None and (
        parsed_trace["requested_provider_id"] != binding["model_provider_id"]
        or parsed_trace["selected_capability_name"] != MODEL_INFER_CAPABILITY_NAME
        or parsed_trace["payload_persisted"] is not False
        or parsed_trace["response_data_persisted"] is not False
    ):
        raise SequentialTerminalIntegrityError("model trace lineage changed.")
    ordered = (
        outer_intent_sequence,
        *(item.sequence for item in (started, terminal, trace) if item is not None),
    )
    if any(later <= earlier for earlier, later in zip(ordered, ordered[1:], strict=False)):
        raise SequentialTerminalIntegrityError("model child facts are out of order.")


def _matches(events: tuple[Event, ...], event_type: str, invocation_id: str) -> tuple[Event, ...]:
    return tuple(
        item
        for item in events
        if item.event_type == event_type and item.payload.get("invocation_id") == invocation_id
    )


def _require_outer_fact_cardinality(
    events: tuple[Event, ...],
    *,
    evidence: tuple[SequentialMoveFactEvidence, ...],
    invocation_id: str,
) -> None:
    expected_memory = {
        item.intent_event_id
        for item in evidence
        if item.move.move_type == SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE
    } | {
        item.terminal_event_id
        for item in evidence
        if item.move.move_type == SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE
        and item.terminal_event_id is not None
    }
    actual_memory = {
        item.id
        for item in events
        if item.event_type
        in {
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
        }
        and item.payload.get("parent_operation_id") == invocation_id
        and item.payload.get("capability_name") == MEMORY_RECALL_CAPABILITY_NAME
    }
    expected_model = {
        fact_id
        for item in evidence
        if item.move.move_type == SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE
        for fact_id in (item.selection_event_id, item.intent_event_id)
        if fact_id is not None
    }
    actual_model = {
        item.id
        for item in events
        if item.event_type
        in {
            SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
            AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
        }
        and item.payload.get("invocation_id") == invocation_id
    }
    if actual_memory != expected_memory or actual_model != expected_model:
        raise SequentialTerminalIntegrityError("outer Move fact cardinality is invalid.")


def _memory_participants(
    facts: SequentialMoveFactEvidence,
    outcome_event_id: str,
) -> tuple[RelationParticipant, ...]:
    return (
        RelationParticipant("move", RelationTargetType.MOVE, facts.move.id, 1),
        RelationParticipant(
            "memory_recall_intent_event",
            RelationTargetType.EVENT,
            facts.intent_event_id,
            2,
        ),
        RelationParticipant(
            "memory_recall_outcome_event",
            RelationTargetType.EVENT,
            outcome_event_id,
            3,
        ),
    )


def _require_relation(
    relations: SequentialTerminalIntegrityRelations,
    facts: SequentialMoveFactEvidence,
    relation_type: str,
    participants: tuple[RelationParticipant, ...],
) -> None:
    matches = relations.list_relations_for_target_by_types(
        target_type="move",
        target_id=facts.move.id,
        relation_types=(relation_type,),
        limit=2,
    )
    relation = None if facts.relation_id is None else relations.get_relation(facts.relation_id)
    if (
        type(relation) is not Relation
        or matches != (relation,)
        or relation.relation_type != relation_type
        or relation.schema_version != 1
        or relation.participants != participants
    ):
        raise SequentialTerminalIntegrityError("Move relation is not exact.")


def _require_no_relation(
    relations: SequentialTerminalIntegrityRelations,
    facts: SequentialMoveFactEvidence,
    relation_type: str,
) -> None:
    if facts.relation_id is not None or relations.list_relations_for_target_by_types(
        target_type="move",
        target_id=facts.move.id,
        relation_types=(relation_type,),
        limit=1,
    ):
        raise SequentialTerminalIntegrityError("failed Move gained a relation.")
