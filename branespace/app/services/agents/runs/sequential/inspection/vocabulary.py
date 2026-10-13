"""Logical event and relation vocabulary for native Run diagnostics."""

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
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE,
    SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback_contracts import (
    SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
    SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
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
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.ports.tools.inspection import SequentialInspectionVocabulary

SEQUENTIAL_INSPECTION_VOCABULARY = SequentialInspectionVocabulary(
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
