"""Exact role and receipt evidence through one selected persistence session."""

from branespace.app.services.agents.runs.sequential.inspection.selected_facts import (
    computer_rows as computer_rows,
)
from branespace.app.services.agents.runs.sequential.inspection.selected_facts import (
    memory_rows as memory_rows,
)
from branespace.app.services.agents.runs.sequential.inspection.selected_facts import (
    model_rows as model_rows,
)
from branespace.app.services.agents.runs.sequential.inspection.selected_facts import (
    native_rows as native_rows,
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
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition_facts import (
    ACQUISITION_INTENT_EVENT_TYPE,
    ACQUISITION_RELATION_TYPE,
    ACQUISITION_TERMINAL_EVENT_TYPE,
)
from branespace.kernel.domain.tools.agent.values.primitives import MAX_PROPOSALS
from branespace.kernel.ports.tools.inspection import (
    FunctionToolReceiptRows,
    FunctionToolRunReadError,
    SequentialMoveFactRows,
)


def acquisition_rows(storage, move, *, prior_computer_count):
    facts = storage.events.list_events_by_type(
        event_types=(ACQUISITION_INTENT_EVENT_TYPE, ACQUISITION_TERMINAL_EVENT_TYPE),
        move_id=move.id,
        limit=3,
    )
    relations = storage.relations.list_relations_for_target_by_types(
        target_type="move",
        target_id=move.id,
        relation_types=(ACQUISITION_RELATION_TYPE,),
        limit=2,
    )
    return SequentialMoveFactRows(move, facts, relations, None, prior_computer_count)


def receipt_source_ids(rows):
    sources = tuple(
        dict.fromkeys(
            [a.payload["source_model_move_id"] for a in rows.approvals]
            + [e.payload["source_model_move_id"] for e in rows.rejections]
        )
    )
    if len(sources) > MAX_PROPOSALS:
        raise ValueError("selected_inspection_source_limit")
    return sources


def receipt_rows(storage, job_id):
    """Internal first half of the complete prefix proof in selected.read_run_rows."""
    job = storage.runtime.get_job(job_id)
    if job is None:
        return None
    if job.job_type != SEQUENTIAL_AGENT_RUN_JOB_TYPE:
        raise ValueError("selected_inspection_job_type_invalid")
    metadata = validate_recorded_sequential_agent_run_job_metadata(job.payload)
    if metadata["execution_profile"] not in SELECTED_FUNCTION_TOOL_PROFILES:
        raise FunctionToolRunReadError("selected_inspection_profile_unavailable")
    runs = storage.runtime.read_runs_for_job(job_id=job.id, limit=2)
    if len(runs) != 1:
        raise ValueError("selected_inspection_run_not_unique")
    run = runs[0]
    root_events = (
        *storage.events.list_events_by_type(
            event_types=(JOB_CREATED_EVENT_TYPE,), job_id=job.id, limit=2
        ),
        *storage.events.list_events_by_type(
            event_types=(RUN_CREATED_EVENT_TYPE,), run_id=run.id, limit=2
        ),
    )
    if len(root_events) != 2:
        raise ValueError("selected_inspection_root_not_unique")
    delegation = storage.sequential_delegations.get(metadata["delegation_id"])
    if delegation is None or delegation.scope.run_id != run.id or delegation.scope.job_id != job.id:
        raise ValueError("selected_inspection_delegation_invalid")
    invocations = storage.tool_invocations.list_for_run(run.id)
    approvals = storage.tool_approvals.list_for_run(run.id)
    rejections = storage.tool_rejections.list_for_run(run.id)
    invocation_events = tuple(
        storage.events.get_event(event_id)
        for record in invocations
        for event_id in (
            record.reservation_event_id,
            record.dispatch_event_id,
            record.settlement_event_id,
        )
        if event_id is not None
    )
    if any(event is None for event in invocation_events):
        raise ValueError("selected_inspection_invocation_event_missing")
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
    )
