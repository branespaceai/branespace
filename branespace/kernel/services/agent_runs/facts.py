"""Strict ADR-116 durable-fact classification through kernel ports."""

from __future__ import annotations

from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
    AGENT_RUN_LIFECYCLE_INVALID_REASON,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.branes import RELATION_CREATED_EVENT_TYPE
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.extensions.runtime import RuntimeStore
from branespace.kernel.services.agent_runs.child_facts import (
    _MODEL_TERMINAL_EVENT_TYPES,
    _memory_selection_errors,
    _read_child_facts,
)
from branespace.kernel.services.agent_runs.child_facts import (
    strict_child_trace_result_semantic_errors as strict_child_trace_result_semantic_errors,
)
from branespace.kernel.services.agent_runs.event_candidates import read_agent_candidates
from branespace.kernel.services.agent_runs.fact_contracts import (
    AGENT_RUN_COMPLETED_REASON as AGENT_RUN_COMPLETED_REASON,
)
from branespace.kernel.services.agent_runs.fact_contracts import (
    AGENT_RUN_FACTS_UNAVAILABLE_REASON as AGENT_RUN_FACTS_UNAVAILABLE_REASON,
)
from branespace.kernel.services.agent_runs.fact_contracts import (
    AGENT_RUN_INTERRUPTED_REASON as AGENT_RUN_INTERRUPTED_REASON,
)
from branespace.kernel.services.agent_runs.fact_contracts import (
    BOUND_MODEL_PROVENANCE_INVALID_REASON as BOUND_MODEL_PROVENANCE_INVALID_REASON,
)
from branespace.kernel.services.agent_runs.fact_contracts import (
    MEMORY_SELECTION_PROVENANCE_INVALID_REASON as MEMORY_SELECTION_PROVENANCE_INVALID_REASON,
)
from branespace.kernel.services.agent_runs.fact_contracts import (
    AgentRunEventReader,
    AgentRunRelationReader,
    _AgentRunFactReadUnavailable,
)
from branespace.kernel.services.agent_runs.fact_contracts import (
    AgentRunFactValidationResult as AgentRunFactValidationResult,
)
from branespace.kernel.services.agent_runs.fact_contracts import (
    AgentRunLifecycleIdentity as AgentRunLifecycleIdentity,
)
from branespace.kernel.services.agent_runs.fact_contracts import (
    AgentRunRelationTargetAlreadyUsed as AgentRunRelationTargetAlreadyUsed,
)
from branespace.kernel.services.agent_runs.fact_contracts import (
    AgentRunTerminalEligibility as AgentRunTerminalEligibility,
)
from branespace.kernel.services.agent_runs.fact_contracts import (
    CapturedAgentRunChildFacts as CapturedAgentRunChildFacts,
)
from branespace.kernel.services.agent_runs.fact_contracts import (
    agent_run_initialized_prefix_matches as agent_run_initialized_prefix_matches,
)
from branespace.kernel.services.agent_runs.fact_contracts import (
    agent_run_memory_selection_prefix_matches as agent_run_memory_selection_prefix_matches,
)
from branespace.kernel.services.agent_runs.fact_contracts import (
    agent_run_model_relation_participants_from_captured as agent_run_model_relation_participants_from_captured,
)
from branespace.kernel.services.agent_runs.fact_contracts import (
    agent_run_terminal_readback_matches as agent_run_terminal_readback_matches,
)
from branespace.kernel.services.agent_runs.fact_contracts import (
    canonical_captured_child_facts_match as canonical_captured_child_facts_match,
)
from branespace.kernel.services.agent_runs.fact_contracts import (
    captured_child_facts_contradict_durable as captured_child_facts_contradict_durable,
)
from branespace.kernel.services.agent_runs.fact_contracts import (
    classify_agent_run_terminal_eligibility as classify_agent_run_terminal_eligibility,
)
from branespace.kernel.services.agent_runs.fact_contracts import (
    require_agent_run_relation_targets_unused as require_agent_run_relation_targets_unused,
)
from branespace.kernel.services.agent_runs.memory_facts import _read_memory_aware_prefix_facts
from branespace.kernel.services.agent_runs.parent_facts import (
    _read_parent_facts,
)
from branespace.kernel.services.agent_runs.terminal_shapes import (
    _failure_closure_candidates,
    _invalid_from_parent,
    _invalid_result,
    _outer_trace_candidates,
    _read_relation_facts,
    _result_from_facts,
    _running_structural_errors,
    _unavailable_result,
    _validate_completed_shape,
    _validate_failed_shape,
)

