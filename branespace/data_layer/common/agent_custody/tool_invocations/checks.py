"""Validate a tool Move and settled invocation history in the caller's existing snapshot."""

from dataclasses import replace

from branespace.data_layer.common.agent_custody.tool_invocations.pending_history import (
    read_budget_parents,
)
from branespace.data_layer.common.agent_custody.tool_invocations.readback_set import (
    read_invocation_history,
)
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_MOVE_TYPE,
    RunToolLimits,
    ToolInvocationReservation,
    tool_invocation_move_metadata,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_ARGUMENT_BYTES,
    MAX_RESULT_BYTES,
    MAX_TOOL_CALLS,
    require_correlation_id,
    require_digest,
)
from branespace.kernel.ports.tools.invocations import (
    ToolInvocationPersistenceError,
    ToolInvocationRecord,
)


def _require_current(
    self, expected: ToolInvocationRecord, *, check_move_state: bool = True, _acquired=None
) -> ToolInvocationRecord:
    if type(expected) is not ToolInvocationRecord:
        raise ToolInvocationPersistenceError("tool_invocation_record_invalid")
    current = self._read(
        expected.reservation.payload["invocation_id"],
        check_move_state=check_move_state,
        **({} if _acquired is None else {"_acquired": _acquired}),
    )
    if current is not None and (not check_move_state):
        if (
            expected.move.state is not MoveState.RUNNING
            or current.move.state is not MoveState.COMPLETED
        ):
            raise ToolInvocationPersistenceError("tool_invocation_compare_and_set_lost")
        expected = replace(
            expected,
            move=replace(
                expected.move, state=MoveState.COMPLETED, updated_at=current.move.updated_at
            ),
        )
    if current is None or current != expected:
        raise ToolInvocationPersistenceError("tool_invocation_compare_and_set_lost")
    return current


def live_parent_values(reservation, approval, move_state):
    return (
        reservation.payload["move_id"],
        approval["run_id"],
        approval["job_id"],
        approval["source_model_move_id"],
        move_state,
    )


def require_reservation_prefix(store, exact: ToolInvocationReservation) -> None:
    from branespace.data_layer.common.agent_custody.tool_invocations.commands import (
        confirmed_reservation_prefix,
    )

    if not confirmed_reservation_prefix(store, exact):
        store._require_live(exact)
        store._require_new_move_prefix(exact)
    store._require_budget(exact)


def _require_new_move_prefix(self, reservation: ToolInvocationReservation) -> None:
    approved = reservation.approval
    moves = self._runtime.list_moves_for_run(approved.payload["run_id"])
    if (
        len(moves) < 2
        or moves[-1].id != reservation.payload["move_id"]
        or moves[-2].id != approved.payload["source_model_move_id"]
        or any(move.sequence != index for index, move in enumerate(moves, 1))
        or any(move.state is not MoveState.COMPLETED for move in moves[:-1])
        or moves[-1].payload
        != tool_invocation_move_metadata(
            invocation_id=reservation.payload["invocation_id"], approval=approved
        )
        or moves[-1].move_type != TOOL_INVOCATION_MOVE_TYPE
    ):
        raise ToolInvocationPersistenceError("tool_invocation_prefix_invalid")


def reservation_call_ordinal(store, reservation, approval, inputs) -> int:
    return store._available_call_ordinal(
        job_id=approval["job_id"],
        run_id=approval["run_id"],
        worker_generation=approval["worker_generation"],
        source_model_move_id=approval["source_model_move_id"],
        proposal_id=approval["proposal_id"],
        binding_digest=approval["saved_profile_tool_binding_digest"],
        limits=RunToolLimits(reservation.payload["limits"]),
        argument_bytes=reservation.payload["argument_bytes"],
        result_limit_bytes=reservation.payload["result_limit_bytes"],
        pending_move_id=reservation.payload["move_id"],
        nonce=reservation.payload["nonce"],
        **({} if inputs is None else {"_history_inputs": inputs}),
    )


