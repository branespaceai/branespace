"""Bound terminal proof to the retained Run without hiding contradictory facts."""

from dataclasses import replace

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
from branespace.kernel.ports.substrate.events import EventReadWindow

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
    root, memory = _correlated_inventories(
        events,
        (
            (2 * len(retained), EventReadWindow(_ROOT_TYPES, 256, invocation_id=invocation_id)),
            (
                2,
                EventReadWindow(
                    _MEMORY_TYPES,
                    256,
                    parent_operation_id=invocation_id,
                    capability_name=MEMORY_RECALL_CAPABILITY_NAME,
                ),
            ),
        ),
    )
    for fact in (*root, *memory):
        include(fact)
    missing = {}
    for record in retained:
        if record.terminal is None:
            raise SequentialTerminalIntegrityError("terminal Move lacks lifecycle evidence.")
        for event_id in (*record.intent.event_ids, *record.terminal.terminal_event_ids):
            if event_id not in by_id:
                missing[event_id] = None
    identities = tuple(missing)
    for event_id, fact in zip(identities, events.get_events(identities), strict=True):
        if fact is None or fact.id != event_id:
            raise SequentialTerminalIntegrityError("retained Move fact is unavailable.")
        include(fact)
    children = []
    for record in retained:
        if record.role is SequentialMoveRole.MODEL_INFERENCE:
            intent = by_id[record.intent.intent_event_id]
            child_id = intent.payload.get("child_model_invocation_id")
            if type(child_id) is not str or not child_id or child_id != child_id.strip():
                raise SequentialTerminalIntegrityError("model child identity is invalid.")
            children.append((3, EventReadWindow(_CHILD_TYPES, 256, invocation_id=child_id)))
        elif record.role in {SequentialMoveRole.IMAGE_GENERATION, SequentialMoveRole.WEB_SEARCH}:
            children.append(
                (
                    1,
                    EventReadWindow(
                        (CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,),
                        256,
                        invocation_id=record.move.id,
                    ),
                )
            )
    for group in _correlated_inventories(events, tuple(children)):
        for fact in group:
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
    return _correlated_inventories(
        events,
        (
            (
                maximum,
                EventReadWindow(
                    event_types,
                    256,
                    invocation_id=invocation_id,
                    parent_operation_id=parent_operation_id,
                    capability_name=capability_name,
                ),
            ),
        ),
    )[0]


def _correlated_inventories(events, requests):
    """Read independent inventories together, retaining every extra-row witness."""
    collected = [[] for _ in requests]
    pending = tuple(range(len(requests)))
    while pending:
        windows = tuple(
            requests[index][1]
            if requests[index][0] is None
            else replace(
                requests[index][1],
                limit=min(256, requests[index][0] + 1 - len(collected[index])),
                after_sequence=collected[index][-1].sequence if collected[index] else 0,
            )
            for index in pending
        )
        groups = events.read_event_windows(windows)
        remaining = []
        for index, window, batch in zip(pending, windows, groups, strict=True):
            if len(batch) > window.limit:
                raise SequentialTerminalIntegrityError("fact inventory exceeds its read bound.")
            after_sequence = window.after_sequence or 0
            for fact in batch:
                if fact.sequence <= after_sequence:
                    raise SequentialTerminalIntegrityError("fact inventory order is invalid.")
                after_sequence = fact.sequence
                collected[index].append(fact)
            if requests[index][0] is None:
                continue  # A fixed window retains overflow for its existing validator.
            if len(collected[index]) > requests[index][0]:
                raise SequentialTerminalIntegrityError("Move fact cardinality exceeds its bound.")
            if len(batch) == window.limit:
                remaining.append(index)
        pending = tuple(remaining)
    return tuple(tuple(group) for group in collected)