_MODEL_ONLY_AGENT_FACT_EVENT_TYPES = (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    *_MODEL_TERMINAL_EVENT_TYPES,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    RELATION_CREATED_EVENT_TYPE,
)

_MEMORY_AWARE_AGENT_FACT_EVENT_TYPES = (
    *_MODEL_ONLY_AGENT_FACT_EVENT_TYPES,
    AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)


def validate_agent_run_facts(
    *,
    runtime: RuntimeStore,
    events: AgentRunEventReader,
    relations: AgentRunRelationReader,
    job_id: str,
    locator=None,
) -> AgentRunFactValidationResult:
    """Read and strictly classify one durable ADR-116 operation without writes."""

    try:
        return _classify_agent_run_facts(
            runtime=runtime,
            events=events,
            relations=relations,
            job_id=job_id,
            locator=locator,
        )
    except _AgentRunFactReadUnavailable:
        return _unavailable_result()


def single_move_window_selectors(locator):
    from branespace.kernel.services.agent_runs.parent_facts import (
        _runtime_windows,
        agent_root_windows,
        child_event_types,
    )

    roots, _ = agent_root_windows(
        _MODEL_ONLY_AGENT_FACT_EVENT_TYPES,
        invocation=locator.agent_run_invocation_id,
        job_id=locator.job_id,
        run_id=locator.run_id,
        move_id=locator.move_id,
        relation_locators=True,
    )
    return (
        roots,
        _runtime_windows(locator.job_id, locator.run_id, locator.move_id),
        child_event_types(_MODEL_ONLY_AGENT_FACT_EVENT_TYPES),
    )


def classify_single_move_evidence(locator, evidence):
    """Classify a complete, unique native path and its canonical records without further reads."""
    from branespace.kernel.ports.extensions.runtime import SingleMoveRows

    parent, candidates = evidence
    if (
        type(locator) is not AgentRunLifecycleIdentity
        or type(parent) is not SingleMoveRows
        or parent.job is None
        or parent.run is None
        or parent.move is None
        or (parent.job.id, parent.run.id, parent.move.id)
        != (locator.job_id, locator.run_id, locator.move_id)
        or parent.unique_invocation_id != locator.agent_run_invocation_id
        or parent.job.payload.get("agent_run_invocation_id") != parent.unique_invocation_id
        or parent.job.payload.get("execution_profile") == AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE
        or candidates is NotImplemented
    ):
        return NotImplemented
    try:
        return _classify_agent_run_facts(
            runtime=None,
            events=None,
            relations=None,
            job_id=locator.job_id,
            locator=locator,
            acquired=evidence,
        )
    except _AgentRunFactReadUnavailable:
        return NotImplemented


