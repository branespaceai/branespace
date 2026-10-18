from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.runtime import (
    Job,
    Move,
    Run,
)
from branespace.kernel.domain.substrate.events import require_non_empty
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.extensions.runtime import RuntimeStore
from branespace.kernel.services.agent_runs import (
    AGENT_RUN_FACTS_UNAVAILABLE_REASON,
    AgentRunFactValidationResult,
    validate_agent_run_facts,
)

from .dtos import AgentRunInspectionResult


def inspect_agent_run(
    home: Path | None,
    job_id: str,
    *,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None = None,
) -> AgentRunInspectionResult:
    """Inspect ADR-116 durable facts in one selected, read-only snapshot."""

    if storage_provider is None:
        raise TypeError("Agent Run inspection requires selected storage.")
    app_home = resolve_home(home)
    normalized_job_id = require_non_empty("job_id", job_id)

    try:
        with storage_provider.session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.require_current(
                storage.admitted_history if expected_history is None else expected_history
            )
            fallback_job, fallback_run, fallback_move = _fallback_runtime_identity(
                storage.runtime,
                normalized_job_id,
            )
            validation = validate_agent_run_facts(
                runtime=storage.runtime,
                events=storage.events,
                relations=storage.relations,
                job_id=normalized_job_id,
            )
            storage.history.require_current(history)
    except Exception:
        return _empty_inspection(
            app_home=app_home,
            job_id=normalized_job_id,
            state="unavailable",
            reason=AGENT_RUN_FACTS_UNAVAILABLE_REASON,
            errors=("agent run durable facts could not be read.",),
        )

    job = validation.job or fallback_job
    run = validation.run or fallback_run
    move = validation.move or fallback_move
    return AgentRunInspectionResult(
        app_home=app_home,
        job_id=normalized_job_id,
        inspection_state=validation.validation_state,
        inspection_reason=_inspection_reason(validation),
        agent_run_invocation_id=validation.agent_run_invocation_id,
        run_id=None if run is None else run.id,
        move_id=None if move is None else move.id,
        child_model_invocation_id=validation.child_model_invocation_id,
        job_state=None if job is None else job.state.value,
        run_state=None if run is None else run.state.value,
        move_state=None if move is None else move.state.value,
        relation_id=None if validation.relation is None else validation.relation.id,
        outer_trace_event_id=(
            None if validation.outer_trace_event is None else validation.outer_trace_event.id
        ),
        failure_closure_event_id=(
            None
            if validation.failure_closure_event is None
            else validation.failure_closure_event.id
        ),
        errors=validation.errors,
    )


def _fallback_runtime_identity(
    runtime: RuntimeStore,
    job_id: str,
) -> tuple[Job | None, Run | None, Move | None]:
    try:
        job = runtime.get_job(job_id)
    except Exception:
        return None, None, None
    if job is None:
        return None, None, None
    try:
        runs = runtime.list_runs_for_job(job.id)
    except Exception:
        return job, None, None
    if len(runs) != 1:
        return job, None, None
    run = runs[0]
    try:
        moves = runtime.list_moves_for_run(run.id)
    except Exception:
        return job, run, None
    move = moves[0] if len(moves) == 1 else None
    return job, run, move


def _inspection_reason(validation: AgentRunFactValidationResult) -> str:
    if validation.validation_state == "interrupted":
        return "agent run has a canonical interrupted running state."
    if validation.validation_state == "completed":
        return "agent run completed with canonical durable facts."
    return validation.reason_code


def _empty_inspection(
    *,
    app_home: Path,
    job_id: str,
    state: str,
    reason: str,
    errors: tuple[str, ...],
) -> AgentRunInspectionResult:
    return AgentRunInspectionResult(
        app_home=app_home,
        job_id=job_id,
        inspection_state=state,
        inspection_reason=reason,
        agent_run_invocation_id=None,
        run_id=None,
        move_id=None,
        child_model_invocation_id=None,
        job_state=None,
        run_state=None,
        move_state=None,
        relation_id=None,
        outer_trace_event_id=None,
        failure_closure_event_id=None,
        errors=errors,
    )
