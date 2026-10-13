"""Exact role evidence through one selected persistence session."""

from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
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
from branespace.kernel.ports.tools.inspection import (
    SequentialMoveFactRows,
)


def model_rows(storage, move, *, prior_computer_count, prior_recall=None):
    if move.move_type != SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE:
        raise ValueError("selected_inspection_model_type_invalid")
    outer = storage.events.list_events_by_type(
        event_types=(
            SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
            AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
        ),
        move_id=move.id,
        limit=3,
    )
    child_ids = {
        event.payload.get("child_model_invocation_id")
        for event in outer
        if event.event_type == AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE
        and type(event.payload.get("child_model_invocation_id")) is str
    }
    children = tuple(
        event
        for child_id in child_ids
        for event in storage.events.list_events_by_type(
            event_types=(
                MODEL_INVOCATION_STARTED_EVENT_TYPE,
                MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                MODEL_INVOCATION_FAILED_EVENT_TYPE,
                MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
                CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            ),
            invocation_id=child_id,
            limit=4,
        )
    )
    relations = storage.relations.list_relations_for_target_by_types(
        target_type="move",
        target_id=move.id,
        relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
        limit=2,
    )
    return SequentialMoveFactRows(
        move, (*outer, *children), relations, prior_recall, prior_computer_count
    )


def memory_rows(storage, move, *, invocation_id, prior_computer_count):
    facts = storage.events.list_events_by_type(
        event_types=(
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
        ),
        parent_operation_id=invocation_id,
        capability_name=MEMORY_RECALL_CAPABILITY_NAME,
        limit=3,
    )
    relations = storage.relations.list_relations_for_target_by_types(
        target_type="move",
        target_id=move.id,
        relation_types=(SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE,),
        limit=2,
    )
    return SequentialMoveFactRows(move, facts, relations, None, prior_computer_count)


def native_rows(storage, move, *, prior_computer_count):
    """Read exact native facts, retaining an extra witness for duplicate rejection."""
    intents = storage.events.list_events_by_type(
        event_types=(SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,), move_id=move.id, limit=2
    )
    traces = storage.events.list_events_by_type(
        event_types=(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,),
        invocation_id=move.id,
        limit=2,
    )
    relations = storage.relations.list_relations_for_target_by_types(
        target_type="move",
        target_id=move.id,
        relation_types=(SEQUENTIAL_NATIVE_TOOL_RELATION_TYPE,),
        limit=2,
    )
    return SequentialMoveFactRows(move, (*intents, *traces), relations, None, prior_computer_count)


def computer_rows(storage, move, *, prior_computer_count):
    facts = storage.events.list_events_by_type(
        event_types=(
            SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
            SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
        ),
        move_id=move.id,
        limit=3,
    )
    operation_ids = {
        event.payload.get("operation_id")
        for event in facts
        if event.event_type == SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE
        and type(event.payload.get("operation_id")) is str
    }
    operation, reservation = None, None
    if len(operation_ids) == 1:
        operations = storage.sequential_computer_operations
        operation = operations.get_operation(next(iter(operation_ids)))
        if operation is not None:
            reservation = computer_reservation_identity(
                operations.get_physical_resource_reservation(
                    operation.payload["physical_resource_lock_id"]
                )
            )
    relations = storage.relations.list_relations_for_target_by_types(
        target_type="move",
        target_id=move.id,
        relation_types=(SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,),
        limit=2,
    )
    return SequentialMoveFactRows(
        move, facts, relations, None, prior_computer_count, operation, reservation
    )