def _classify_agent_run_facts(
    *,
    runtime: RuntimeStore,
    events: AgentRunEventReader,
    relations: AgentRunRelationReader,
    job_id: str,
    locator=None,
    acquired=None,
) -> AgentRunFactValidationResult:

    parent, parent_errors = _read_parent_facts(
        runtime=runtime,
        events=events,
        job_id=job_id,
        relations=relations,
        model_event_types=_MODEL_ONLY_AGENT_FACT_EVENT_TYPES,
        locator=locator,
        acquired=acquired,
    )
    if parent is None:
        return _invalid_result(reason_code=AGENT_RUN_LIFECYCLE_INVALID_REASON, errors=parent_errors)

    all_events = (
        parent.agent_events
        if parent.agent_events is not None
        else _read_agent_events(events, parent=parent)
    )

    memory_prefix = _read_memory_aware_prefix_facts(parent=parent, all_events=all_events)
    child = _read_child_facts(
        parent=parent,
        all_events=all_events,
        memory_prefix=memory_prefix,
    )
    outer_candidates = _outer_trace_candidates(parent=parent, all_events=all_events)
    closure_candidates = _failure_closure_candidates(parent=parent, all_events=all_events)
    relation_facts = _read_relation_facts(
        parent=parent,
        child=child,
        memory_prefix=memory_prefix,
        events=events,
        relations=relations,
        all_events=all_events,
    )
    if relation_facts.errors:
        return _invalid_from_parent(
            parent,
            *relation_facts.errors,
            child=child,
            memory_prefix=memory_prefix,
        )

    if parent.durable_state == "running":
        structural_errors = _running_structural_errors(
            outer_candidates=outer_candidates,
            closure_candidates=closure_candidates,
            relation_facts=relation_facts,
        )
        if structural_errors:
            return _invalid_from_parent(
                parent,
                *structural_errors,
                child=child,
                memory_prefix=memory_prefix,
            )
        memory_errors = _memory_selection_errors(
            parent=parent,
            memory_prefix=memory_prefix,
            child=child,
        )
        if memory_errors:
            return _invalid_from_parent(
                parent,
                *memory_errors,
                reason_code=MEMORY_SELECTION_PROVENANCE_INVALID_REASON,
                child=child,
                memory_prefix=memory_prefix,
            )
        if child.errors:
            return _invalid_from_parent(
                parent,
                *child.errors,
                reason_code=BOUND_MODEL_PROVENANCE_INVALID_REASON,
                child=child,
                memory_prefix=memory_prefix,
            )
        return _result_from_facts(
            validation_state="interrupted",
            reason_code=AGENT_RUN_INTERRUPTED_REASON,
            parent=parent,
            child=child,
            relation_facts=relation_facts,
            memory_prefix=memory_prefix,
        )

    if parent.durable_state == "completed":
        return _validate_completed_shape(
            parent=parent,
            child=child,
            outer_candidates=outer_candidates,
            closure_candidates=closure_candidates,
            relation_facts=relation_facts,
            memory_prefix=memory_prefix,
        )

    return _validate_failed_shape(
        parent=parent,
        child=child,
        outer_candidates=outer_candidates,
        closure_candidates=closure_candidates,
        relation_facts=relation_facts,
        memory_prefix=memory_prefix,
    )


def validate_agent_run_running_prefix(
    *,
    runtime: RuntimeStore,
    events: AgentRunEventReader,
    relations: AgentRunRelationReader,
    job_id: str,
    locator=None,
) -> AgentRunFactValidationResult:
    result = validate_agent_run_facts(
        runtime=runtime,
        events=events,
        relations=relations,
        job_id=job_id,
        locator=locator,
    )
    if result.validation_state in {"interrupted", "invalid", "unavailable"}:
        return result
    return AgentRunFactValidationResult(
        validation_state="invalid",
        reason_code=AGENT_RUN_LIFECYCLE_INVALID_REASON,
        errors=("agent lifecycle is already terminal.",),
        job=result.job,
        run=result.run,
        move=result.move,
        agent_run_invocation_id=result.agent_run_invocation_id,
        child_model_invocation_id=result.child_model_invocation_id,
        intent_event=result.intent_event,
        started_event=result.started_event,
        terminal_event=result.terminal_event,
        child_trace_event=result.child_trace_event,
        memory_recall_events=result.memory_recall_events,
        memory_selection_event=result.memory_selection_event,
        relation=result.relation,
        relation_source_event=result.relation_source_event,
        outer_trace_event=result.outer_trace_event,
        failure_closure_event=result.failure_closure_event,
    )


def _read_agent_events(
    events: AgentRunEventReader,
    *,
    parent,
) -> tuple[Event, ...]:
    event_types = (
        _MEMORY_AWARE_AGENT_FACT_EVENT_TYPES
        if parent.execution_profile == AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE
        else _MODEL_ONLY_AGENT_FACT_EVENT_TYPES
    )
    try:
        return read_agent_candidates(events, parent=parent, event_types=event_types)
    except Exception as exc:
        # Acquisition failure is unavailable, not evidence of parent corruption.
        raise _AgentRunFactReadUnavailable from exc