def _available_call_ordinal(
    self,
    *,
    job_id,
    run_id,
    worker_generation,
    source_model_move_id,
    proposal_id,
    binding_digest,
    limits,
    argument_bytes,
    result_limit_bytes,
    pending_move_id=None,
    nonce=None,
    _history_inputs=None,
):
    for identity in (job_id, run_id, worker_generation, source_model_move_id, proposal_id):
        require_correlation_id(identity)
    require_digest(binding_digest)
    rejection_query, history_readers = self._pending_readers()
    acquired = None
    if _history_inputs is None:
        rejected = self._proposal_rejected(source_model_move_id)
    else:
        acquired = _history_inputs.acquire(
            run_id=run_id,
            job_id=job_id,
            rejection=(source_model_move_id, rejection_query),
        )
        rejected = _history_inputs.rejected()
    if rejected:
        raise ToolInvocationPersistenceError("tool_proposal_already_rejected")
    limits = checked_run_limits(limits, argument_bytes, result_limit_bytes)
    rows = acquired if acquired is not None else self._reservation_rows(run_id)
    if len(rows) >= MAX_TOOL_CALLS:
        raise ToolInvocationPersistenceError("tool_call_budget_exhausted")
    dialect, readback = self._invocation_readers()
    previous = read_invocation_history(self, rows, dialect=dialect, implementations=readback)
    expected_moves = expected_tool_moves(
        previous,
        limits=limits,
        nonce=nonce,
        job_id=job_id,
        run_id=run_id,
        worker_generation=worker_generation,
        proposal_id=proposal_id,
        pending_move_id=pending_move_id,
    )
    moves, run, job = read_budget_parents(
        self,
        run_id,
        job_id,
        _history_inputs,
        history_readers,
        pending_move_id=pending_move_id,
    )
    require_live_prefix(
        moves,
        run,
        job,
        expected_moves,
        pending_move_id=pending_move_id,
        job_id=job_id,
        source_model_move_id=source_model_move_id,
    )
    return next_call_ordinal(
        previous,
        binding_digest=binding_digest,
        limits=limits,
        argument_bytes=argument_bytes,
        result_limit_bytes=result_limit_bytes,
    )


def checked_run_limits(limits, argument_bytes, result_limit_bytes):
    if (
        type(limits) is not RunToolLimits
        or type(argument_bytes) is not int
        or not 2 <= argument_bytes <= MAX_ARGUMENT_BYTES
        or type(result_limit_bytes) is not int
        or not 1 <= result_limit_bytes <= MAX_RESULT_BYTES
    ):
        raise ToolInvocationPersistenceError("tool_run_budget_binding_changed")
    return limits.payload


def expected_tool_moves(
    previous, *, limits, nonce, job_id, run_id, worker_generation, proposal_id, pending_move_id
):
    for record in previous:
        if (
            record is None
            or record.settlement is None
            or record.settlement["recovery"] == "stop"
            or record.reservation.payload["limits"] != limits
            or (nonce is not None and record.reservation.payload["nonce"] == nonce)
            or tuple(
                record.reservation.approval.payload[key]
                for key in ("job_id", "run_id", "worker_generation")
            )
            != (job_id, run_id, worker_generation)
            or record.reservation.approval.payload["proposal_id"] == proposal_id
        ):
            raise ToolInvocationPersistenceError("tool_run_budget_binding_changed")
    expected_moves = {record.reservation.payload["move_id"] for record in previous}
    if pending_move_id is not None:
        expected_moves.add(pending_move_id)
    return expected_moves


def require_live_prefix(
    moves, run, job, expected_moves, *, pending_move_id, job_id, source_model_move_id
) -> None:
    completed_prefix = moves if pending_move_id is None else moves[:-1]
    if (
        run is None
        or job is None
        or run.job_id != job_id
        or (run.state is not RunState.RUNNING)
        or (job.state is not JobState.RUNNING)
        or (not completed_prefix)
        or (completed_prefix[-1].id != source_model_move_id)
        or (completed_prefix[-1].move_type != "agent.run.model_inference.v1")
        or any(move.state is not MoveState.COMPLETED for move in completed_prefix)
        or any((move.sequence != index for index, move in enumerate(moves, 1)))
    ):
        raise ToolInvocationPersistenceError("tool_invocation_parent_not_live")
    actual_moves = {move.id for move in moves if move.move_type == TOOL_INVOCATION_MOVE_TYPE}
    if expected_moves != actual_moves:
        raise ToolInvocationPersistenceError("tool_run_move_prefix_unconfirmed")


def next_call_ordinal(
    previous, *, binding_digest, limits, argument_bytes, result_limit_bytes
) -> int:
    selected = [
        item
        for item in previous
        if item.reservation.approval.payload["saved_profile_tool_binding_digest"] == binding_digest
    ]
    if any(
        item.settlement["recovery"] in ("tool_disabled_for_run", "user_action_required")
        for item in selected
    ):
        raise ToolInvocationPersistenceError("tool_disabled_for_run")
    per_tool = next(
        (item for item in limits["per_tool"] if item["binding_digest"] == binding_digest), None
    )
    if per_tool is None:
        raise ToolInvocationPersistenceError("tool_run_budget_binding_changed")
    for records, bounds in ((previous, limits), (selected, per_tool)):
        if (
            len(records) + 1 > bounds["maximum_calls"]
            or sum(item.reservation.payload["argument_bytes"] for item in records) + argument_bytes
            > bounds["maximum_argument_bytes"]
            or sum(item.settlement["result_bytes"] for item in records) + result_limit_bytes
            > bounds["maximum_result_bytes"]
        ):
            raise ToolInvocationPersistenceError("tool_run_budget_exhausted")
    return len(previous) + 1
