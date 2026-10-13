"""Shared zero-Move lifecycle creation inside an existing authority transaction."""

from __future__ import annotations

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
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageSession
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService

from .contracts import SequentialRunDelegationScopeSeed


def _create_zero_move_lifecycle_in_current_transaction(
    *,
    connection: object = None,
    transactions: ScopedTransactionManager | None = None,
    storage: ConversationStorageSession,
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
    if connection is not None or transactions is not None:
        raise TypeError("Selected sequential lifecycle cannot mix storage participants.")
    storage.require_participants(scope)
    runtime_store = storage.sequential_initialization_runtime(
        scope=scope, job_id=job_id, run_id=run_id
    )
    transactions, events = storage.transactions, storage.events
    delegation_store = storage.sequential_delegations
    runtime = RuntimeService(runtime=runtime_store, events=events, transactions=transactions)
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
    storage.require_participants(scope)
    return job, run, delegation
