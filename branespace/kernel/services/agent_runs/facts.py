"""Strict ADR-116 durable-fact classification through kernel ports."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from branespace.kernel.domain.agent_runs import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
    AGENT_RUN_FAILURE_REASON_PRECEDENCE,
    AGENT_RUN_INVOKE_COMMAND,
    AGENT_RUN_JOB_TYPE,
    AGENT_RUN_LIFECYCLE_INVALID_REASON,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_RELATION_SCHEMA_VERSION,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
    AGENT_RUN_MOVE_TYPE,
    AGENT_RUN_RISK_CLASS,
    AgentRunContractValidationError,
    AgentRunInitiator,
    agent_run_failure_closure_payload_for_initiator,
    agent_run_model_inference_intent_payload_for_initiator,
    agent_run_model_inference_relation_participants,
    parse_agent_run_failure_closure_payload,
    parse_agent_run_job_metadata_payload,
    parse_agent_run_model_inference_intent_payload,
    parse_agent_run_move_metadata_payload,
    validate_agent_run_model_inference_relation,
)
from branespace.kernel.domain.branes import (
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
    BraneValidationError,
    Relation,
    RelationParticipant,
    RelationTargetType,
    relation_participants_payload,
)
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
    CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON,
    CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON,
    CAPABILITY_INVOCATION_SUCCEEDED_REASON,
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    CapabilityInvocationTraceValidationError,
    parse_capability_invocation_trace_payload,
    parse_capability_invocation_trace_payload_union,
)
from branespace.kernel.domain.events import Event, EventValidationError
from branespace.kernel.domain.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.model_inference_authority import (
    MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
    ModelInferenceAuthorityScope,
    ModelInferenceAuthorityValidationError,
)
from branespace.kernel.domain.model_invocations import (
    MODEL_GENERIC_RESPONSE_INVALID_REASON,
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    MODEL_PROVIDER_ERROR_TYPE,
    MODEL_PROVIDER_FAILED_REASON,
    MODEL_RESPONSE_CONTRACT_INVALID_REASON,
    MODEL_RESPONSE_ERROR_TYPE,
    MODEL_RESPONSE_VALID_REASON,
    ModelInvocationValidationError,
    parse_model_invocation_started_payload,
    parse_model_invocation_terminal_payload,
)
from branespace.kernel.domain.runtime import (
    JOB_CREATED_EVENT_TYPE,
    JOB_STATE_CHANGED_EVENT_TYPE,
    MOVE_CREATED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
    RUN_STATE_CHANGED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
    Job,
    Move,
    Run,
    RuntimeValidationError,
)
from branespace.kernel.ports.runtime import RuntimeStore

BOUND_MODEL_PROVENANCE_INVALID_REASON = "bound_model_provenance_invalid"
AGENT_RUN_INTERRUPTED_REASON = "agent_run_interrupted"
AGENT_RUN_COMPLETED_REASON = "agent_run_completed"
AGENT_RUN_FACTS_UNAVAILABLE_REASON = "agent_run_facts_unavailable"

_MODEL_CHILD_COMMAND = "kernel.capability_invocations.invoke"
_RELATION_READ_LIMIT = (1 << 63) - 1
_MODEL_TERMINAL_EVENT_TYPES = (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
)
_RUNTIME_EVENT_TYPES = (
    JOB_CREATED_EVENT_TYPE,
    JOB_STATE_CHANGED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
    RUN_STATE_CHANGED_EVENT_TYPE,
    MOVE_CREATED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
)
_AGENT_FACT_EVENT_TYPES = (
    *_RUNTIME_EVENT_TYPES,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    *_MODEL_TERMINAL_EVENT_TYPES,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    RELATION_CREATED_EVENT_TYPE,
)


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

    def __post_init__(self) -> None:
        if self.state not in {"eligible", "structural_invalid", "unavailable"}:
            raise ValueError("agent run terminal eligibility state is unsupported.")
        if type(self.child_provenance_invalid) is not bool:
            raise ValueError("child_provenance_invalid must be a boolean.")
        if self.state != "eligible" and self.child_provenance_invalid:
            raise ValueError("only eligible terminal facts can carry invalid child provenance.")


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
        else:
            return AgentRunTerminalEligibility(state="structural_invalid")
    elif (
        facts.validation_state == "interrupted"
        and facts.reason_code == AGENT_RUN_INTERRUPTED_REASON
    ):
        child_invalid = False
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
        and facts.relation is None
        and facts.outer_trace_event is None
        and facts.failure_closure_event is None
    )


def require_agent_run_relation_targets_unused(
    relations: AgentRunRelationReader,
    *,
    participants: Sequence[RelationParticipant],
) -> None:
    for participant in participants:
        existing = relations.list_relations_for_target_by_types(
            target_type=participant.target_type.value,
            target_id=participant.target_id,
            relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
            limit=2,
        )
        if existing:
            raise AgentRunRelationTargetAlreadyUsed("agent run relation target is already used.")


@dataclass(frozen=True, slots=True)
class _ParentFacts:
    jobs: tuple[Job, ...]
    job: Job
    run: Run
    move: Move
    job_metadata: Mapping[str, Any]
    move_metadata: Mapping[str, Any]
    durable_state: str
    lifecycle_events: tuple[Event, ...]

    @property
    def move_running_event(self) -> Event:
        return self.lifecycle_events[5]

    @property
    def terminal_lifecycle_events(self) -> tuple[Event, ...]:
        return self.lifecycle_events[6:]


@dataclass(frozen=True, slots=True)
class _ChildFacts:
    intent_candidates: tuple[Event, ...]
    started_candidates: tuple[Event, ...]
    terminal_candidates: tuple[Event, ...]
    trace_candidates: tuple[Event, ...]
    intent_event: Event | None
    started_event: Event | None
    terminal_event: Event | None
    trace_event: Event | None
    child_model_invocation_id: str | None
    errors: tuple[str, ...]

    @property
    def intent_recorded(self) -> bool:
        return self.intent_event is not None and not any(
            error.startswith("model intent") for error in self.errors
        )

    @property
    def complete(self) -> bool:
        return (
            not self.errors
            and self.intent_event is not None
            and self.started_event is not None
            and self.terminal_event is not None
            and self.trace_event is not None
        )

    @property
    def incomplete_errors(self) -> tuple[str, ...]:
        if not (
            self.intent_candidates
            or self.started_candidates
            or self.terminal_candidates
            or self.trace_candidates
        ):
            return ()
        errors: list[str] = []
        if self.intent_event is None:
            errors.append("child model attempt has no canonical intent event.")
        if self.started_event is None:
            errors.append("child model attempt has no canonical started event.")
        if self.terminal_event is None:
            errors.append("child model attempt has no canonical terminal event.")
        if self.trace_event is None:
            errors.append("child model attempt has no canonical trace event.")
        return tuple(errors)

    @property
    def candidate_events(self) -> tuple[Event, ...]:
        return (
            *self.intent_candidates,
            *self.started_candidates,
            *self.terminal_candidates,
            *self.trace_candidates,
        )

    @property
    def candidate_event_ids(self) -> tuple[str, ...]:
        return tuple(event.id for event in self.candidate_events)


@dataclass(frozen=True, slots=True)
class _RelationFacts:
    relations: tuple[Relation, ...]
    source_events: tuple[Event, ...]
    errors: tuple[str, ...]


def validate_agent_run_facts(
    *,
    runtime: RuntimeStore,
    events: AgentRunEventReader,
    relations: AgentRunRelationReader,
    job_id: str,
) -> AgentRunFactValidationResult:
    """Read and strictly classify one durable ADR-116 operation without writes."""

    try:
        return _classify_agent_run_facts(
            runtime=runtime,
            events=events,
            relations=relations,
            job_id=job_id,
        )
    except _AgentRunFactReadUnavailable:
        return _unavailable_result()


def _classify_agent_run_facts(
    *,
    runtime: RuntimeStore,
    events: AgentRunEventReader,
    relations: AgentRunRelationReader,
    job_id: str,
) -> AgentRunFactValidationResult:

    parent, parent_errors = _read_parent_facts(runtime=runtime, events=events, job_id=job_id)
    if parent is None:
        return _invalid_result(reason_code=AGENT_RUN_LIFECYCLE_INVALID_REASON, errors=parent_errors)

    all_events = _read_agent_events(events)

    child = _read_child_facts(parent=parent, all_events=all_events)
    outer_candidates = _outer_trace_candidates(parent=parent, all_events=all_events)
    closure_candidates = _failure_closure_candidates(parent=parent, all_events=all_events)
    relation_facts = _read_relation_facts(
        parent=parent,
        child=child,
        events=events,
        relations=relations,
        all_events=all_events,
    )
    if relation_facts.errors:
        return _invalid_from_parent(
            parent,
            *relation_facts.errors,
            child=child,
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
            )
        if child.errors:
            return _invalid_from_parent(
                parent,
                *child.errors,
                reason_code=BOUND_MODEL_PROVENANCE_INVALID_REASON,
                child=child,
            )
        return _result_from_facts(
            validation_state="interrupted",
            reason_code=AGENT_RUN_INTERRUPTED_REASON,
            parent=parent,
            child=child,
            relation_facts=relation_facts,
        )

    if parent.durable_state == "completed":
        return _validate_completed_shape(
            parent=parent,
            child=child,
            outer_candidates=outer_candidates,
            closure_candidates=closure_candidates,
            relation_facts=relation_facts,
        )

    return _validate_failed_shape(
        parent=parent,
        child=child,
        outer_candidates=outer_candidates,
        closure_candidates=closure_candidates,
        relation_facts=relation_facts,
    )


def validate_agent_run_running_prefix(
    *,
    runtime: RuntimeStore,
    events: AgentRunEventReader,
    relations: AgentRunRelationReader,
    job_id: str,
) -> AgentRunFactValidationResult:
    result = validate_agent_run_facts(
        runtime=runtime,
        events=events,
        relations=relations,
        job_id=job_id,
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
        relation=result.relation,
        relation_source_event=result.relation_source_event,
        outer_trace_event=result.outer_trace_event,
        failure_closure_event=result.failure_closure_event,
    )


def _read_parent_facts(
    *,
    runtime: RuntimeStore,
    events: AgentRunEventReader,
    job_id: str,
) -> tuple[_ParentFacts | None, tuple[str, ...]]:
    try:
        job = runtime.get_job(job_id)
    except RuntimeValidationError, ValueError, TypeError, RecursionError:
        return None, ("agent run job row is malformed.",)
    except Exception as exc:
        raise _AgentRunFactReadUnavailable from exc
    if job is None:
        return None, (_exact_count_error("job row", 0),)

    try:
        jobs = runtime.list_jobs()
    except Exception as exc:
        # This is a global uniqueness read. A malformed unrelated row cannot be
        # attributed to this operation, so fail as unavailable rather than corrupt.
        raise _AgentRunFactReadUnavailable from exc

    matching_jobs = tuple(job for job in jobs if job.id == job_id)
    if len(matching_jobs) != 1:
        return None, (_exact_count_error("job row", len(matching_jobs)),)
    job = matching_jobs[0]
    errors: list[str] = []
    if job.job_type != AGENT_RUN_JOB_TYPE:
        errors.append("job type is not the ADR-116 agent run type.")

    try:
        job_metadata = parse_agent_run_job_metadata_payload(job.payload)
    except AgentRunContractValidationError:
        return None, (*errors, "agent run job metadata is malformed.")

    invocation_id = job_metadata["agent_run_invocation_id"]
    invocation_jobs: list[Job] = []
    for candidate in jobs:
        if candidate.job_type != AGENT_RUN_JOB_TYPE:
            continue
        try:
            candidate_metadata = parse_agent_run_job_metadata_payload(candidate.payload)
        except AgentRunContractValidationError:
            if (
                candidate.id == job.id
                or candidate.payload.get("agent_run_invocation_id") == invocation_id
            ):
                errors.append("agent run job metadata candidate is malformed.")
            continue
        if candidate_metadata["agent_run_invocation_id"] == invocation_id:
            invocation_jobs.append(candidate)
    if len(invocation_jobs) != 1:
        errors.append(_exact_count_error("job for agent invocation", len(invocation_jobs)))

    try:
        runs = runtime.list_runs_for_job(job.id)
    except RuntimeValidationError, ValueError, TypeError, RecursionError:
        return None, (*errors, "runtime run rows are malformed.")
    except Exception as exc:
        raise _AgentRunFactReadUnavailable from exc
    if len(runs) != 1:
        return None, (*errors, _exact_count_error("run for job", len(runs)))
    run = runs[0]

    try:
        moves = runtime.list_moves_for_run(run.id)
    except RuntimeValidationError, ValueError, TypeError, RecursionError:
        return None, (*errors, "runtime move rows are malformed.")
    except Exception as exc:
        raise _AgentRunFactReadUnavailable from exc
    if len(moves) != 1:
        return None, (*errors, _exact_count_error("move for run", len(moves)))
    move = moves[0]
    if move.sequence != 1:
        errors.append("agent run move sequence must be exactly 1.")
    if move.move_type != AGENT_RUN_MOVE_TYPE:
        errors.append("move type is not the ADR-116 model inference move type.")

    try:
        move_metadata = parse_agent_run_move_metadata_payload(move.payload)
    except AgentRunContractValidationError:
        return None, (*errors, "agent run move metadata is malformed.")

    for field_name in (
        "agent_run_invocation_id",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "binding_digest",
    ):
        if move_metadata[field_name] != job_metadata[field_name]:
            errors.append(f"job and move {field_name} do not match.")

    states = (job.state.value, run.state.value, move.state.value)
    if states == ("running", "running", "running"):
        durable_state = "running"
    elif states == ("completed", "completed", "completed"):
        durable_state = "completed"
    elif states == ("failed", "failed", "failed"):
        durable_state = "failed"
    else:
        durable_state = "invalid"
        errors.append("job, run, and move states do not form one accepted lifecycle state.")

    try:
        runtime_events = events.list_events_by_type(event_types=_RUNTIME_EVENT_TYPES)
    except Exception as exc:
        # SQLiteEventStore materializes every matching row globally. Even a
        # validation exception may belong to another operation, so it cannot
        # prove structural corruption of this parent.
        raise _AgentRunFactReadUnavailable from exc
    lifecycle_candidates = tuple(
        event
        for event in runtime_events
        if _runtime_event_touches(event, job=job, run=run, move=move)
    )
    lifecycle_events, lifecycle_errors = _validate_lifecycle_events(
        job=job,
        run=run,
        move=move,
        job_metadata=job_metadata,
        move_metadata=move_metadata,
        durable_state=durable_state,
        candidates=lifecycle_candidates,
    )
    errors.extend(lifecycle_errors)
    if errors:
        return None, tuple(_deduplicate(errors))
    return (
        _ParentFacts(
            jobs=jobs,
            job=job,
            run=run,
            move=move,
            job_metadata=job_metadata,
            move_metadata=move_metadata,
            durable_state=durable_state,
            lifecycle_events=lifecycle_events,
        ),
        (),
    )


def _initiator_from_job_metadata(
    job_metadata: Mapping[str, Any],
) -> AgentRunInitiator:
    if "initiator" in job_metadata:
        return AgentRunInitiator.from_payload(job_metadata["initiator"])
    return AgentRunInitiator.for_plugin(job_metadata["caller_plugin_id"])


def _validate_lifecycle_events(
    *,
    job: Job,
    run: Run,
    move: Move,
    job_metadata: Mapping[str, Any],
    move_metadata: Mapping[str, Any],
    durable_state: str,
    candidates: tuple[Event, ...],
) -> tuple[tuple[Event, ...], tuple[str, ...]]:
    initiator = _initiator_from_job_metadata(job_metadata)
    caller = initiator.actor_id
    agent = job_metadata["agent_provider_plugin_id"]
    expected = [
        (
            JOB_CREATED_EVENT_TYPE,
            caller,
            {
                "job_id": job.id,
                "job_type": AGENT_RUN_JOB_TYPE,
                "state": "queued",
                "payload": dict(job_metadata),
            },
        ),
        (
            JOB_STATE_CHANGED_EVENT_TYPE,
            caller,
            {"job_id": job.id, "from_state": "queued", "to_state": "running"},
        ),
        (
            RUN_CREATED_EVENT_TYPE,
            agent,
            {"run_id": run.id, "job_id": job.id, "state": "queued"},
        ),
        (
            RUN_STATE_CHANGED_EVENT_TYPE,
            agent,
            {
                "run_id": run.id,
                "job_id": job.id,
                "from_state": "queued",
                "to_state": "running",
            },
        ),
        (
            MOVE_CREATED_EVENT_TYPE,
            agent,
            {
                "move_id": move.id,
                "run_id": run.id,
                "sequence": 1,
                "move_type": AGENT_RUN_MOVE_TYPE,
                "state": "pending",
                "payload": dict(move_metadata),
            },
        ),
        (
            MOVE_STATE_CHANGED_EVENT_TYPE,
            agent,
            {
                "move_id": move.id,
                "run_id": run.id,
                "from_state": "pending",
                "to_state": "running",
            },
        ),
    ]
    if durable_state in {"completed", "failed"}:
        expected.extend(
            (
                (
                    MOVE_STATE_CHANGED_EVENT_TYPE,
                    agent,
                    {
                        "move_id": move.id,
                        "run_id": run.id,
                        "from_state": "running",
                        "to_state": durable_state,
                    },
                ),
                (
                    RUN_STATE_CHANGED_EVENT_TYPE,
                    agent,
                    {
                        "run_id": run.id,
                        "job_id": job.id,
                        "from_state": "running",
                        "to_state": durable_state,
                    },
                ),
                (
                    JOB_STATE_CHANGED_EVENT_TYPE,
                    caller,
                    {
                        "job_id": job.id,
                        "from_state": "running",
                        "to_state": durable_state,
                    },
                ),
            )
        )

    selected: list[Event] = []
    errors: list[str] = []
    for position, (event_type, actor_id, payload) in enumerate(expected, start=1):
        matches = tuple(
            event
            for event in candidates
            if _event_exact(
                event,
                event_type=event_type,
                source=RUNTIME_EVENT_SOURCE,
                actor_id=actor_id,
                payload=payload,
            )
        )
        if len(matches) != 1:
            errors.append(
                _exact_count_error(
                    f"canonical lifecycle event at position {position}", len(matches)
                )
            )
        else:
            selected.append(matches[0])
    if len(candidates) != len(expected):
        errors.append(
            f"lifecycle event count must be exactly {len(expected)}; found {len(candidates)}."
        )
    if len(selected) == len(expected) and not _strictly_increasing(selected):
        errors.append("lifecycle events are not in canonical order.")
    return tuple(selected), tuple(_deduplicate(errors))


def _read_agent_events(events: AgentRunEventReader) -> tuple[Event, ...]:
    try:
        return events.list_events_by_type(event_types=_AGENT_FACT_EVENT_TYPES)
    except Exception as exc:
        # See _read_parent_facts: this API is global, not operation-scoped.
        raise _AgentRunFactReadUnavailable from exc


def _read_child_facts(*, parent: _ParentFacts, all_events: tuple[Event, ...]) -> _ChildFacts:
    parent_intent_candidates = tuple(
        event
        for event in all_events
        if event.event_type == AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE
        and _agent_event_touches(event, parent)
    )
    errors: list[str] = []
    intent_event: Event | None = None
    child_invocation_id: str | None = None
    child_ids = {
        value
        for event in parent_intent_candidates
        if isinstance((value := event.payload.get("child_model_invocation_id")), str) and value
    }
    intent_candidates = tuple(
        event
        for event in all_events
        if event.event_type == AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE
        and (
            _agent_event_touches(event, parent)
            or event.payload.get("child_model_invocation_id") in child_ids
        )
    )
    if len(intent_candidates) > 1:
        errors.append(_exact_count_error("model intent event", len(intent_candidates)))
    elif len(intent_candidates) == 1:
        candidate = intent_candidates[0]
        intent_errors, parsed = _intent_errors(candidate, parent=parent)
        errors.extend(intent_errors)
        if not intent_errors and parsed is not None:
            intent_event = candidate
            child_invocation_id = parsed["child_model_invocation_id"]
            child_ids = {child_invocation_id}

    started_candidates = tuple(
        event
        for event in all_events
        if event.event_type == MODEL_INVOCATION_STARTED_EVENT_TYPE
        and event.payload.get("invocation_id") in child_ids
    )
    terminal_candidates = tuple(
        event
        for event in all_events
        if event.event_type in _MODEL_TERMINAL_EVENT_TYPES
        and event.payload.get("invocation_id") in child_ids
    )
    trace_candidates = tuple(
        event
        for event in all_events
        if event.event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
        and event.payload.get("invocation_id") in child_ids
    )

    started_event, started_payload = _single_started_event(
        started_candidates,
        parent=parent,
        child_invocation_id=child_invocation_id,
        errors=errors,
    )
    terminal_event, terminal_payload = _single_terminal_event(
        terminal_candidates,
        parent=parent,
        child_invocation_id=child_invocation_id,
        started_payload=started_payload,
        errors=errors,
    )
    trace_event, trace_payload = _single_child_trace_event(
        trace_candidates,
        parent=parent,
        child_invocation_id=child_invocation_id,
        errors=errors,
    )

    if intent_event is None and (started_candidates or terminal_candidates or trace_candidates):
        errors.append("child model facts exist without one canonical intent event.")
    if terminal_event is not None and started_event is None:
        errors.append("model terminal event exists without one canonical started event.")
    if trace_event is not None and terminal_event is None:
        errors.append("child trace event exists without one canonical terminal event.")
    if terminal_payload is not None and trace_payload is not None:
        expected_trace_state = {
            "completed": "succeeded",
            "failed": "provider_failed",
            "response_invalid": "response_invalid",
        }[terminal_payload["terminal_state"]]
        if trace_payload["invocation_state"] != expected_trace_state:
            errors.append("child trace state does not match model terminal state.")

    ordered = tuple(
        event
        for event in (intent_event, started_event, terminal_event, trace_event)
        if event is not None
    )
    if ordered:
        if ordered[0].sequence <= parent.move_running_event.sequence:
            errors.append("model attempt facts must follow the Move-running event.")
        if not _strictly_increasing(ordered):
            errors.append("model attempt facts are not in canonical order.")
    if any(
        event.sequence <= parent.move_running_event.sequence
        for event in (
            *intent_candidates,
            *started_candidates,
            *terminal_candidates,
            *trace_candidates,
        )
    ):
        errors.append("model attempt facts must follow the Move-running event.")
    candidate_order = tuple(
        candidates[0]
        for candidates in (
            intent_candidates,
            started_candidates,
            terminal_candidates,
            trace_candidates,
        )
        if len(candidates) == 1
    )
    if candidate_order and not _strictly_increasing(candidate_order):
        errors.append("model attempt facts are not in canonical order.")

    return _ChildFacts(
        intent_candidates=intent_candidates,
        started_candidates=started_candidates,
        terminal_candidates=terminal_candidates,
        trace_candidates=trace_candidates,
        intent_event=intent_event,
        started_event=started_event,
        terminal_event=terminal_event,
        trace_event=trace_event,
        child_model_invocation_id=child_invocation_id,
        errors=tuple(_deduplicate(errors)),
    )


def _intent_errors(
    event: Event,
    *,
    parent: _ParentFacts,
) -> tuple[tuple[str, ...], Mapping[str, Any] | None]:
    errors: list[str] = []
    try:
        payload = parse_agent_run_model_inference_intent_payload(event.payload)
    except AgentRunContractValidationError:
        return ("model intent payload is malformed.",), None
    initiator = _initiator_from_job_metadata(parent.job_metadata)
    expected = agent_run_model_inference_intent_payload_for_initiator(
        agent_run_invocation_id=parent.job_metadata["agent_run_invocation_id"],
        child_model_invocation_id=payload["child_model_invocation_id"],
        job_id=parent.job.id,
        run_id=parent.run.id,
        move_id=parent.move.id,
        initiator=initiator,
        agent_provider_id=parent.job_metadata["agent_provider_id"],
        agent_provider_plugin_id=parent.job_metadata["agent_provider_plugin_id"],
        model_provider_id=parent.move_metadata["model_provider_id"],
        model_provider_plugin_id=parent.move_metadata["model_provider_plugin_id"],
        selected_model_id=parent.move_metadata["selected_model_id"],
        binding_digest=parent.job_metadata["binding_digest"],
        agent_authority_scope_digest=parent.job_metadata["agent_authority_scope_digest"],
        model_authority_scope_digest=parent.move_metadata["model_authority_scope_digest"],
    )
    if payload != expected:
        errors.append("model intent identities do not match the parent lifecycle.")
    if event.source != AGENT_RUN_EVENT_SOURCE:
        errors.append("model intent source is invalid.")
    if event.actor_id != parent.job_metadata["agent_provider_plugin_id"]:
        errors.append("model intent actor is invalid.")
    if payload["child_model_invocation_id"] == payload["agent_run_invocation_id"]:
        errors.append("parent and child invocation identities must be distinct.")
    return tuple(errors), payload


def _single_started_event(
    candidates: tuple[Event, ...],
    *,
    parent: _ParentFacts,
    child_invocation_id: str | None,
    errors: list[str],
) -> tuple[Event | None, Mapping[str, Any] | None]:
    if len(candidates) > 1:
        errors.append(_exact_count_error("model started event", len(candidates)))
        return None, None
    if not candidates:
        return None, None
    event = candidates[0]
    try:
        payload = parse_model_invocation_started_payload(event.payload)
    except ModelInvocationValidationError:
        errors.append("model started payload is malformed.")
        return None, None
    expected_fields = {
        "invocation_id": child_invocation_id,
        "command_name": _MODEL_CHILD_COMMAND,
        "command_origin": _initiator_from_job_metadata(
            parent.job_metadata
        ).command_origin,
        "caller_plugin_id": parent.job_metadata["agent_provider_plugin_id"],
        "capability_name": MODEL_INFER_CAPABILITY_NAME,
        "selected_provider_id": parent.move_metadata["model_provider_id"],
        "selected_provider_plugin_id": parent.move_metadata["model_provider_plugin_id"],
        "selected_model_id": parent.move_metadata["selected_model_id"],
        "request_schema_id": MODEL_INFER_REQUEST_SCHEMA_ID,
        "response_schema_id": MODEL_INFER_RESPONSE_SCHEMA_ID,
        "authority_scope_schema_id": MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
        "authority_scope_digest": parent.move_metadata["model_authority_scope_digest"],
        "payload_persisted": False,
        "response_data_persisted": False,
    }
    if any(payload[field] != value for field, value in expected_fields.items()):
        errors.append("model started identities or metadata are invalid.")
        return None, None
    try:
        durable_scope = ModelInferenceAuthorityScope.from_parts(
            provider_id=payload["selected_provider_id"],
            provider_plugin_id=payload["selected_provider_plugin_id"],
            provider_class=payload["provider_class"],
            model_id=payload["selected_model_id"],
            data_egress_class=payload["data_egress_class"],
            connection_type_id=payload["connection_type_id"],
        )
    except ModelInferenceAuthorityValidationError:
        errors.append("model started authority metadata is invalid.")
        return None, None
    if durable_scope.digest != parent.move_metadata["model_authority_scope_digest"]:
        errors.append("model started authority metadata does not match its scope digest.")
        return None, None
    if event.source != MODEL_INVOCATION_EVENT_SOURCE:
        errors.append("model started source is invalid.")
        return None, None
    if event.actor_id != parent.job_metadata["agent_provider_plugin_id"]:
        errors.append("model started actor is invalid.")
        return None, None
    return event, payload


def _single_terminal_event(
    candidates: tuple[Event, ...],
    *,
    parent: _ParentFacts,
    child_invocation_id: str | None,
    started_payload: Mapping[str, Any] | None,
    errors: list[str],
) -> tuple[Event | None, Mapping[str, Any] | None]:
    if len(candidates) > 1:
        errors.append(_exact_count_error("model terminal event", len(candidates)))
        return None, None
    if not candidates:
        return None, None
    event = candidates[0]
    try:
        payload = parse_model_invocation_terminal_payload(event.payload)
    except ModelInvocationValidationError:
        errors.append("model terminal payload is malformed.")
        return None, None
    expected_type = {
        "completed": MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
        "failed": MODEL_INVOCATION_FAILED_EVENT_TYPE,
        "response_invalid": MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    }[payload["terminal_state"]]
    expected_fields = {
        "invocation_id": child_invocation_id,
        "caller_plugin_id": parent.job_metadata["agent_provider_plugin_id"],
        "capability_name": MODEL_INFER_CAPABILITY_NAME,
        "selected_provider_id": parent.move_metadata["model_provider_id"],
        "selected_provider_plugin_id": parent.move_metadata["model_provider_plugin_id"],
        "selected_model_id": parent.move_metadata["selected_model_id"],
        "request_schema_id": MODEL_INFER_REQUEST_SCHEMA_ID,
        "response_schema_id": MODEL_INFER_RESPONSE_SCHEMA_ID,
        "authority_scope_schema_id": MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
        "authority_scope_digest": parent.move_metadata["model_authority_scope_digest"],
        "payload_persisted": False,
        "response_data_persisted": False,
    }
    if any(payload[field] != value for field, value in expected_fields.items()):
        errors.append("model terminal identities or metadata are invalid.")
        return None, None
    if started_payload is not None:
        for field in ("provider_class", "data_egress_class", "connection_type_id"):
            if payload[field] != started_payload[field]:
                errors.append("model started and terminal provider metadata do not match.")
                return None, None
    terminal_errors = _terminal_result_semantic_errors(payload)
    if terminal_errors:
        errors.extend(terminal_errors)
        return None, None
    if event.event_type != expected_type or event.source != MODEL_INVOCATION_EVENT_SOURCE:
        errors.append("model terminal type or source is invalid.")
        return None, None
    if event.actor_id != parent.job_metadata["agent_provider_plugin_id"]:
        errors.append("model terminal actor is invalid.")
        return None, None
    return event, payload


def _single_child_trace_event(
    candidates: tuple[Event, ...],
    *,
    parent: _ParentFacts,
    child_invocation_id: str | None,
    errors: list[str],
) -> tuple[Event | None, Mapping[str, Any] | None]:
    if len(candidates) > 1:
        errors.append(_exact_count_error("child model trace event", len(candidates)))
        return None, None
    if not candidates:
        return None, None
    event = candidates[0]
    try:
        payload = parse_capability_invocation_trace_payload(event.payload)
    except CapabilityInvocationTraceValidationError:
        errors.append("child model trace payload is malformed.")
        return None, None
    if payload["schema_version"] != 1:
        errors.append("child model trace schema version is invalid.")
        return None, None
    expected_fields = {
        "invocation_id": child_invocation_id,
        "command_name": _MODEL_CHILD_COMMAND,
        "command_origin": _initiator_from_job_metadata(
            parent.job_metadata
        ).command_origin,
        "caller_plugin_id": parent.job_metadata["agent_provider_plugin_id"],
        "capability_name": MODEL_INFER_CAPABILITY_NAME,
        "requested_provider_id": parent.move_metadata["model_provider_id"],
        "selected_provider_id": parent.move_metadata["model_provider_id"],
        "selected_provider_plugin_id": parent.move_metadata["model_provider_plugin_id"],
        "selected_capability_name": MODEL_INFER_CAPABILITY_NAME,
        "selected_risk_class": AGENT_RUN_RISK_CLASS,
        "payload_persisted": False,
        "response_data_persisted": False,
    }
    if any(payload[field] != value for field, value in expected_fields.items()):
        errors.append("child model trace identities or metadata are invalid.")
        return None, None
    trace_errors = strict_child_trace_result_semantic_errors(payload)
    if trace_errors:
        errors.extend(trace_errors)
        return None, None
    if event.source != CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE:
        errors.append("child model trace source is invalid.")
        return None, None
    if event.actor_id != parent.job_metadata["agent_provider_plugin_id"]:
        errors.append("child model trace actor is invalid.")
        return None, None
    return event, payload


def _terminal_result_semantic_errors(payload: Mapping[str, Any]) -> tuple[str, ...]:
    state = payload["terminal_state"]
    reason = payload["terminal_reason"]
    provider_error_type = payload["provider_error_type"]
    provider_error_reason = payload["provider_error_reason"]
    response_error = payload["response_error"]
    if state == "completed":
        valid = (
            reason == MODEL_RESPONSE_VALID_REASON
            and provider_error_type is None
            and provider_error_reason is None
            and response_error is None
        )
    elif state == "failed":
        valid = (
            reason == MODEL_PROVIDER_FAILED_REASON
            and provider_error_type == MODEL_PROVIDER_ERROR_TYPE
            and provider_error_reason == MODEL_PROVIDER_FAILED_REASON
            and response_error is None
        )
    else:
        valid = (
            reason
            in {
                MODEL_RESPONSE_CONTRACT_INVALID_REASON,
                MODEL_GENERIC_RESPONSE_INVALID_REASON,
            }
            and provider_error_type is None
            and provider_error_reason is None
            and response_error == MODEL_RESPONSE_ERROR_TYPE
        )
    return () if valid else ("model terminal result metadata is contradictory.",)


def strict_child_trace_result_semantic_errors(
    payload: Mapping[str, Any],
) -> tuple[str, ...]:
    state = payload["invocation_state"]
    reason = payload["invocation_reason"]
    provider_error_type = payload["provider_error_type"]
    provider_error_reason = payload["provider_error_reason"]
    response_error = payload["response_error"]
    if state == "succeeded":
        valid = (
            reason == CAPABILITY_INVOCATION_SUCCEEDED_REASON
            and provider_error_type is None
            and provider_error_reason is None
            and response_error is None
        )
    elif state == "provider_failed":
        valid = (
            reason == CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON
            and provider_error_type == CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE
            and provider_error_reason == CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON
            and response_error is None
        )
    elif state == "response_invalid":
        valid = (
            reason == CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON
            and provider_error_type is None
            and provider_error_reason is None
            and response_error == CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON
        )
    else:
        valid = False
    return () if valid else ("child trace result metadata is contradictory.",)


def _outer_trace_candidates(
    *,
    parent: _ParentFacts,
    all_events: tuple[Event, ...],
) -> tuple[Event, ...]:
    invocation_id = parent.job_metadata["agent_run_invocation_id"]
    return tuple(
        event
        for event in all_events
        if event.event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
        and event.payload.get("invocation_id") == invocation_id
    )


def _failure_closure_candidates(
    *,
    parent: _ParentFacts,
    all_events: tuple[Event, ...],
) -> tuple[Event, ...]:
    return tuple(
        event
        for event in all_events
        if event.event_type == AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE
        and _agent_event_touches(event, parent)
    )


def _read_relation_facts(
    *,
    parent: _ParentFacts,
    child: _ChildFacts,
    events: AgentRunEventReader,
    relations: AgentRunRelationReader,
    all_events: tuple[Event, ...],
) -> _RelationFacts:
    targets = {(RelationTargetType.MOVE.value, parent.move.id)}
    targets.update(
        (RelationTargetType.EVENT.value, event_id) for event_id in child.candidate_event_ids
    )
    found: dict[str, Relation] = {}
    try:
        for target_type, target_id in sorted(targets):
            for relation in relations.list_relations_for_target_by_types(
                target_type=target_type,
                target_id=target_id,
                relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
                limit=_RELATION_READ_LIMIT,
            ):
                found[relation.id] = relation
    except BraneValidationError:
        return _RelationFacts((), (), ("agent model relation rows are malformed.",))
    except Exception as exc:
        raise _AgentRunFactReadUnavailable from exc

    relation_values = tuple(sorted(found.values(), key=lambda relation: relation.id))
    source_events: list[Event] = []
    errors: list[str] = []
    for relation in relation_values:
        try:
            source_event = events.get_event(relation.source_event_id)
        except EventValidationError:
            source_event = None
        except Exception as exc:
            raise _AgentRunFactReadUnavailable from exc
        if source_event is None:
            errors.append("agent model relation source event is missing or malformed.")
        else:
            source_events.append(source_event)

    source_ids = {event.id for event in source_events}
    orphan_events = tuple(
        event
        for event in all_events
        if event.event_type == RELATION_CREATED_EVENT_TYPE
        and _relation_event_touches(event, targets)
        and event.id not in source_ids
    )
    if orphan_events:
        errors.append(f"orphan agent model relation source events found: {len(orphan_events)}.")
    return _RelationFacts(
        relations=relation_values,
        source_events=tuple(source_events),
        errors=tuple(_deduplicate(errors)),
    )


def _running_structural_errors(
    *,
    outer_candidates: tuple[Event, ...],
    closure_candidates: tuple[Event, ...],
    relation_facts: _RelationFacts,
) -> tuple[str, ...]:
    errors = []
    if outer_candidates:
        errors.append(f"preterminal outer agent traces found: {len(outer_candidates)}.")
    if closure_candidates:
        errors.append(f"preterminal failure closure events found: {len(closure_candidates)}.")
    if relation_facts.relations or relation_facts.source_events:
        errors.append(f"preterminal agent model relations found: {len(relation_facts.relations)}.")
    return tuple(errors)


def _validate_completed_shape(
    *,
    parent: _ParentFacts,
    child: _ChildFacts,
    outer_candidates: tuple[Event, ...],
    closure_candidates: tuple[Event, ...],
    relation_facts: _RelationFacts,
) -> AgentRunFactValidationResult:
    errors = list(child.errors)
    if not child.complete:
        errors.append("completed agent run requires one complete canonical child fact chain.")
    elif child.terminal_event is not None:
        terminal_payload = parse_model_invocation_terminal_payload(child.terminal_event.payload)
        if terminal_payload["terminal_state"] != "completed":
            errors.append("completed agent run requires a completed child model event.")
    if closure_candidates:
        errors.append(
            f"completed agent run failure closure count must be 0; found {len(closure_candidates)}."
        )

    relation, relation_source, relation_errors = _canonical_relation(
        parent=parent,
        child=child,
        relation_facts=relation_facts,
        required=True,
    )
    errors.extend(relation_errors)
    outer, outer_errors = _canonical_outer_trace(
        parent=parent,
        candidates=outer_candidates,
        succeeded=True,
        required=True,
    )
    errors.extend(outer_errors)
    if relation_source is not None and outer is not None and child.trace_event is not None:
        terminal_suffix = parent.terminal_lifecycle_events
        if not _strictly_increasing((child.trace_event, relation_source, outer, *terminal_suffix)):
            errors.append("completed terminal facts are not in canonical order.")
    if errors:
        reason = (
            BOUND_MODEL_PROVENANCE_INVALID_REASON
            if child.errors or not child.complete
            else AGENT_RUN_LIFECYCLE_INVALID_REASON
        )
        return _invalid_from_parent(parent, *errors, reason_code=reason, child=child)
    return _result_from_facts(
        validation_state="completed",
        reason_code=AGENT_RUN_COMPLETED_REASON,
        parent=parent,
        child=child,
        relation_facts=relation_facts,
        relation=relation,
        relation_source=relation_source,
        outer=outer,
    )


def _validate_failed_shape(
    *,
    parent: _ParentFacts,
    child: _ChildFacts,
    outer_candidates: tuple[Event, ...],
    closure_candidates: tuple[Event, ...],
    relation_facts: _RelationFacts,
) -> AgentRunFactValidationResult:
    errors: list[str] = []
    closure: Event | None = None
    closure_payload: Mapping[str, Any] | None = None
    if len(closure_candidates) != 1:
        errors.append(_exact_count_error("failure closure event", len(closure_candidates)))
    else:
        candidate = closure_candidates[0]
        try:
            parsed = parse_agent_run_failure_closure_payload(candidate.payload)
        except AgentRunContractValidationError:
            errors.append("failure closure payload is malformed.")
        else:
            expected = agent_run_failure_closure_payload_for_initiator(
                agent_run_invocation_id=parent.job_metadata["agent_run_invocation_id"],
                job_id=parent.job.id,
                run_id=parent.run.id,
                move_id=parent.move.id,
                initiator=_initiator_from_job_metadata(parent.job_metadata),
                agent_provider_id=parent.job_metadata["agent_provider_id"],
                agent_provider_plugin_id=parent.job_metadata["agent_provider_plugin_id"],
                model_provider_id=parent.move_metadata["model_provider_id"],
                model_provider_plugin_id=parent.move_metadata["model_provider_plugin_id"],
                selected_model_id=parent.move_metadata["selected_model_id"],
                binding_digest=parent.job_metadata["binding_digest"],
                agent_authority_scope_digest=parent.job_metadata["agent_authority_scope_digest"],
                model_authority_scope_digest=parent.move_metadata["model_authority_scope_digest"],
                failure_reason_code=parsed["failure_reason_code"],
                model_intent_recorded=parsed["model_intent_recorded"],
                model_relation_recorded=parsed["model_relation_recorded"],
                outer_trace_recorded=parsed["outer_trace_recorded"],
            )
            if parsed != expected:
                errors.append("failure closure identities do not match the lifecycle.")
            elif candidate.source != AGENT_RUN_EVENT_SOURCE:
                errors.append("failure closure source is invalid.")
            elif candidate.actor_id != parent.job_metadata["agent_provider_plugin_id"]:
                errors.append("failure closure actor is invalid.")
            else:
                closure = candidate
                closure_payload = parsed

    relation_required = bool(
        closure_payload is not None and closure_payload["model_relation_recorded"]
    )
    relation, relation_source, relation_errors = _canonical_relation(
        parent=parent,
        child=child,
        relation_facts=relation_facts,
        required=relation_required,
    )
    errors.extend(relation_errors)
    outer_required = bool(closure_payload is not None and closure_payload["outer_trace_recorded"])
    outer, outer_errors = _canonical_outer_trace(
        parent=parent,
        candidates=outer_candidates,
        succeeded=False,
        required=outer_required,
        failure_reason_code=(
            None if closure_payload is None else closure_payload["failure_reason_code"]
        ),
    )
    errors.extend(outer_errors)

    if closure_payload is not None:
        if (
            closure_payload["model_relation_recorded"]
            and not closure_payload["outer_trace_recorded"]
        ):
            errors.append("failure closure model_relation_recorded requires outer_trace_recorded.")
        if closure_payload["model_intent_recorded"] is not child.intent_recorded:
            errors.append("failure closure model_intent_recorded flag is contradictory.")
        if closure_payload["model_relation_recorded"] is not (relation is not None):
            errors.append("failure closure model_relation_recorded flag is contradictory.")
        if closure_payload["outer_trace_recorded"] is not (outer is not None):
            errors.append("failure closure outer_trace_recorded flag is contradictory.")
        if relation is not None and not child.complete:
            errors.append("failure relation reuses an incomplete or invalid child fact chain.")

    child_provenance_errors = tuple(_deduplicate((*child.errors, *child.incomplete_errors)))
    if closure_payload is not None and child_provenance_errors:
        reason_precedence = tuple(AGENT_RUN_FAILURE_REASON_PRECEDENCE)
        selected_position = reason_precedence.index(closure_payload["failure_reason_code"])
        provenance_position = reason_precedence.index(BOUND_MODEL_PROVENANCE_INVALID_REASON)
        if selected_position > provenance_position:
            errors.append("failure closure reason violates observable child-fact precedence.")
            errors.extend(child_provenance_errors)

    if closure is not None:
        first_terminal_sequence = min(
            event.sequence for event in (relation_source, outer, closure) if event is not None
        )
        if any(event.sequence >= first_terminal_sequence for event in child.candidate_events):
            errors.append("child model facts must precede failure terminal facts.")
        ordered_prefix = tuple(
            event
            for event in (
                child.intent_event,
                child.started_event,
                child.terminal_event,
                child.trace_event,
                relation_source,
                outer,
                closure,
            )
            if event is not None
        )
        if ordered_prefix and not _strictly_increasing(
            (*ordered_prefix, *parent.terminal_lifecycle_events)
        ):
            errors.append("failed terminal facts are not in canonical order.")

    if errors:
        return _invalid_from_parent(
            parent,
            *errors,
            reason_code=AGENT_RUN_LIFECYCLE_INVALID_REASON,
            child=child,
        )
    assert closure is not None
    assert closure_payload is not None
    return _result_from_facts(
        validation_state="failed",
        reason_code=closure_payload["failure_reason_code"],
        parent=parent,
        child=child,
        relation_facts=relation_facts,
        relation=relation,
        relation_source=relation_source,
        outer=outer,
        closure=closure,
        errors=child_provenance_errors,
    )


def _canonical_relation(
    *,
    parent: _ParentFacts,
    child: _ChildFacts,
    relation_facts: _RelationFacts,
    required: bool,
) -> tuple[Relation | None, Event | None, tuple[str, ...]]:
    expected_count = 1 if required else 0
    if len(relation_facts.relations) != expected_count:
        return (
            None,
            None,
            (
                _exact_count_error(
                    "agent model relation", len(relation_facts.relations), expected_count
                ),
            ),
        )
    if not required:
        if relation_facts.source_events:
            return None, None, ("agent model relation source event exists without a relation.",)
        return None, None, ()
    if not child.complete:
        return None, None, ("agent model relation requires complete canonical child facts.",)

    relation = relation_facts.relations[0]
    errors: list[str] = []
    try:
        validate_agent_run_model_inference_relation(relation)
    except AgentRunContractValidationError:
        errors.append("agent model relation shape is malformed.")
    expected_participants = agent_run_model_inference_relation_participants(
        move_id=parent.move.id,
        model_inference_intent_event_id=child.intent_event.id,
        model_invocation_started_event_id=child.started_event.id,
        model_invocation_terminal_event_id=child.terminal_event.id,
        model_inference_trace_event_id=child.trace_event.id,
    )
    if relation.participants != expected_participants:
        errors.append("agent model relation participants are foreign, reused, or out of order.")
    if relation.schema_version != AGENT_RUN_MODEL_INFERENCE_RELATION_SCHEMA_VERSION:
        errors.append("agent model relation schema version is invalid.")
    if relation.weight != 1.0:
        errors.append("agent model relation weight is invalid.")
    matching_sources = tuple(
        event for event in relation_facts.source_events if event.id == relation.source_event_id
    )
    if len(matching_sources) != 1:
        errors.append("agent model relation source event is missing or malformed.")
        return relation, None, tuple(_deduplicate(errors))
    source = matching_sources[0]
    expected_payload = {
        "relation_id": relation.id,
        "relation_type": AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
        "weight": 1.0,
        "schema_version": AGENT_RUN_MODEL_INFERENCE_RELATION_SCHEMA_VERSION,
        "participants": relation_participants_payload(expected_participants),
    }
    if not _event_exact(
        source,
        event_type=RELATION_CREATED_EVENT_TYPE,
        source=RELATION_EVENT_SOURCE,
        actor_id=parent.job_metadata["agent_provider_plugin_id"],
        payload=expected_payload,
    ):
        errors.append("agent model relation source event is invalid.")
    return relation, source, tuple(_deduplicate(errors))


def _canonical_outer_trace(
    *,
    parent: _ParentFacts,
    candidates: tuple[Event, ...],
    succeeded: bool,
    required: bool,
    failure_reason_code: str | None = None,
) -> tuple[Event | None, tuple[str, ...]]:
    expected_count = 1 if required else 0
    if len(candidates) != expected_count:
        return None, (
            _exact_count_error("outer agent trace event", len(candidates), expected_count),
        )
    if not required:
        return None, ()
    event = candidates[0]
    try:
        payload = parse_capability_invocation_trace_payload_union(event.payload)
    except CapabilityInvocationTraceValidationError:
        return None, ("outer agent trace payload is malformed.",)
    initiator = _initiator_from_job_metadata(parent.job_metadata)
    expected_fields = {
        "invocation_id": parent.job_metadata["agent_run_invocation_id"],
        "command_name": AGENT_RUN_INVOKE_COMMAND,
        "command_origin": initiator.command_origin,
        "capability_name": AGENT_RUN_CAPABILITY_NAME,
        "requested_provider_id": parent.job_metadata["agent_provider_id"],
        "selected_provider_id": parent.job_metadata["agent_provider_id"],
        "selected_provider_plugin_id": parent.job_metadata["agent_provider_plugin_id"],
        "selected_capability_name": AGENT_RUN_CAPABILITY_NAME,
        "selected_risk_class": AGENT_RUN_RISK_CLASS,
        "payload_persisted": False,
        "response_data_persisted": False,
        "invocation_state": "succeeded" if succeeded else "provider_failed",
        "invocation_reason": (AGENT_RUN_COMPLETED_REASON if succeeded else failure_reason_code),
        "provider_error_type": None if succeeded else "provider_error",
        "provider_error_reason": None if succeeded else failure_reason_code,
        "response_error": None,
    }
    if initiator.caller_plugin_id is not None:
        expected_fields["schema_version"] = 1
        expected_fields["caller_plugin_id"] = initiator.caller_plugin_id
        if "initiator" in payload:
            expected_fields["initiator"] = None
    else:
        expected_fields["schema_version"] = 2
        expected_fields["initiator"] = initiator.payload
        if "caller_plugin_id" in payload:
            expected_fields["caller_plugin_id"] = None
    errors = []
    if any(payload.get(field) != value for field, value in expected_fields.items()):
        errors.append("outer agent trace identities or metadata are invalid.")
    if event.source != CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE:
        errors.append("outer agent trace source is invalid.")
    if event.actor_id != initiator.actor_id:
        errors.append("outer agent trace actor is invalid.")
    return (event if not errors else None), tuple(errors)


def _result_from_facts(
    *,
    validation_state: str,
    reason_code: str,
    parent: _ParentFacts,
    child: _ChildFacts,
    relation_facts: _RelationFacts,
    relation: Relation | None = None,
    relation_source: Event | None = None,
    outer: Event | None = None,
    closure: Event | None = None,
    errors: tuple[str, ...] = (),
) -> AgentRunFactValidationResult:
    if relation is None and len(relation_facts.relations) == 1:
        relation = relation_facts.relations[0]
    return AgentRunFactValidationResult(
        validation_state=validation_state,
        reason_code=reason_code,
        errors=tuple(_deduplicate(errors)),
        job=parent.job,
        run=parent.run,
        move=parent.move,
        agent_run_invocation_id=parent.job_metadata["agent_run_invocation_id"],
        child_model_invocation_id=child.child_model_invocation_id,
        intent_event=child.intent_event,
        started_event=child.started_event,
        terminal_event=child.terminal_event,
        child_trace_event=child.trace_event,
        relation=relation,
        relation_source_event=relation_source,
        outer_trace_event=outer,
        failure_closure_event=closure,
    )


def _invalid_from_parent(
    parent: _ParentFacts,
    *errors: str,
    reason_code: str = AGENT_RUN_LIFECYCLE_INVALID_REASON,
    child: _ChildFacts | None = None,
) -> AgentRunFactValidationResult:
    return AgentRunFactValidationResult(
        validation_state="invalid",
        reason_code=reason_code,
        errors=tuple(_deduplicate(errors)),
        job=parent.job,
        run=parent.run,
        move=parent.move,
        agent_run_invocation_id=parent.job_metadata["agent_run_invocation_id"],
        child_model_invocation_id=(None if child is None else child.child_model_invocation_id),
        intent_event=None if child is None else child.intent_event,
        started_event=None if child is None else child.started_event,
        terminal_event=None if child is None else child.terminal_event,
        child_trace_event=None if child is None else child.trace_event,
    )


def _invalid_result(
    *,
    reason_code: str,
    errors: tuple[str, ...],
) -> AgentRunFactValidationResult:
    return AgentRunFactValidationResult(
        validation_state="invalid",
        reason_code=reason_code,
        errors=tuple(_deduplicate(errors)),
    )


def _unavailable_result() -> AgentRunFactValidationResult:
    return AgentRunFactValidationResult(
        validation_state="unavailable",
        reason_code=AGENT_RUN_FACTS_UNAVAILABLE_REASON,
        errors=("agent run durable facts could not be read.",),
    )


def _runtime_event_touches(event: Event, *, job: Job, run: Run, move: Move) -> bool:
    payload = event.payload
    if event.event_type in {JOB_CREATED_EVENT_TYPE, JOB_STATE_CHANGED_EVENT_TYPE}:
        return payload.get("job_id") == job.id
    if event.event_type in {RUN_CREATED_EVENT_TYPE, RUN_STATE_CHANGED_EVENT_TYPE}:
        return payload.get("job_id") == job.id or payload.get("run_id") == run.id
    return payload.get("run_id") == run.id or payload.get("move_id") == move.id


def _agent_event_touches(event: Event, parent: _ParentFacts) -> bool:
    payload = event.payload
    return any(
        (
            payload.get("agent_run_invocation_id")
            == parent.job_metadata["agent_run_invocation_id"],
            payload.get("job_id") == parent.job.id,
            payload.get("run_id") == parent.run.id,
            payload.get("move_id") == parent.move.id,
        )
    )


def _relation_event_touches(
    event: Event,
    targets: set[tuple[str, str]],
) -> bool:
    if event.payload.get("relation_type") != AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE:
        return False
    participants = event.payload.get("participants")
    if not isinstance(participants, Sequence) or isinstance(participants, str | bytes | bytearray):
        return False
    return any(
        isinstance(participant, Mapping)
        and (participant.get("target_type"), participant.get("target_id")) in targets
        for participant in participants
    )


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
