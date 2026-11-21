"""Read a bounded Move page once, then pass its evidence to pure role validation."""

from dataclasses import dataclass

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
from branespace.app.services.agents.runs.sequential.execution.terminal.computer_scope_integrity import (
    computer_reservation_identity,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback_contracts import (
    SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_facts import (
    SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,
    SEQUENTIAL_NATIVE_TOOL_RELATION_TYPE,
)
from branespace.kernel.domain.extensions.runtime import (
    MOVE_CREATED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
)
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.memory.memory_operations import MEMORY_RECALL_CAPABILITY_NAME
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition_facts import (
    ACQUISITION_INTENT_EVENT_TYPE,
    ACQUISITION_RELATION_TYPE,
    ACQUISITION_TERMINAL_EVENT_TYPE,
    COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE,
)
from branespace.kernel.ports.substrate.events import EventReadWindow
from branespace.kernel.ports.substrate.relations import RelationTargetWindow
from branespace.kernel.ports.tools.inspection import (
    SequentialMoveFactRows,
)


@dataclass(frozen=True)
class MoveEvidence:
    events: tuple
    relations: tuple
    runtime: tuple


_MODEL_TYPES = (
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
_CHILD_TYPES = (
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
_ROLE_TYPES = {
    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE: (_MODEL_TYPES, AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE),
    SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE: (
        (MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE, MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE),
        SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE,
    ),
    SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE: (
        (
            SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
            SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
        ),
        SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,
    ),
    COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE: (
        (ACQUISITION_INTENT_EVENT_TYPE, ACQUISITION_TERMINAL_EVENT_TYPE),
        ACQUISITION_RELATION_TYPE,
    ),
    SEQUENTIAL_WEB_SEARCH_MOVE_TYPE: (
        (SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,),
        SEQUENTIAL_NATIVE_TOOL_RELATION_TYPE,
    ),
    SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE: (
        (SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,),
        SEQUENTIAL_NATIVE_TOOL_RELATION_TYPE,
    ),
}


def inspection_move_chunks(runtime, run_id, acquired):
    """A complete short prefix already includes the evidence of end-of-inventory."""
    if acquired is not None:
        if acquired.moves:
            yield acquired.moves
        return
    count = 0
    while chunk := runtime.read_moves_for_run(run_id=run_id, after_sequence=count, limit=100):
        yield chunk
        count += len(chunk)


def read_move_evidence(storage, moves, *, invocation_id, include_runtime=False):
    """Batch independent role windows, then dependent model-child windows.

    No permission is retained and no storage owner is opened. The caller keeps
    its coherent snapshot/writer and validates the complete ordered Move prefix.
    Every original per-role limit includes its contradictory extra-row witness.
    """
    if len(moves) > 100:
        raise ValueError("selected_inspection_read_bound_exceeded")
    windows, owners, relations, relation_owners = [], [], [], []
    facts, runtime, graph = ([[] for _ in moves] for _ in range(3))
    for index, move in enumerate(moves):
        if include_runtime:
            windows.append(
                EventReadWindow(
                    (MOVE_CREATED_EVENT_TYPE, MOVE_STATE_CHANGED_EVENT_TYPE), 4, move_id=move.id
                )
            )
            owners.append((runtime, index))
        if move.move_type not in _ROLE_TYPES:
            continue  # The caller retains its existing unavailable/tool-role decision.
        kinds, relation_type = _ROLE_TYPES[move.move_type]
        if move.move_type == SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE:
            window = EventReadWindow(
                kinds,
                3,
                parent_operation_id=invocation_id,
                capability_name=MEMORY_RECALL_CAPABILITY_NAME,
            )
        else:
            window = EventReadWindow(
                kinds,
                2 if relation_type == SEQUENTIAL_NATIVE_TOOL_RELATION_TYPE else 3,
                move_id=move.id,
            )
        windows.append(window)
        owners.append((facts, index))
        if relation_type == SEQUENTIAL_NATIVE_TOOL_RELATION_TYPE:
            windows.append(
                EventReadWindow(
                    (CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,), 2, invocation_id=move.id
                )
            )
            owners.append((facts, index))
        relations.append(RelationTargetWindow("move", move.id, (relation_type,), 2))
        relation_owners.append(index)
    for (owner, index), group in zip(
        owners, storage.events.read_event_windows(tuple(windows)), strict=True
    ):
        owner[index].extend(group)
    for index, group in zip(
        relation_owners, storage.relations.read_matches(tuple(relations)), strict=True
    ):
        graph[index].extend(group)
    children, child_owners = [], []
    for index, move in enumerate(moves):
        if move.move_type != SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE:
            continue
        child_ids = dict.fromkeys(
            event.payload.get("child_model_invocation_id")
            for event in facts[index]
            if event.event_type == AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE
            and type(event.payload.get("child_model_invocation_id")) is str
        )
        for child_id in child_ids:
            children.append(EventReadWindow(_CHILD_TYPES, 4, invocation_id=child_id))
            child_owners.append(index)
    for index, group in zip(
        child_owners, storage.events.read_event_windows(tuple(children)), strict=True
    ):
        facts[index].extend(group)
    return tuple(
        MoveEvidence(tuple(events), tuple(edges), tuple(lifecycle))
        for events, edges, lifecycle in zip(facts, graph, runtime, strict=True)
    )


def move_rows(storage, move, evidence, *, prior_computer_count, prior_recall=None):
    """Consume this page's event/graph facts; Computer custody remains separately read."""
    operation, reservation = None, None
    if move.move_type == SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE:
        operation_ids = {
            event.payload.get("operation_id")
            for event in evidence.events
            if event.event_type == SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE
            and type(event.payload.get("operation_id")) is str
        }
        if len(operation_ids) == 1:
            operations = storage.sequential_computer_operations
            operation = operations.get_operation(next(iter(operation_ids)))
            if operation is not None:
                reservation = computer_reservation_identity(
                    operations.get_physical_resource_reservation(
                        operation.payload["physical_resource_lock_id"]
                    )
                )
    return SequentialMoveFactRows(
        move,
        evidence.events,
        evidence.relations,
        prior_recall,
        prior_computer_count,
        operation,
        reservation,
    )
