"""The canonical role-specific events committed with a newly running Move."""

from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_facts import (
    SEQUENTIAL_NATIVE_TOOL_EVENT_SOURCE,
    SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.ports.tools.model_start import FunctionToolModelStartCommand
from branespace.kernel.ports.tools.native_start import FunctionToolNativeStartCommand


def start_events(command, move_id, selection_id):
    if type(command) is FunctionToolModelStartCommand:
        events = (
            (
                SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
                AGENT_RUN_EVENT_SOURCE,
                command.selection_payload(move_id),
            ),
            (
                AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
                AGENT_RUN_EVENT_SOURCE,
                command.intent_payload(move_id, selection_id),
            ),
            (
                MODEL_INVOCATION_STARTED_EVENT_TYPE,
                MODEL_INVOCATION_EVENT_SOURCE,
                command.started_payload(),
            ),
        )
    elif type(command) is FunctionToolNativeStartCommand:
        events = (
            (
                SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,
                SEQUENTIAL_NATIVE_TOOL_EVENT_SOURCE,
                command.intent_payload(move_id),
            ),
        )
    else:
        raise ValueError("Unknown sequential Move intent.")
    return [
        dict(event_type=kind, source=source, actor_id=command.actor_id, payload=payload)
        for kind, source, payload in events
    ]
