"""Shared zero-Move lifecycle creation inside an existing authority transaction."""

from __future__ import annotations

from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialInitializationRuntimeStore,
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    new_active_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
    sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import Job, JobState, Run, RunState
from branespace.kernel.domain.governance.agent_run_policy import AgentRunPolicySnapshot
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.extensions.runtime.service import RuntimeService

from .contracts import SequentialRunDelegationScopeSeed


def _create_zero_move_lifecycle_in_current_transaction(
    *,
    connection: object,
    transactions: SQLiteUnitOfWork,
    scope: TransactionScope,
    initiator: AgentRunInitiator,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    seed: SequentialRunDelegationScopeSeed,
    job_id: str,
    run_id: str,
    delegation_id: str,
    agent_run_policy: AgentRunPolicySnapshot | None = None,
) -> tuple[Job, Run, SequentialRunDelegation]:
    runtime_store = SQLiteSequentialInitializationRuntimeStore(
        connection,
        job_id=job_id,
        run_id=run_id,
    )
    runtime = RuntimeService(
        runtime=runtime_store,
        events=SQLiteEventStore(connection),
        transactions=transactions,
    )
    delegation_store = SQLiteSequentialRunDelegationStore(
        connection,
        transactions=transactions,
    )
    exact_scope = seed.materialize(
        delegation_id=delegation_id,
        job_id=job_id,
        run_id=run_id,
    )
    delegation = new_active_sequential_run_delegation(exact_scope)
    job = runtime.create_job_in_current_transaction(
        scope=scope,
        job_type=SEQUENTIAL_AGENT_RUN_JOB_TYPE,
        payload=sequential_agent_run_job_metadata(
            invocation_id=exact_scope.invocation_id,
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
            delegation_id=delegation_id,
            delegation_scope_digest=exact_scope.digest,
            plan_commitment=exact_scope.payload["plan_commitment"],
            agent_run_policy=agent_run_policy,
        ),
        actor_id=initiator.actor_id,
    )
    job = runtime.transition_job_in_current_transaction(
        scope=scope,
        job_id=job.id,
        state=JobState.RUNNING,
        actor_id=initiator.actor_id,
    )
    run = runtime.create_run_in_current_transaction(
        scope=scope,
        job_id=job.id,
        actor_id=binding.payload["agent_provider_plugin_id"],
    )
    run = runtime.transition_run_in_current_transaction(
        scope=scope,
        run_id=run.id,
        state=RunState.RUNNING,
        actor_id=binding.payload["agent_provider_plugin_id"],
    )
    delegation = delegation_store.create(scope=scope, delegation=delegation)
    return job, run, delegation
