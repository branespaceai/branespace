"""Storage-independent validation of retained Move fact rows."""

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
from branespace.app.services.agents.runs.sequential.execution.terminal.fact_integrity import (
    SequentialTerminalIntegrityError,
    require_sequential_inspection_move_facts,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_facts import (
    SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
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
from branespace.kernel.ports.tools.inspection import SequentialMoveFactRows

from .inspection import (
    SequentialInspectionStructuralInvalid,
    SequentialMoveInspectionEvidence,
)


def _move_evidence(
    bundle: SequentialMoveFactRows,
    *,
    metadata: Any,
    delegation: SequentialRunDelegation,
) -> SequentialMoveInspectionEvidence:
    if type(bundle) is not SequentialMoveFactRows:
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


def _events_of_type(events: tuple[Any, ...], types: tuple[str, ...]) -> tuple[Any, ...]:
    return tuple(event for event in events if event.event_type in types)


def _sole_relation(relations: tuple[Relation, ...]) -> Relation | None:
    if len(relations) > 1:
        raise SequentialInspectionStructuralInvalid("Move relation is duplicated.")
    return None if not relations else relations[0]
