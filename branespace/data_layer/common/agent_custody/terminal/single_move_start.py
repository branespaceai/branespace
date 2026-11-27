"""Start the complete single-Move Run and return its actual running rows and six event receipts."""

from branespace.data_layer.common.agent_custody.graph_sets.events import _ordered_values
from branespace.data_layer.common.agent_custody.terminal import runtime_batch
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    JOB_STATE_CHANGED_EVENT_TYPE,
    MOVE_CREATED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
    RUN_STATE_CHANGED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
    JobState,
    MoveState,
    RunState,
    require_non_empty,
    validate_job_transition,
    validate_move_transition,
    validate_payload,
    validate_run_transition,
)
from branespace.kernel.domain.substrate.events import validate_optional_actor_id
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.extensions.runtime.service import (
    job_creation_payload,
    job_transition_payload,
    move_creation_payload,
    move_transition_payload,
    run_creation_payload,
    run_transition_payload,
)


def initialize(
    writer, identities, *, job_type, job_payload, job_actor, run_actor, move_type, move_payload
):
    job_id, run_id, move_id = identities
    job_actor, run_actor = (
        validate_optional_actor_id(job_actor),
        validate_optional_actor_id(run_actor),
    )
    job_type, move_type = (
        require_non_empty("job_type", job_type),
        require_non_empty("move_type", move_type),
    )
    validate_payload(job_payload)
    validate_payload(move_payload)
    job_payload, move_payload = to_json_compatible(job_payload), to_json_compatible(move_payload)
    validate_job_transition(JobState.QUEUED, JobState.RUNNING)
    validate_run_transition(RunState.QUEUED, RunState.RUNNING)
    validate_move_transition(MoveState.PENDING, MoveState.RUNNING)
    changes = (
        (
            JOB_CREATED_EVENT_TYPE,
            job_actor,
            job_creation_payload(job_id, job_type, JobState.QUEUED, job_payload),
        ),
        (
            JOB_STATE_CHANGED_EVENT_TYPE,
            job_actor,
            job_transition_payload(job_id, JobState.QUEUED, JobState.RUNNING),
        ),
        (RUN_CREATED_EVENT_TYPE, run_actor, run_creation_payload(run_id, job_id, RunState.QUEUED)),
        (
            RUN_STATE_CHANGED_EVENT_TYPE,
            run_actor,
            run_transition_payload(run_id, job_id, RunState.QUEUED, RunState.RUNNING),
        ),
        (
            MOVE_CREATED_EVENT_TYPE,
            run_actor,
            move_creation_payload(move_id, run_id, 1, move_type, MoveState.PENDING, move_payload),
        ),
        (
            MOVE_STATE_CHANGED_EVENT_TYPE,
            run_actor,
            move_transition_payload(move_id, run_id, MoveState.PENDING, MoveState.RUNNING),
        ),
    )
    expected = tuple(
        dict(event_type=kind, source=RUNTIME_EVENT_SOURCE, actor_id=actor, payload=payload)
        for kind, actor, payload in changes
    )
    events = _ordered_values(
        writer.dialect, expected, {(kind, RUNTIME_EVENT_SOURCE) for kind, _, _ in changes}
    )
    if (
        events is None
        or runtime_batch.allocate(
            writer,
            job_type=job_type,
            job_payload=job_payload,
            move_type=move_type,
            move_payload=move_payload,
            start=(identities, events),
        )
        is None
    ):
        return NotImplemented
    job, run, move = runtime_batch.read_receipt(
        writer, identities, events=events, expected=expected
    )
    if (
        (job.id, run.id, move.id) != identities
        or run.job_id != job.id
        or move.run_id != run.id
        or move.sequence != 1
        or job.state is not JobState.RUNNING
        or run.state is not RunState.RUNNING
        or move.state is not MoveState.RUNNING
        or (job.job_type, move.move_type) != (job_type, move_type)
        or to_json_compatible(job.payload) != job_payload
        or to_json_compatible(move.payload) != move_payload
    ):
        raise TransactionScopeError("Running Job, Run and Move differ from their initialization.")
    return job, run, move
