"""Strict parent lifecycle facts for agent-run classification."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.agents.memory_aware.memory_aware_facts import (
    parse_agent_run_memory_aware_job_metadata_payload,
    parse_agent_run_memory_aware_move_metadata_payload,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AGENT_RUN_MEMORY_AWARE_JOB_METADATA_SCHEMA_ID,
    AgentRunMemoryAwareContractValidationError,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    parse_agent_run_job_metadata_payload,
    parse_agent_run_move_metadata_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_JOB_METADATA_SCHEMA_ID,
    AGENT_RUN_JOB_METADATA_V2_SCHEMA_ID,
    AGENT_RUN_JOB_TYPE,
    AGENT_RUN_MOVE_TYPE,
    AgentRunContractValidationError,
)
from branespace.kernel.domain.agents.runs.managed_execution import MANAGED_JOB_METADATA_SCHEMA_ID
from branespace.kernel.domain.extensions.runtime import (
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
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.extensions.runtime import RuntimeStore, SingleMoveRows
from branespace.kernel.ports.substrate.events import EventReadWindow
from branespace.kernel.services.agent_runs.event_candidates import (
    agent_root_windows,
    child_event_types,
    read_windows,
)
from branespace.kernel.services.agent_runs.fact_contracts import (
    AgentRunEventReader,
    AgentRunLifecycleIdentity,
    _AgentRunFactReadUnavailable,
    _deduplicate,
    _event_exact,
    _exact_count_error,
    _strictly_increasing,
)

_RUNTIME_EVENT_TYPES = (
    JOB_CREATED_EVENT_TYPE,
    JOB_STATE_CHANGED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
    RUN_STATE_CHANGED_EVENT_TYPE,
    MOVE_CREATED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
)


@dataclass(frozen=True, slots=True)
class _ParentFacts:
    jobs: tuple[Job, ...]
    job: Job
    run: Run
    move: Move
    job_metadata: Mapping[str, Any]
    move_metadata: Mapping[str, Any]
    execution_profile: str
    durable_state: str
    lifecycle_events: tuple[Event, ...]
    agent_events: tuple[Event, ...] | None = None
    relation_evidence: tuple | None = None

    @property
    def move_running_event(self) -> Event:
        return self.lifecycle_events[5]

    @property
    def terminal_lifecycle_events(self) -> tuple[Event, ...]:
        return self.lifecycle_events[6:]


def _read_parent_facts(
    *,
    runtime: RuntimeStore,
    events: AgentRunEventReader,
    job_id: str,
    model_event_types=(),
    relations=None,
    locator=None,
    acquired=None,
) -> tuple[_ParentFacts | None, tuple[str, ...]]:
    candidates = NotImplemented
    try:
        grouped = NotImplemented
        read = getattr(type(runtime), "read_single_move_evidence", None)
        if acquired is not None:
            grouped, candidates = acquired
        elif (
            read is not None
            and type(locator) is AgentRunLifecycleIdentity
            and locator.job_id == job_id
        ):
            roots, _ = agent_root_windows(
                model_event_types,
                invocation=locator.agent_run_invocation_id,
                job_id=job_id,
                run_id=locator.run_id,
                move_id=locator.move_id,
                relation_locators=True,
            )
            result = read(
                runtime,
                job_id,
                events=events,
                roots=roots,
                windows=_runtime_windows(job_id, locator.run_id, locator.move_id),
                child_types=child_event_types(model_event_types),
                relations=relations,
                move_id=locator.move_id,
            )
            if result is not NotImplemented:
                grouped, candidates = result
        if (
            grouped is NotImplemented
            and getattr(type(runtime), "single_move_rows", None) is not None
        ):
            grouped = runtime.single_move_rows(job_id)
        job = grouped.job if type(grouped) is SingleMoveRows else runtime.get_job(job_id)
    except RuntimeValidationError, ValueError, TypeError, RecursionError:
        return None, ("agent run job row is malformed.",)
    except Exception as exc:
        raise _AgentRunFactReadUnavailable from exc
    if job is None:
        return None, (_exact_count_error("job row", 0),)

    try:
        jobs = (
            (job,) if acquired is not None else _read_job_candidates(runtime, job, grouped=grouped)
        )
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
        job_metadata = _parse_job_metadata_for_schema(job.payload)
    except AgentRunContractValidationError, AgentRunMemoryAwareContractValidationError:
        return None, (*errors, "agent run job metadata is malformed.")

    invocation_id = job_metadata["agent_run_invocation_id"]
    invocation_jobs: list[Job] = []
    for candidate in jobs:
        if candidate.job_type != AGENT_RUN_JOB_TYPE:
            continue
        try:
            candidate_metadata = _parse_job_metadata_for_schema(candidate.payload)
        except AgentRunContractValidationError, AgentRunMemoryAwareContractValidationError:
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
        runs = (
            (() if grouped.run is None else (grouped.run,))
            if type(grouped) is SingleMoveRows
            else runtime.list_runs_for_job(job.id)
        )
    except RuntimeValidationError, ValueError, TypeError, RecursionError:
        return None, (*errors, "runtime run rows are malformed.")
    except Exception as exc:
        raise _AgentRunFactReadUnavailable from exc
    if len(runs) != 1:
        return None, (*errors, _exact_count_error("run for job", len(runs)))
    run = runs[0]

    try:
        moves = (
            (() if grouped.move is None else (grouped.move,))
            if type(grouped) is SingleMoveRows
            else runtime.list_moves_for_run(run.id)
        )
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
        move_metadata = _parse_move_metadata_for_profile(
            move.payload,
            execution_profile=job_metadata["execution_profile"],
        )
    except AgentRunContractValidationError, AgentRunMemoryAwareContractValidationError:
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
        combined = NotImplemented
        read = getattr(type(events), "read_model_run_candidates", None)
        if (
            not errors
            and (acquired is not None or callable(read))
            and model_event_types
            and job_metadata["execution_profile"] != AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE
        ):
            if candidates is not NotImplemented and (invocation_id, job.id, run.id, move.id) == (
                locator.agent_run_invocation_id,
                locator.job_id,
                locator.run_id,
                locator.move_id,
            ):
                combined = candidates
            else:
                roots, _ = agent_root_windows(
                    model_event_types,
                    invocation=invocation_id,
                    job_id=job.id,
                    run_id=run.id,
                    move_id=move.id,
                    relation_locators=True,
                )
                combined = read(
                    events,
                    _runtime_windows(job.id, run.id, move.id),
                    roots,
                    child_event_types(model_event_types),
                    relations=relations,
                    move_id=move.id,
                )
        if combined is NotImplemented:
            runtime_events = _read_runtime_candidates(events, job=job, run=run, move=move)
            agent_events = relation_evidence = None
        else:
            runtime_events, agent_events, relation_evidence = combined
    except Exception as exc:
        # A candidate acquisition failure cannot prove structural corruption
        # of this parent. Older readers may still acquire a global inventory.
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
            execution_profile=job_metadata["execution_profile"],
            durable_state=durable_state,
            lifecycle_events=lifecycle_events,
            agent_events=agent_events,
            relation_evidence=relation_evidence,
        ),
        (),
    )


def _read_job_candidates(runtime, job, *, grouped=None):
    """Keep every same-invocation Job without materializing unrelated history."""
    read = getattr(runtime, "read_jobs_for_agent_invocation", None)
    try:
        metadata = _parse_job_metadata_for_schema(job.payload)
    except AgentRunContractValidationError, AgentRunMemoryAwareContractValidationError:
        metadata = None
    if (
        read is None
        or getattr(read, "__func__", None) is RuntimeStore.read_jobs_for_agent_invocation
        or metadata is None
        or job.job_type != AGENT_RUN_JOB_TYPE
    ):
        return runtime.list_jobs()
    if (
        type(grouped) is SingleMoveRows
        and grouped.unique_invocation_id == metadata["agent_run_invocation_id"]
    ):
        return (job,)
    found = []
    identities = set()
    while True:
        page = read(
            job_type=AGENT_RUN_JOB_TYPE,
            invocation_id=metadata["agent_run_invocation_id"],
            limit=100,
            offset=len(found),
        )
        if page is NotImplemented:
            return runtime.list_jobs()
        if len(page) > 100 or any(candidate.id in identities for candidate in page):
            raise _AgentRunFactReadUnavailable
        found.extend(page)
        identities.update(candidate.id for candidate in page)
        if len(page) < 100:
            return tuple(found)


def _read_runtime_candidates(events, *, job, run, move):
    """Read the complete union used by _runtime_event_touches in the same cut.

    A contradictory event may name the right parent and the wrong child, or
    vice versa. Separate overlapping windows retain both cases. Page each
    window rather than limiting the history or hiding a later contradiction.
    Older inspection readers keep their original complete inventory path.
    """
    read = getattr(events, "read_event_windows", None)
    if read is None:
        return events.list_events_by_type(event_types=_RUNTIME_EVENT_TYPES)
    return read_windows(read, _runtime_windows(job.id, run.id, move.id))


def _runtime_windows(job_id, run_id, move_id):
    return (
        EventReadWindow(_RUNTIME_EVENT_TYPES[:2], 256, job_id=job_id),
        EventReadWindow(_RUNTIME_EVENT_TYPES[2:4], 256, job_id=job_id),
        EventReadWindow(_RUNTIME_EVENT_TYPES[2:4], 256, run_id=run_id),
        EventReadWindow(_RUNTIME_EVENT_TYPES[4:], 256, run_id=run_id),
        EventReadWindow(_RUNTIME_EVENT_TYPES[4:], 256, move_id=move_id),
    )


def _parse_job_metadata_for_schema(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    schema_id = payload.get("schema_id") if isinstance(payload, Mapping) else None
    if schema_id == AGENT_RUN_MEMORY_AWARE_JOB_METADATA_SCHEMA_ID:
        return parse_agent_run_memory_aware_job_metadata_payload(payload)
    if schema_id in {
        AGENT_RUN_JOB_METADATA_SCHEMA_ID,
        AGENT_RUN_JOB_METADATA_V2_SCHEMA_ID,
        MANAGED_JOB_METADATA_SCHEMA_ID,
    }:
        return parse_agent_run_job_metadata_payload(payload)
    raise AgentRunContractValidationError("agent run job metadata schema is unsupported.")


def _parse_move_metadata_for_profile(
    payload: Mapping[str, Any],
    *,
    execution_profile: str,
) -> Mapping[str, Any]:
    if execution_profile == AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE:
        return parse_agent_run_memory_aware_move_metadata_payload(payload)
    return parse_agent_run_move_metadata_payload(payload)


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
