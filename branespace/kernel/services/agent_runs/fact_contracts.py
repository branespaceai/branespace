"""Shared contracts and pure helpers for strict agent-run fact classification."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_model_inference_relation_participants,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.kernel.domain.extensions.runtime import (
    Job,
    Move,
    Run,
)
from branespace.kernel.domain.substrate.branes import (
    BraneValidationError,
    Relation,
    RelationParticipant,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.relations import RelationTargetWindow

BOUND_MODEL_PROVENANCE_INVALID_REASON = "bound_model_provenance_invalid"

MEMORY_SELECTION_PROVENANCE_INVALID_REASON = "memory_selection_provenance_invalid"

AGENT_RUN_INTERRUPTED_REASON = "agent_run_interrupted"

AGENT_RUN_COMPLETED_REASON = "agent_run_completed"

AGENT_RUN_FACTS_UNAVAILABLE_REASON = "agent_run_facts_unavailable"


class _AgentRunFactReadUnavailable(RuntimeError):
    """Raised internally when a durable read cannot prove either validity or corruption."""


class AgentRunEventReader(Protocol):
    def list_events_by_type(self, *, event_types: tuple[str, ...]) -> tuple[Event, ...]: ...

    def get_event(self, event_id: str) -> Event | None: ...


class AgentRunRelationReader(Protocol):
    def list_relations_for_target_by_types(
        self,
        *,
        target_type: str,
        target_id: str,
        relation_types: Sequence[str],
        limit: int,
    ) -> tuple[Relation, ...]: ...


@dataclass(frozen=True, slots=True)
class AgentRunFactValidationResult:
    validation_state: str
    reason_code: str
    errors: tuple[str, ...]
    job: Job | None = None
    run: Run | None = None
    move: Move | None = None
    agent_run_invocation_id: str | None = None
    child_model_invocation_id: str | None = None
    intent_event: Event | None = None
    started_event: Event | None = None
    terminal_event: Event | None = None
    child_trace_event: Event | None = None
    memory_recall_events: tuple[Event, ...] = ()
    memory_selection_event: Event | None = None
    relation: Relation | None = None
    relation_source_event: Event | None = None
    outer_trace_event: Event | None = None
    failure_closure_event: Event | None = None

    @property
    def is_valid(self) -> bool:
        return self.validation_state in {"interrupted", "completed", "failed"}


@dataclass(frozen=True, slots=True)
class AgentRunLifecycleIdentity:
    agent_run_invocation_id: str
    job_id: str
    run_id: str
    move_id: str

    def __post_init__(self) -> None:
        for value in (
            self.agent_run_invocation_id,
            self.job_id,
            self.run_id,
            self.move_id,
        ):
            if not isinstance(value, str) or not value or value != value.strip():
                raise ValueError("agent run lifecycle identities must be non-empty text.")


@dataclass(frozen=True, slots=True)
class CapturedAgentRunChildFacts:
    child_model_invocation_id: str | None
    attempt_state: str | None
    provider_invocation_state: str | None
    intent_event: Event | None = None
    started_event: Event | None = None
    terminal_event: Event | None = None
    trace_event: Event | None = None

    @property
    def complete(self) -> bool:
        return all(
            event is not None
            for event in (
                self.intent_event,
                self.started_event,
                self.terminal_event,
                self.trace_event,
            )
        )

    @property
    def events(self) -> tuple[Event | None, Event | None, Event | None, Event | None]:
        return (
            self.intent_event,
            self.started_event,
            self.terminal_event,
            self.trace_event,
        )


@dataclass(frozen=True, slots=True)
class AgentRunTerminalEligibility:
    state: str
    child_provenance_invalid: bool = False
    memory_selection_provenance_invalid: bool = False

    def __post_init__(self) -> None:
        if self.state not in {"eligible", "structural_invalid", "unavailable"}:
            raise ValueError("agent run terminal eligibility state is unsupported.")
        if type(self.child_provenance_invalid) is not bool:
            raise ValueError("child_provenance_invalid must be a boolean.")
        if type(self.memory_selection_provenance_invalid) is not bool:
            raise ValueError("memory_selection_provenance_invalid must be a boolean.")
        if self.state != "eligible" and (
            self.child_provenance_invalid or self.memory_selection_provenance_invalid
        ):
            raise ValueError("only eligible terminal facts can carry invalid provenance.")


class AgentRunRelationTargetAlreadyUsed(RuntimeError):
    """Raised when an ADR-116 relation participant already belongs to the relation type."""


def classify_agent_run_terminal_eligibility(
    facts: AgentRunFactValidationResult,
    *,
    identity: AgentRunLifecycleIdentity,
) -> AgentRunTerminalEligibility:
    if facts.validation_state == "invalid":
        if facts.reason_code == BOUND_MODEL_PROVENANCE_INVALID_REASON:
            child_invalid = True
            memory_selection_invalid = False
        elif facts.reason_code == MEMORY_SELECTION_PROVENANCE_INVALID_REASON:
            child_invalid = False
            memory_selection_invalid = True
        else:
            return AgentRunTerminalEligibility(state="structural_invalid")
    elif (
        facts.validation_state == "interrupted"
        and facts.reason_code == AGENT_RUN_INTERRUPTED_REASON
    ):
        child_invalid = False
        memory_selection_invalid = False
    else:
        return AgentRunTerminalEligibility(state="unavailable")

    if (
        facts.job is None
        or facts.run is None
        or facts.move is None
        or facts.job.id != identity.job_id
        or facts.run.id != identity.run_id
        or facts.move.id != identity.move_id
        or facts.agent_run_invocation_id != identity.agent_run_invocation_id
    ):
        return AgentRunTerminalEligibility(state="structural_invalid")
    return AgentRunTerminalEligibility(
        state="eligible",
        child_provenance_invalid=child_invalid,
        memory_selection_provenance_invalid=memory_selection_invalid,
    )


def canonical_captured_child_facts_match(
    facts: AgentRunFactValidationResult,
    captured: CapturedAgentRunChildFacts,
    *,
    require_success: bool = False,
) -> bool:
    if type(require_success) is not bool or not captured.complete:
        return False
    if (
        captured.child_model_invocation_id is None
        or facts.child_model_invocation_id != captured.child_model_invocation_id
    ):
        return False
    durable_events = (
        facts.intent_event,
        facts.started_event,
        facts.terminal_event,
        facts.child_trace_event,
    )
    if any(
        durable is None
        or captured_event is None
        or durable.id != captured_event.id
        or durable.sequence != captured_event.sequence
        for durable, captured_event in zip(durable_events, captured.events, strict=True)
    ):
        return False
    return not require_success or (
        captured.attempt_state == "succeeded" and captured.provider_invocation_state == "succeeded"
    )


def captured_child_facts_contradict_durable(
    facts: AgentRunFactValidationResult,
    captured: CapturedAgentRunChildFacts | None,
) -> bool:
    durable_events = (
        facts.intent_event,
        facts.started_event,
        facts.terminal_event,
        facts.child_trace_event,
    )
    if captured is None:
        return any(event is not None for event in durable_events)
    if any(
        (durable is None) is not (captured_event is None)
        for durable, captured_event in zip(durable_events, captured.events, strict=True)
    ):
        return True
    if any(
        durable is not None
        and captured_event is not None
        and (durable.id != captured_event.id or durable.sequence != captured_event.sequence)
        for durable, captured_event in zip(durable_events, captured.events, strict=True)
    ):
        return True
    return (
        facts.intent_event is not None
        and facts.child_model_invocation_id != captured.child_model_invocation_id
    )


def agent_run_model_relation_participants_from_captured(
    *,
    move_id: str,
    captured: CapturedAgentRunChildFacts,
) -> tuple[RelationParticipant, ...]:
    if not captured.complete:
        raise ValueError("bound model attempt facts are incomplete.")
    assert captured.intent_event is not None
    assert captured.started_event is not None
    assert captured.terminal_event is not None
    assert captured.trace_event is not None
    return agent_run_model_inference_relation_participants(
        move_id=move_id,
        model_inference_intent_event_id=captured.intent_event.id,
        model_invocation_started_event_id=captured.started_event.id,
        model_invocation_terminal_event_id=captured.terminal_event.id,
        model_inference_trace_event_id=captured.trace_event.id,
    )


def agent_run_terminal_readback_matches(
    facts: AgentRunFactValidationResult,
    *,
    identity: AgentRunLifecycleIdentity,
    expected_state: str,
    expected_failure_reason: str | None,
) -> bool:
    if (
        facts.validation_state != expected_state
        or facts.job is None
        or facts.run is None
        or facts.move is None
        or facts.job.id != identity.job_id
        or facts.run.id != identity.run_id
        or facts.move.id != identity.move_id
        or facts.agent_run_invocation_id != identity.agent_run_invocation_id
    ):
        return False
    if expected_state == "failed":
        return facts.reason_code == expected_failure_reason
    return expected_failure_reason is None


def agent_run_initialized_prefix_matches(
    facts: AgentRunFactValidationResult,
    *,
    identity: AgentRunLifecycleIdentity,
) -> bool:
    return (
        facts.validation_state == "interrupted"
        and facts.reason_code == AGENT_RUN_INTERRUPTED_REASON
        and facts.job is not None
        and facts.run is not None
        and facts.move is not None
        and facts.job.id == identity.job_id
        and facts.run.id == identity.run_id
        and facts.move.id == identity.move_id
        and facts.agent_run_invocation_id == identity.agent_run_invocation_id
        and facts.child_model_invocation_id is None
        and facts.intent_event is None
        and facts.started_event is None
        and facts.terminal_event is None
        and facts.child_trace_event is None
        and not facts.memory_recall_events
        and facts.memory_selection_event is None
        and facts.relation is None
        and facts.outer_trace_event is None
        and facts.failure_closure_event is None
    )


def agent_run_memory_selection_prefix_matches(
    facts: AgentRunFactValidationResult,
    *,
    identity: AgentRunLifecycleIdentity,
    expected_selection_event: Event | None,
) -> bool:
    """Match the exact running prefix immediately around Memory selection."""

    if expected_selection_event is not None and type(expected_selection_event) is not Event:
        return False
    selection_matches = (
        facts.memory_selection_event is None
        if expected_selection_event is None
        else facts.memory_selection_event == expected_selection_event
    )
    return (
        facts.validation_state == "interrupted"
        and facts.reason_code == AGENT_RUN_INTERRUPTED_REASON
        and not facts.errors
        and facts.job is not None
        and facts.run is not None
        and facts.move is not None
        and facts.job.id == identity.job_id
        and facts.run.id == identity.run_id
        and facts.move.id == identity.move_id
        and facts.agent_run_invocation_id == identity.agent_run_invocation_id
        and facts.job.payload.get("execution_profile") == AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE
        and facts.move.payload.get("execution_profile") == AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE
        and facts.child_model_invocation_id is None
        and facts.intent_event is None
        and facts.started_event is None
        and facts.terminal_event is None
        and facts.child_trace_event is None
        and selection_matches
        and facts.relation is None
        and facts.relation_source_event is None
        and facts.outer_trace_event is None
        and facts.failure_closure_event is None
    )


def agent_run_relation_windows(relations, targets, *, limit):
    """Acquire each target's original window in one snapshot. Keep unbounded diagnostics."""
    kinds = (AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,)
    targets = tuple(targets)
    batch = getattr(type(relations), "read_matches", None)
    if callable(batch) and len(targets) > 1:
        bounded = min(limit, 101)
        selectors = tuple(RelationTargetWindow(kind, key, kinds, bounded) for kind, key in targets)
        try:
            pages = relations.read_matches(selectors)
        except BraneValidationError:
            # Preserve the scalar validator's short-circuit order on damaged rows.
            pass
        else:
            for (kind, key), page in zip(targets, pages, strict=True):
                if limit > bounded and len(page) == bounded:
                    page = relations.list_relations_for_target_by_types(
                        target_type=kind, target_id=key, relation_types=kinds, limit=limit
                    )
                yield page
            return
    for kind, key in targets:
        yield relations.list_relations_for_target_by_types(
            target_type=kind, target_id=key, relation_types=kinds, limit=limit
        )


def require_agent_run_relation_targets_unused(
    relations: AgentRunRelationReader,
    *,
    participants: Sequence[RelationParticipant],
) -> None:
    targets = (
        (participant.target_type.value, participant.target_id) for participant in participants
    )
    for existing in agent_run_relation_windows(relations, targets, limit=2):
        if existing:
            raise AgentRunRelationTargetAlreadyUsed("agent run relation target is already used.")


def _event_exact(
    event: Event,
    *,
    event_type: str,
    source: str,
    actor_id: str | None,
    payload: Mapping[str, Any],
) -> bool:
    return (
        event.event_type == event_type
        and event.source == source
        and event.actor_id == actor_id
        and event.payload == payload
    )


def _strictly_increasing(events: Sequence[Event]) -> bool:
    return all(
        left.sequence < right.sequence for left, right in zip(events, events[1:], strict=False)
    )


def _exact_count_error(label: str, actual: int, expected: int = 1) -> str:
    return f"{label} count must be exactly {expected}; found {actual}."


def _deduplicate(errors: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(errors))
