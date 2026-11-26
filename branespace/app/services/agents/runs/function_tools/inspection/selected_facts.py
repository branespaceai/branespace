"""Exact role and receipt evidence through one selected persistence session."""

from branespace.app.services.agents.runs.function_tools.inspection.proposal_history import (
    app_dispatches_for_rejections,
)
from branespace.app.services.agents.sessions.personal.storage import SELECTED_FUNCTION_TOOL_PROFILES
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
)
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
)
from branespace.kernel.domain.tools.agent.values.primitives import MAX_PROPOSALS
from branespace.kernel.ports.substrate.events import EventReadWindow
from branespace.kernel.ports.tools.inspection import (
    FunctionToolReceiptRows,
    FunctionToolRunReadError,
)


def receipt_source_ids(rows):
    sources = tuple(
        dict.fromkeys(
            [a.payload["source_model_move_id"] for a in rows.approvals]
            + [e.payload["source_model_move_id"] for e in rows.rejections]
            + [e.payload["source_model_move_id"] for e in rows.app_dispatches]
        )
    )
    if len(sources) > MAX_PROPOSALS:
        raise ValueError("selected_inspection_source_limit")
    return sources


def receipt_rows(storage, job_id, *, acquired=None):
    """Internal first half of the complete prefix proof in selected.read_run_rows."""
    job = storage.runtime.get_job(job_id) if acquired is None else acquired.job
    if job is None:
        return None
    if job.job_type != SEQUENTIAL_AGENT_RUN_JOB_TYPE:
        raise ValueError("selected_inspection_job_type_invalid")
    metadata = validate_recorded_sequential_agent_run_job_metadata(job.payload)
    if metadata["execution_profile"] not in SELECTED_FUNCTION_TOOL_PROFILES:
        raise FunctionToolRunReadError("selected_inspection_profile_unavailable")
    runs = (
        storage.runtime.read_runs_for_job(job_id=job.id, limit=2)
        if acquired is None
        else (acquired.run,)
    )
    if len(runs) != 1:
        raise ValueError("selected_inspection_run_not_unique")
    run = runs[0]
    roots = storage.events.read_event_windows(
        (
            EventReadWindow((JOB_CREATED_EVENT_TYPE,), 2, job_id=job.id),
            EventReadWindow((RUN_CREATED_EVENT_TYPE,), 2, run_id=run.id),
        )
    )
    root_events = tuple(event for group in roots for event in group)
    if len(root_events) != 2:
        raise ValueError("selected_inspection_root_not_unique")
    delegation = storage.sequential_delegations.get(metadata["delegation_id"])
    if delegation is None or delegation.scope.run_id != run.id or delegation.scope.job_id != job.id:
        raise ValueError("selected_inspection_delegation_invalid")
    invocations = storage.tool_invocations.list_for_run(run.id)
    approvals = storage.tool_approvals.list_for_run(run.id)
    rejections = storage.tool_rejections.list_for_run(run.id)
    invocation_events = storage.events.get_events(
        tuple(
            event_id
            for record in invocations
            for event_id in (
                record.reservation_event_id,
                record.dispatch_event_id,
                record.settlement_event_id,
            )
            if event_id is not None
        )
    )
    if any(event is None for event in invocation_events):
        raise ValueError("selected_inspection_invocation_event_missing")
    app_dispatches = app_dispatches_for_rejections(
        storage.events, run.id, metadata["execution_profile"], rejections
    )
    return FunctionToolReceiptRows(
        job,
        run,
        delegation,
        root_events,
        invocations,
        approvals,
        rejections,
        (),  # The caller supplies source models from its proven, ordered prefix.
        invocation_events,
        app_dispatches,
    )
