"""Complete scoped candidate sets for the existing single-Move validators.

Selectors narrow acquisition, not validation. Cross-parent child references,
same-parent Memory work and orphan relation facts remain visible. Every page
belongs to the caller's original snapshot/writer; nothing is cached here.
"""

from dataclasses import replace

from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.branes import RELATION_CREATED_EVENT_TYPE
from branespace.kernel.ports.substrate.events import EventReadWindow
from branespace.kernel.services.agent_runs.fact_contracts import _AgentRunFactReadUnavailable

_PARENT_TYPES = (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
    AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,
)
_MEMORY_TYPES = (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)


def read_windows(read, windows):
    """Union overlapping windows without dropping a later contradictory page."""
    found = {}
    while windows:
        following = []
        for window, group in zip(windows, read(windows), strict=True):
            previous = window.after_sequence or 0
            if len(group) > window.limit:
                raise _AgentRunFactReadUnavailable
            for event in group:
                if event.sequence <= previous or (event.id in found and found[event.id] != event):
                    raise _AgentRunFactReadUnavailable
                previous = event.sequence
                found[event.id] = event
            if len(group) == window.limit:
                following.append(replace(window, after_sequence=previous))
        windows = tuple(following)
    return tuple(sorted(found.values(), key=lambda event: event.sequence))


def read_agent_candidates(events, *, parent, event_types):
    read = getattr(events, "read_event_windows", None)
    if read is None:
        return events.list_events_by_type(event_types=event_types)
    roots, memory_types = agent_root_windows(
        event_types,
        invocation=parent.job_metadata["agent_run_invocation_id"],
        job_id=parent.job.id,
        run_id=parent.run.id,
        move_id=parent.move.id,
        relation_locators=callable(getattr(events, "read_agent_relation_events", None)),
    )
    initial = read_windows(read, tuple(roots))
    child_ids = {
        value
        for event in initial
        if event.event_type == AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE
        and isinstance((value := event.payload.get("child_model_invocation_id")), str)
        and value
    }
    operation_ids = {
        value
        for event in initial
        if event.event_type in memory_types
        and isinstance((value := event.payload.get("operation_id")), str)
        and value
    }
    child_types = child_event_types(event_types)
    try:
        children = []
        for identity in sorted(child_ids):
            children.extend(
                (
                    EventReadWindow(
                        (AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,),
                        256,
                        child_model_invocation_id=identity,
                    ),
                    EventReadWindow(child_types, 256, invocation_id=identity),
                )
            )
        children.extend(
            EventReadWindow(memory_types, 256, operation_id=identity)
            for identity in sorted(operation_ids)
        )
    except ValueError:
        # Malformed nonempty correlations may lie outside the window contract.
        # Preserve their original diagnostic classification using the full read.
        return events.list_events_by_type(event_types=event_types)
    found = {event.id: event for event in initial}
    for event in read_windows(read, tuple(children)):
        if event.id in found and found[event.id] != event:
            raise _AgentRunFactReadUnavailable
        found[event.id] = event
    return tuple(sorted(found.values(), key=lambda event: event.sequence))


def agent_root_windows(event_types, *, invocation, job_id, run_id, move_id, relation_locators):
    parent_types = tuple(kind for kind in _PARENT_TYPES if kind in event_types)
    memory_types = tuple(kind for kind in _MEMORY_TYPES if kind in event_types)
    roots = [
        EventReadWindow(parent_types, 256, **{field: value})
        for field, value in (
            ("agent_run_invocation_id", invocation),
            ("job_id", job_id),
            ("run_id", run_id),
            ("move_id", move_id),
        )
    ]
    roots.append(
        EventReadWindow((CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,), 256, invocation_id=invocation)
    )
    if not relation_locators:
        # Compatibility readers without canonical participant locators retain
        # the complete family. Native readers acquire it after child discovery.
        roots.append(
            EventReadWindow(
                (RELATION_CREATED_EVENT_TYPE,),
                256,
                relation_type=AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
            )
        )
    if memory_types:
        roots.append(EventReadWindow(memory_types, 256, parent_operation_id=invocation))
    return tuple(roots), memory_types


def child_event_types(event_types):
    return tuple(
        kind
        for kind in event_types
        if kind not in (*_PARENT_TYPES, *_MEMORY_TYPES, RELATION_CREATED_EVENT_TYPE)
    )
