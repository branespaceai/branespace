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
from branespace.kernel.domain.extensions.runtime import Job, Run
from branespace.kernel.domain.governance.agent_run_policy import AgentRunPolicySnapshot
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageSession
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)
from branespace.kernel.services.extensions.runtime.service import start_job_and_run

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
    runtime = storage.sequential_initialization_commands(scope=scope, job_id=job_id, run_id=run_id)
    delegation_store = storage.sequential_delegations
    exact_scope = seed.materialize(
        delegation_id=delegation_id,
        job_id=job_id,
        run_id=run_id,
    )
    delegation = new_active_sequential_run_delegation(exact_scope)
    options = dict(
        scope=scope,
        job_type=SEQUENTIAL_AGENT_RUN_JOB_TYPE,
        job_actor=initiator.actor_id,
        run_actor=binding.payload["agent_provider_plugin_id"],
        job_payload=sequential_agent_run_job_metadata(
            invocation_id=exact_scope.invocation_id,
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
            delegation_id=delegation_id,
            delegation_scope_digest=exact_scope.digest,
            plan_commitment=exact_scope.payload["plan_commitment"],
            agent_run_policy=agent_run_policy,
        ),
    )
    initialize = getattr(type(runtime), "initialize_sequential_parents", None)
    started = NotImplemented if initialize is None else initialize(runtime, **options)
    if started is NotImplemented:
        _, _, job, run = start_job_and_run(runtime, **options)
    else:
        job, run = started
    delegation = delegation_store.create(scope=scope, delegation=delegation)
    storage.require_participants(scope)
    return job, run, delegation
