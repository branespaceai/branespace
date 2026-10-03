"""Fresh-process SQLite adapter for metadata-only sequential Run inspection."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE,
    SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
    SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
    SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.delegation_integrity import (
    inspection_sequential_delegation_revision_is_consistent,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.fact_integrity import (
    SequentialTerminalIntegrityError,
    require_sequential_inspection_move_facts,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE,
    SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback_contracts import (
    SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SEQUENTIAL_AGENT_EVENT_SOURCE,
    SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
    SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.agents.delegations.inspection import (
    SQLiteSequentialInspectionReader,
    SQLiteSequentialInspectionReadError,
    SQLiteSequentialInspectionRows,
    SQLiteSequentialInspectionStructuralError,
    SQLiteSequentialInspectionVocabulary,
    SQLiteSequentialMoveFactRows,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    validate_agent_run_sequential_observation_claim_payload,
    validate_agent_run_sequential_observation_terminal_payload,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_facts import (
    SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,
    SEQUENTIAL_NATIVE_TOOL_RELATION_TYPE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import Job, JobState, MoveState, RunState
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    parse_memory_operation_intent_payload,
    parse_memory_operation_outcome_payload,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.branes import Relation
from branespace.kernel.domain.tools.agent.authority.scopes import (
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition_facts import (
    ACQUISITION_INTENT_EVENT_TYPE,
    ACQUISITION_TERMINAL_EVENT_TYPE,
    COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE,
)

from .inspection import (
    SequentialInspectionSnapshot,
    SequentialInspectionStructuralInvalid,
    SequentialInspectionUnavailable,
    SequentialMoveInspectionEvidence,
    SequentialMovePrefixSummary,
)

_VOCABULARY = SQLiteSequentialInspectionVocabulary(
    memory_move_type=SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
    memory_recall_capability_name=MEMORY_RECALL_CAPABILITY_NAME,
    model_move_type=SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
    computer_move_type=SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE,
    image_generation_move_type=SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
    web_search_move_type=SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
    memory_intent_event_type=MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    memory_outcome_event_type=MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    model_selection_event_type=SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
    model_intent_event_type=AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    model_started_event_type=MODEL_INVOCATION_STARTED_EVENT_TYPE,
    model_terminal_event_types=(
        MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
        MODEL_INVOCATION_FAILED_EVENT_TYPE,
        MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    ),
    computer_intent_event_type=SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    computer_terminal_event_type=SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
    native_tool_intent_event_type=SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,
    invocation_trace_event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    memory_relation_type=SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE,
    model_relation_type=AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
    computer_relation_type=SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,
    native_tool_relation_type=SEQUENTIAL_NATIVE_TOOL_RELATION_TYPE,
    failure_closure_event_type=SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,
    cancellation_closure_event_type=SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE,
    observation_claim_event_type=SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
    observation_terminal_event_type=SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
)
SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY = _VOCABULARY


class SQLiteSequentialInspectionSnapshotReader:
    """Effect-free adapter; each operation opens only the existing SQLite DB."""

    __slots__ = ("_reader",)

    def __init__(self, *, app_home: Path) -> None:
        if not isinstance(app_home, Path):
            raise TypeError("app_home must be a path.")
        home = resolve_home(app_home)
        self._reader = SQLiteSequentialInspectionReader(
            database_path(home),
            vocabulary=SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY,
        )

    def read_sequential_inspection_snapshot(
        self,
        *,
        job_id: str,
        after_sequence: int,
        page_limit: int,
    ) -> SequentialInspectionSnapshot | None:
        try:
            rows = self._reader.read(
                job_id=job_id,
                after_sequence=after_sequence,
                page_limit=page_limit,
                move_chunk_validator=validate_sequential_inspection_move_chunk,
            )
            if rows is None:
                return None
            return sequential_inspection_snapshot_from_sqlite_rows(rows)
        except SQLiteSequentialInspectionStructuralError as exc:
            raise SequentialInspectionStructuralInvalid(
                "sequential inspection rows are contradictory."
            ) from exc
        except SQLiteSequentialInspectionReadError as exc:
            raise SequentialInspectionUnavailable(
                "sequential inspection rows are unavailable."
            ) from exc
        except SequentialInspectionStructuralInvalid:
            raise
        except Exception as exc:
            raise SequentialInspectionStructuralInvalid(
                "sequential inspection fact rows are invalid."
            ) from exc


def sequential_inspection_snapshot_from_sqlite_rows(
    rows: SQLiteSequentialInspectionRows,
) -> SequentialInspectionSnapshot:
    if type(rows) is not SQLiteSequentialInspectionRows or not rows.outer_shape_valid:
        raise SequentialInspectionStructuralInvalid("full Move prefix shape is invalid.")
    metadata = validate_recorded_sequential_agent_run_job_metadata(rows.job.payload)
    page = tuple(
        _move_evidence(bundle, metadata=metadata, delegation=rows.delegation)
        for bundle in rows.page
    )
    tail = (
        None
        if rows.tail is None
        else _move_evidence(rows.tail, metadata=metadata, delegation=rows.delegation)
    )
    failed_tail = tail if tail is not None and tail.move.state is MoveState.FAILED else None
    active_move = tail if tail is not None and tail.move.state is MoveState.RUNNING else None
    active_computer_operation_id = None
    if (
        active_move is not None
        and active_move.move.move_type == SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE
        and active_move.computer_operation is not None
    ):
        active_computer_operation_id = active_move.computer_operation.payload["operation_id"]
    if not inspection_sequential_delegation_revision_is_consistent(
        rows.delegation,
        completed_computer_count=rows.completed_computer_count,
        running_computer_count=rows.running_computer_count,
        active_computer_operation_id=active_computer_operation_id,
    ):
        raise SequentialInspectionStructuralInvalid(
            "delegation revision does not match the computer Move prefix."
        )
    success = _sole(rows.success_events)
    closure = _sole(rows.closure_events)
    observation_lane, observation_count = _observation(
        rows,
        metadata=metadata,
    )
    terminal_states = {
        (JobState.COMPLETED, RunState.COMPLETED),
        (JobState.FAILED, RunState.FAILED),
        (JobState.CANCELLED, RunState.CANCELLED),
    }
    terminal = (rows.job.state, rows.run.state) in terminal_states
    return SequentialInspectionSnapshot(
        job=rows.job,
        run=rows.run,
        delegation=rows.delegation,
        moves=SequentialMovePrefixSummary(
            observed_total=rows.observed_total,
            completed_prefix_count=rows.completed_prefix_count,
            failed_tail=failed_tail,
            active_move=active_move,
            items=page,
            next_after_sequence=rows.next_after_sequence,
        ),
        success_trace=success,
        terminal_closure=closure,
        success_trace_count=len(rows.success_events),
        terminal_closure_count=len(rows.closure_events),
        worker_custody_state="terminated_proven" if terminal else "unproven",
        observation_lane_state=observation_lane,
        observation_fact_count=observation_count,
        resource_quarantined=rows.resource_quarantined,
        # The SQLite reader validates any durable nonterminal approval against
        # this exact lifecycle root.  A fresh process still has no live owner
        # custody, so ADR-123 forbids projecting that approval as live packet
        # metadata.  Only an owner-aware inspection path may expose it.
        pending_computer_approval_id=None,
        pending_computer_approval_state=None,
        computer_effect_outcome_unknown=(
            active_move is not None
            and active_move.move.move_type == SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE
        ),
        role_effect_outcome_unknown=active_move is not None,
    )


def validate_sequential_inspection_move_chunk(
    *,
    job: object,
    delegation: object,
    rows: object,
) -> None:
    """Validate one bounded full-prefix chunk inside the coherent SQLite read."""

    if (
        type(job) is not Job
        or type(delegation) is not SequentialRunDelegation
        or type(rows) is not tuple
        or len(rows) > 256
        or any(type(row) is not SQLiteSequentialMoveFactRows for row in rows)
    ):
        raise SequentialInspectionStructuralInvalid("sequential Move validation chunk is invalid.")
    metadata = validate_recorded_sequential_agent_run_job_metadata(job.payload)
    for bundle in rows:
        _move_evidence(bundle, metadata=metadata, delegation=delegation)


def _move_evidence(
    bundle: SQLiteSequentialMoveFactRows,
    *,
    metadata: Any,
    delegation: SequentialRunDelegation,
) -> SequentialMoveInspectionEvidence:
    if type(bundle) is not SQLiteSequentialMoveFactRows:
        raise SequentialInspectionStructuralInvalid("Move fact bundle is invalid.")
    move = bundle.move
    events = bundle.events
    if move.move_type == SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE:
        intents = tuple(
            event
            for event in events
            if event.event_type == MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE
        )
        outcomes = tuple(
            event
            for event in events
            if event.event_type == MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE
        )
        if len(intents) != 1 or len(outcomes) > 1:
            raise SequentialInspectionStructuralInvalid("Memory Move fact count is invalid.")
        selection = started = trace = None
        intent = intents[0]
        terminal = None if not outcomes else outcomes[0]
        relation = _sole_relation(bundle.relations)
    elif move.move_type == SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE:
        selections = _events_of_type(events, (SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,))
        intents = _events_of_type(events, (AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,))
        started_events = _events_of_type(events, (MODEL_INVOCATION_STARTED_EVENT_TYPE,))
        terminals = _events_of_type(
            events,
            (
                MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                MODEL_INVOCATION_FAILED_EVENT_TYPE,
                MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
            ),
        )
        traces = _events_of_type(events, (CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,))
        if any(
            len(group) > 1 for group in (selections, intents, started_events, terminals, traces)
        ):
            raise SequentialInspectionStructuralInvalid("model Move facts are duplicated.")
        if len(selections) != 1 or len(intents) != 1:
            raise SequentialInspectionStructuralInvalid("model Move T1 facts are missing.")
        selection, intent = selections[0], intents[0]
        started = None if not started_events else started_events[0]
        terminal = None if not terminals else terminals[0]
        trace = None if not traces else traces[0]
        relation = _sole_relation(bundle.relations)
    elif move.move_type == SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE:
        intents = _events_of_type(
            events,
            (SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,),
        )
        terminals = _events_of_type(
            events,
            (SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,),
        )
        if len(intents) != 1 or len(terminals) > 1:
            raise SequentialInspectionStructuralInvalid("computer Move fact count is invalid.")
        selection = started = trace = None
        intent = intents[0]
        terminal = None if not terminals else terminals[0]
        relation = _sole_relation(bundle.relations)
    elif move.move_type == COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE:
        if metadata["execution_profile"] not in {
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
            INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
            UNIFIED_FUNCTION_TOOLS_PROFILE,
        }:
            raise SequentialInspectionStructuralInvalid(
                "computer artifact acquisition is not admitted by this profile."
            )
        intents = _events_of_type(events, (ACQUISITION_INTENT_EVENT_TYPE,))
        terminals = _events_of_type(events, (ACQUISITION_TERMINAL_EVENT_TYPE,))
        if len(intents) != 1 or len(terminals) > 1:
            raise SequentialInspectionStructuralInvalid(
                "computer artifact acquisition Move fact count is invalid."
            )
        selection = started = trace = None
        intent = intents[0]
        terminal = None if not terminals else terminals[0]
        relation = _sole_relation(bundle.relations)
    elif move.move_type in {
        SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
        SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
    }:
        intents = _events_of_type(events, (SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,))
        traces = _events_of_type(events, (CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,))
        if len(intents) != 1 or len(traces) > 1:
            raise SequentialInspectionStructuralInvalid("native-tool Move fact count is invalid.")
        selection = started = terminal = None
        intent = intents[0]
        trace = None if not traces else traces[0]
        relation = _sole_relation(bundle.relations)
    else:
        raise SequentialInspectionStructuralInvalid("Move type is not admitted by this profile.")
    evidence = SequentialMoveInspectionEvidence(
        move=move,
        selection_event_id=None if selection is None else selection.id,
        intent_event_id=intent.id,
        started_event_id=None if started is None else started.id,
        terminal_event_id=None if terminal is None else terminal.id,
        trace_event_id=None if trace is None else trace.id,
        relation_id=None if relation is None else relation.id,
        computer_operation=bundle.computer_operation,
        computer_reservation_identity=bundle.computer_reservation_identity,
    )
    try:
        require_sequential_inspection_move_facts(
            evidence=evidence,
            events=events,
            relations=_ExactRelationRows(bundle.relations),
            metadata=metadata,
            delegation=delegation,
            prior_recall_move=bundle.prior_recall_move,
            prior_computer_move_count=bundle.prior_computer_move_count,
        )
    except SequentialTerminalIntegrityError as exc:
        raise SequentialInspectionStructuralInvalid("Move fact lineage is invalid.") from exc
    return evidence


class _ExactRelationRows:
    __slots__ = ("_relations",)

    def __init__(self, relations: tuple[Relation, ...]) -> None:
        self._relations = relations

    def get_relation(self, relation_id: str) -> Relation | None:
        matches = tuple(item for item in self._relations if item.id == relation_id)
        return matches[0] if len(matches) == 1 else None

    def list_relations_for_target_by_types(
        self,
        *,
        target_type: str,
        target_id: str,
        relation_types: Any,
        limit: int,
    ) -> tuple[Relation, ...]:
        if target_type != "move":
            return ()
        return tuple(
            item
            for item in self._relations
            if item.relation_type in relation_types
            and any(
                participant.target_type.value == "move" and participant.target_id == target_id
                for participant in item.participants
            )
        )[:limit]


def _observation(
    rows: SQLiteSequentialInspectionRows,
    *,
    metadata: Any,
) -> tuple[str, int]:
    mode = metadata["binding"]["memory_mode"]
    claims = rows.observation_claim_events
    terminals = rows.observation_terminal_events
    if mode == "disabled":
        if claims or terminals or rows.observation_memory_events:
            raise SequentialInspectionStructuralInvalid(
                "disabled Memory retained observation facts."
            )
        return "disabled", 0
    if len(claims) > 1 or len(terminals) > 1 or (terminals and not claims):
        raise SequentialInspectionStructuralInvalid("observation fact count is invalid.")
    if not claims:
        return "not_recorded", 0
    claim = claims[0]
    claim_payload = validate_agent_run_sequential_observation_claim_payload(claim.payload)
    _require_observation_common(claim, claim_payload, metadata=metadata, rows=rows)
    if not terminals:
        if rows.observation_memory_events:
            raise SequentialInspectionStructuralInvalid(
                "unterminated observation exposes Memory facts."
            )
        return "outcome_unknown", 1
    terminal = terminals[0]
    payload = validate_agent_run_sequential_observation_terminal_payload(terminal.payload)
    _require_observation_common(terminal, payload, metadata=metadata, rows=rows)
    if (
        payload["claim_event_id"] != claim.id
        or not claim.sequence < terminal.sequence
        or claim_payload["recorded_at"] > payload["recorded_at"]
    ):
        raise SequentialInspectionStructuralInvalid("observation terminal lineage is invalid.")
    _require_observation_memory_facts(
        rows.observation_memory_events,
        payload=payload,
        metadata=metadata,
        claim_sequence=claim.sequence,
        terminal_sequence=terminal.sequence,
    )
    return payload["observation_lane_state"], 2


def _require_observation_common(
    event: Any,
    payload: Any,
    *,
    metadata: Any,
    rows: SQLiteSequentialInspectionRows,
) -> None:
    binding = metadata["binding"]
    if (
        event.source != SEQUENTIAL_AGENT_EVENT_SOURCE
        or event.actor_id != metadata["agent_provider_plugin_id"]
        or payload["invocation_id"] != metadata["invocation_id"]
        or payload["job_id"] != rows.job.id
        or payload["run_id"] != rows.run.id
        or payload["agent_provider_id"] != metadata["agent_provider_id"]
        or payload["agent_provider_plugin_id"] != metadata["agent_provider_plugin_id"]
        or payload["execution_profile"] != metadata["execution_profile"]
        or payload["binding_digest"] != metadata["binding_digest"]
        or payload["authority_scope_digest"] != metadata["authority_scope_digest"]
        or payload["memory_observe_provider_id"] != binding["memory_observe_provider_id"]
        or payload["memory_observe_binding_digest"] != binding["memory_observe_binding_digest"]
        or payload["memory_scope_digest"] != binding["memory_scope_digest"]
        or payload["payload_persisted"] is not False
        or payload["response_data_persisted"] is not False
    ):
        raise SequentialInspectionStructuralInvalid("observation identity is invalid.")


def _require_observation_memory_facts(
    events: tuple[Any, ...],
    *,
    payload: Any,
    metadata: Any,
    claim_sequence: int,
    terminal_sequence: int,
) -> None:
    expected_ids = {
        value
        for value in (
            payload["memory_intent_event_id"],
            payload["memory_outcome_event_id"],
        )
        if value is not None
    }
    if {event.id for event in events} != expected_ids or len(events) != len(expected_ids):
        raise SequentialInspectionStructuralInvalid("observation Memory facts are missing.")
    parsed: list[tuple[Any, Any]] = []
    for event in events:
        if event.event_type == MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE:
            value = parse_memory_operation_intent_payload(event.payload)
        elif event.event_type == MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE:
            value = parse_memory_operation_outcome_payload(event.payload)
        else:
            raise SequentialInspectionStructuralInvalid("observation cites a foreign event.")
        parsed.append((event, value))
    binding = metadata["binding"]
    if any(
        event.source != MEMORY_OPERATION_EVENT_SOURCE
        or event.actor_id != metadata["agent_provider_plugin_id"]
        or value["parent_operation_id"] != metadata["invocation_id"]
        or value["capability_name"] != MEMORY_OBSERVE_CAPABILITY_NAME
        or value["selected_provider_id"] != binding["memory_observe_provider_id"]
        or value["selected_provider_plugin_id"] != binding["memory_plugin_id"]
        or value["binding_digest"] != binding["memory_observe_binding_digest"]
        or value["authority_scope_digest"] != binding["memory_observe_authority_scope_digest"]
        or value["payload_persisted"] is not False
        or value["response_data_persisted"] is not False
        or not claim_sequence < event.sequence < terminal_sequence
        for event, value in parsed
    ):
        raise SequentialInspectionStructuralInvalid("observation Memory lineage is invalid.")
    if len(parsed) == 1 and parsed[0][0].event_type != MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE:
        raise SequentialInspectionStructuralInvalid("observation outcome lacks its intent.")
    if len(parsed) == 2:
        operations = {value["operation_id"] for _event, value in parsed}
        sequences = tuple(event.sequence for event, _value in parsed)
        intent = next(
            value
            for event, value in parsed
            if event.event_type == MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE
        )
        outcome = next(
            value
            for event, value in parsed
            if event.event_type == MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE
        )
        expected_outcome_state = {
            "succeeded": "success",
            "failed": "failed",
            "outcome_unknown": "outcome_unknown",
        }[payload["observation_lane_state"]]
        if (
            len(operations) != 1
            or sequences != tuple(sorted(sequences))
            or parsed[0][0].event_type != MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE
            or parsed[1][0].event_type != MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE
            or any(outcome[field] != intent[field] for field in intent)
            or outcome["outcome_state"] != expected_outcome_state
        ):
            raise SequentialInspectionStructuralInvalid("observation Memory order is invalid.")


def _events_of_type(events: tuple[Any, ...], types: tuple[str, ...]) -> tuple[Any, ...]:
    return tuple(event for event in events if event.event_type in types)


def _sole(events: tuple[Any, ...]) -> Any | None:
    if len(events) > 1:
        raise SequentialInspectionStructuralInvalid("terminal fact is duplicated.")
    return None if not events else events[0]


def _sole_relation(relations: tuple[Relation, ...]) -> Relation | None:
    if len(relations) > 1:
        raise SequentialInspectionStructuralInvalid("Move relation is duplicated.")
    return None if not relations else relations[0]
