"""Bound terminal proof to the retained Run without hiding contradictory facts."""

from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRecord,
    SequentialMoveRole,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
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
from branespace.kernel.domain.memory.memory_operations import MEMORY_RECALL_CAPABILITY_NAME
from branespace.kernel.domain.models.model_invocations import MODEL_INVOCATION_STARTED_EVENT_TYPE
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition_facts import (
    ACQUISITION_INTENT_EVENT_TYPE,
    ACQUISITION_TERMINAL_EVENT_TYPE,
)

from .fact_contracts import SequentialTerminalIntegrityError, SequentialTerminalIntegrityEvents
from .fact_integrity import _FACT_EVENT_TYPES, _MODEL_TERMINAL_EVENT_TYPES

_ROOT_TYPES = (
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
    SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,
    ACQUISITION_INTENT_EVENT_TYPE,
    ACQUISITION_TERMINAL_EVENT_TYPE,
)
_MEMORY_TYPES = (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)
_CHILD_TYPES = (
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    *_MODEL_TERMINAL_EVENT_TYPES,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)


def terminal_fact_inventory(
    events: SequentialTerminalIntegrityEvents,
    *,
    records: tuple[SequentialMoveRecord, ...],
    invocation_id: str,
) -> tuple[Event, ...]:
    """Read in the caller's coherent snapshot; acknowledgements alone are insufficient."""
    retained = tuple(r for r in records if r.role is not SequentialMoveRole.TOOL_INVOCATION)
    by_id: dict[str, Event] = {}

    def include(fact: Event) -> None:
        if type(fact) is not Event or fact.event_type not in _FACT_EVENT_TYPES:
            raise SequentialTerminalIntegrityError("retained Move fact is unavailable.")
        previous = by_id.setdefault(fact.id, fact)
        if previous != fact:
            raise SequentialTerminalIntegrityError("retained Move fact changed.")

    # At most two root facts per retained Move; one Recall contributes at most
    # two parent facts. Keep an extra witness, including when no Move claimed it.
    for fact in _correlated_inventory(
        events, event_types=_ROOT_TYPES, maximum=2 * len(retained), invocation_id=invocation_id
    ):
        include(fact)
    for fact in _correlated_inventory(
        events,
        event_types=_MEMORY_TYPES,
        maximum=2,
        parent_operation_id=invocation_id,
        capability_name=MEMORY_RECALL_CAPABILITY_NAME,
    ):
        include(fact)
    for record in retained:
        if record.terminal is None:
            raise SequentialTerminalIntegrityError("terminal Move lacks lifecycle evidence.")
        for event_id in (*record.intent.event_ids, *record.terminal.terminal_event_ids):
            fact = by_id.get(event_id) or events.get_event(event_id)
            if fact is None or fact.id != event_id:
                raise SequentialTerminalIntegrityError("retained Move fact is unavailable.")
            include(fact)
        if record.role is SequentialMoveRole.MODEL_INFERENCE:
            intent = by_id[record.intent.intent_event_id]
            child_id = intent.payload.get("child_model_invocation_id")
            if type(child_id) is not str or not child_id or child_id != child_id.strip():
                raise SequentialTerminalIntegrityError("model child identity is invalid.")
            for fact in _correlated_inventory(
                events, event_types=_CHILD_TYPES, maximum=3, invocation_id=child_id
            ):
                include(fact)
        elif record.role in {SequentialMoveRole.IMAGE_GENERATION, SequentialMoveRole.WEB_SEARCH}:
            for fact in _correlated_inventory(
                events,
                event_types=(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,),
                maximum=1,
                invocation_id=record.move.id,
            ):
                include(fact)
    return tuple(sorted(by_id.values(), key=lambda fact: fact.sequence))


def _correlated_inventory(
    events: SequentialTerminalIntegrityEvents,
    *,
    event_types: tuple[str, ...],
    maximum: int,
    invocation_id: str | None = None,
    parent_operation_id: str | None = None,
    capability_name: str | None = None,
) -> tuple[Event, ...]:
    collected: list[Event] = []
    after_sequence = 0
    while True:
        limit = min(256, maximum + 1 - len(collected))
        batch = events.list_events_by_type(
            event_types=event_types,
            invocation_id=invocation_id,
            parent_operation_id=parent_operation_id,
            capability_name=capability_name,
            after_sequence=after_sequence,
            limit=limit,
        )
        if len(batch) > limit:
            raise SequentialTerminalIntegrityError("fact inventory exceeds its read bound.")
        for fact in batch:
            if fact.sequence <= after_sequence:
                raise SequentialTerminalIntegrityError("fact inventory order is invalid.")
            after_sequence = fact.sequence
            collected.append(fact)
        if len(collected) > maximum:
            raise SequentialTerminalIntegrityError("Move fact cardinality exceeds its bound.")
        if len(batch) < limit:
            return tuple(collected)
