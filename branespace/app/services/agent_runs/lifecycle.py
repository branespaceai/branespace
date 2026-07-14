from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agent_runs import (
    AGENT_RUN_JOB_TYPE,
    AGENT_RUN_MOVE_TYPE,
    AgentRunInitiator,
    agent_run_job_metadata_payload_for_initiator,
    agent_run_move_metadata_payload,
)
from branespace.kernel.domain.runtime import (
    Job,
    JobState,
    Move,
    MoveState,
    Run,
    RunState,
)
from branespace.kernel.ports.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScope,
)
from branespace.kernel.services.runtime.service import RuntimeService

INITIALIZATION_UNAVAILABLE_REASON = "agent lifecycle initialization unavailable."
INITIALIZATION_OUTCOME_UNKNOWN_REASON = "agent lifecycle initialization outcome unknown."


@dataclass(frozen=True, slots=True)
class AgentRunLifecycle:
    job_id: str
    run_id: str
    move_id: str


@dataclass(frozen=True, slots=True)
class AgentRunInitializationResult:
    state: str
    reason: str
    lifecycle: AgentRunLifecycle | None


def initialize_agent_run_lifecycle(
    *,
    app_home: Path,
    agent_run_invocation_id: str,
    caller_plugin_id: str | None,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    selected_model_id: str,
    binding_digest: str,
    agent_authority_scope_digest: str,
    model_authority_scope_digest: str,
    initiator: AgentRunInitiator | None = None,
) -> AgentRunInitializationResult:
    resolved_initiator = _resolve_initiator(
        initiator=initiator,
        caller_plugin_id=caller_plugin_id,
    )
    job: Job | None = None
    run: Run | None = None
    move: Move | None = None
    try:
        with closing(connect_existing_database(database_path(app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            service = RuntimeService(
                runtime=SQLiteRuntimeStore(connection),
                events=SQLiteEventStore(connection),
                transactions=transactions,
            )
            with transactions.transaction() as scope:
                job = service.create_job_in_current_transaction(
                    scope=scope,
                    job_type=AGENT_RUN_JOB_TYPE,
                    payload=agent_run_job_metadata_payload_for_initiator(
                        agent_run_invocation_id=agent_run_invocation_id,
                        initiator=resolved_initiator,
                        agent_provider_id=agent_provider_id,
                        agent_provider_plugin_id=agent_provider_plugin_id,
                        binding_digest=binding_digest,
                        agent_authority_scope_digest=agent_authority_scope_digest,
                    ),
                    actor_id=resolved_initiator.actor_id,
                )
                service.transition_job_in_current_transaction(
                    scope=scope,
                    job_id=job.id,
                    state=JobState.RUNNING,
                    actor_id=resolved_initiator.actor_id,
                )
                run = service.create_run_in_current_transaction(
                    scope=scope,
                    job_id=job.id,
                    actor_id=agent_provider_plugin_id,
                )
                service.transition_run_in_current_transaction(
                    scope=scope,
                    run_id=run.id,
                    state=RunState.RUNNING,
                    actor_id=agent_provider_plugin_id,
                )
                move = service.create_move_in_current_transaction(
                    scope=scope,
                    run_id=run.id,
                    move_type=AGENT_RUN_MOVE_TYPE,
                    payload=agent_run_move_metadata_payload(
                        agent_run_invocation_id=agent_run_invocation_id,
                        agent_provider_id=agent_provider_id,
                        agent_provider_plugin_id=agent_provider_plugin_id,
                        model_provider_id=model_provider_id,
                        model_provider_plugin_id=model_provider_plugin_id,
                        selected_model_id=selected_model_id,
                        binding_digest=binding_digest,
                        model_authority_scope_digest=model_authority_scope_digest,
                    ),
                    actor_id=agent_provider_plugin_id,
                )
                service.transition_move_in_current_transaction(
                    scope=scope,
                    move_id=move.id,
                    state=MoveState.RUNNING,
                    actor_id=agent_provider_plugin_id,
                )
    except TransactionOutcomeUnknownError:
        return AgentRunInitializationResult(
            state="outcome_unknown",
            reason=INITIALIZATION_OUTCOME_UNKNOWN_REASON,
            lifecycle=lifecycle_from_allocated(job=job, run=run, move=move),
        )
    except Exception:
        return AgentRunInitializationResult(
            state="unavailable",
            reason=INITIALIZATION_UNAVAILABLE_REASON,
            lifecycle=None,
        )

    if job is None or run is None or move is None:
        return AgentRunInitializationResult(
            state="unavailable",
            reason=INITIALIZATION_UNAVAILABLE_REASON,
            lifecycle=None,
        )
    return AgentRunInitializationResult(
        state="initialized",
        reason="agent lifecycle initialized.",
        lifecycle=AgentRunLifecycle(job_id=job.id, run_id=run.id, move_id=move.id),
    )


def transition_agent_run_lifecycle_in_current_transaction(
    *,
    service: RuntimeService,
    scope: TransactionScope,
    lifecycle: AgentRunLifecycle,
    terminal_state: str,
    caller_plugin_id: str | None,
    agent_provider_plugin_id: str,
    initiator: AgentRunInitiator | None = None,
) -> tuple[Move, Run, Job]:
    resolved_initiator = _resolve_initiator(
        initiator=initiator,
        caller_plugin_id=caller_plugin_id,
    )
    if terminal_state == "completed":
        move_state = MoveState.COMPLETED
        run_state = RunState.COMPLETED
        job_state = JobState.COMPLETED
    elif terminal_state == "failed":
        move_state = MoveState.FAILED
        run_state = RunState.FAILED
        job_state = JobState.FAILED
    else:
        raise ValueError("terminal_state is unsupported.")

    move = service.transition_move_in_current_transaction(
        scope=scope,
        move_id=lifecycle.move_id,
        state=move_state,
        actor_id=agent_provider_plugin_id,
    )
    run = service.transition_run_in_current_transaction(
        scope=scope,
        run_id=lifecycle.run_id,
        state=run_state,
        actor_id=agent_provider_plugin_id,
    )
    job = service.transition_job_in_current_transaction(
        scope=scope,
        job_id=lifecycle.job_id,
        state=job_state,
        actor_id=resolved_initiator.actor_id,
    )
    return move, run, job


def _resolve_initiator(
    *,
    initiator: AgentRunInitiator | None,
    caller_plugin_id: str | None,
) -> AgentRunInitiator:
    if initiator is None:
        if caller_plugin_id is None:
            raise ValueError("agent run initiator is required.")
        return AgentRunInitiator.for_plugin(caller_plugin_id)
    if not isinstance(initiator, AgentRunInitiator):
        raise TypeError("initiator must be an AgentRunInitiator.")
    if caller_plugin_id != initiator.caller_plugin_id:
        raise ValueError("caller_plugin_id does not match initiator.")
    return initiator


def lifecycle_from_allocated(
    *,
    job: Job | None,
    run: Run | None,
    move: Move | None,
) -> AgentRunLifecycle | None:
    if job is None or run is None or move is None:
        return None
    return AgentRunLifecycle(job_id=job.id, run_id=run.id, move_id=move.id)
