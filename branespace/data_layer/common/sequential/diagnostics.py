"""Lifecycle checks and bounded facts for sequential failed model diagnostics."""

from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    pending_computer_approval_matches_root,
)
from branespace.kernel.ports.tools.inspection import SequentialInspectionRows


def run_and_delegation_id(job, runs):
    if len(runs) != 1:
        raise ValueError("sequential Job must own exactly one Run.")
    run = runs[0]
    delegation_id = job.payload.get("delegation_id")
    if type(delegation_id) is not str:
        raise ValueError("sequential Job metadata lacks its delegation id.")
    return run, delegation_id


def require_lifecycle_root(job, run, delegation, prefix):
    if delegation is None or prefix is None:
        raise ValueError("sequential lifecycle root is incomplete.")
    if (
        delegation.scope.job_id != job.id
        or delegation.scope.run_id != run.id
        or prefix.delegation_id != delegation.delegation_id
        or prefix.run_id != run.id
    ):
        raise ValueError("sequential lifecycle root is contradictory.")


def observation_memory_ids(terminals):
    ids = tuple(
        event_id
        for terminal in terminals
        for event_id in (
            terminal.payload.get("memory_intent_event_id"),
            terminal.payload.get("memory_outcome_event_id"),
        )
        if type(event_id) is str
    )
    return tuple(dict.fromkeys(ids))


def prior_recall_id(outer):
    ids = {
        event.payload.get("memory_recall_move_id")
        for event in outer
        if event.payload.get("memory_recall_move_id") is not None
    }
    if len(ids) != 1:
        return None
    recall_id = next(iter(ids))
    return recall_id if type(recall_id) is str else None


def model_events(read, connection, *, move, vocabulary):
    outer = read(
        connection,
        event_types=(vocabulary.model_selection_event_type, vocabulary.model_intent_event_type),
        json_field="move_id",
        value=move.id,
        limit=3,
    )
    children = {
        event.payload.get("child_model_invocation_id")
        for event in outer
        if event.event_type == vocabulary.model_intent_event_type
        and type(event.payload.get("child_model_invocation_id")) is str
    }
    child_facts = tuple(
        event
        for child in children
        for event in read(
            connection,
            event_types=(
                vocabulary.model_started_event_type,
                *vocabulary.model_terminal_event_types,
                vocabulary.invocation_trace_event_type,
            ),
            json_field="invocation_id",
            value=child,
            limit=4,
        )
    )
    return outer, child_facts


def invocation_events(read, connection, *, delegation, vocabulary):
    def events(*event_types):
        return read(
            connection,
            event_types=event_types,
            json_field="invocation_id",
            value=delegation.scope.invocation_id,
            limit=2,
        )

    return (
        events(vocabulary.invocation_trace_event_type),
        events(vocabulary.failure_closure_event_type, vocabulary.cancellation_closure_event_type),
        events(vocabulary.observation_claim_event_type),
        events(vocabulary.observation_terminal_event_type),
    )


def failed_model_rows(
    *,
    job,
    run,
    delegation,
    total,
    aggregate,
    tail,
    success,
    closures,
    claims,
    observation_terminals,
    observation_memory,
    outer_shape,
    quarantined,
    pending_approval,
):
    if pending_approval is not None and not pending_computer_approval_matches_root(
        pending_approval,
        job=job,
        run=run,
        delegation=delegation,
        next_callback_ordinal=total + 1,
    ):
        raise ValueError("pending computer approval lineage is contradictory.")
    pending_affinity = (None, None)
    if pending_approval is not None:
        pending_affinity = (
            pending_approval.payload["worker_generation_id"],
            pending_approval.payload["presenter_session_id"],
        )
    return SequentialInspectionRows(
        job=job,
        run=run,
        delegation=delegation,
        observed_total=total,
        completed_prefix_count=aggregate["completed"],
        completed_computer_count=aggregate["completed_computer_moves"],
        running_computer_count=aggregate["running_computer_moves"],
        page=(),
        tail=tail,
        next_after_sequence=None,
        success_events=success,
        closure_events=closures,
        observation_claim_events=claims,
        observation_terminal_events=observation_terminals,
        observation_memory_events=observation_memory,
        outer_shape_valid=outer_shape,
        resource_quarantined=quarantined,
        pending_computer_approval_id=(
            None if pending_approval is None else pending_approval.approval_id
        ),
        pending_computer_approval_state=(
            None if pending_approval is None else pending_approval.state.value
        ),
        pending_computer_approval_worker_generation_id=pending_affinity[0],
        pending_computer_approval_presenter_session_id=pending_affinity[1],
    )
