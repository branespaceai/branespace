"""Closed application contracts for one initialized sequential agent session."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from branespace.app.services.agent_runs.sequential.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.kernel.domain.agents.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sequential_run_delegations import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SequentialRunDelegation,
    SequentialRunDelegationScope,
)
from branespace.kernel.domain.agents.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.extensions.runtime import Job, Run
from branespace.kernel.ports.transactions import TransactionScope


class SequentialAgentSessionCurrentnessPhase(StrEnum):
    ADMISSION = "admission"
    DELIVERY = "delivery"
    FRAME_DELIVERY = "frame_delivery"


class SequentialAgentSessionCurrentness(Protocol):
    """Coordinator-owned live artifact/grant/binding currentness proof."""

    def session_is_current_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        phase: SequentialAgentSessionCurrentnessPhase,
        job: Job,
        run: Run,
        delegation: SequentialRunDelegation,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        role: SequentialMoveRole,
        callback_ordinal: int,
        move_id: str | None,
    ) -> bool: ...


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunDelegationScopeSeed:
    """Transient content-free values validated before lifecycle identity exists."""

    challenge_id: str
    invocation_id: str
    command_origin: str
    authority_scope: str
    agent_binding_digest: str
    computer_binding_digest: str
    physical_resource_lock_id: str
    principal_digest: str
    policy_digest: str
    limits_digest: str
    predicate_count: int
    plan_commitment: str
    allowance_total: int
    issued_at: str
    approved_at: str
    consumed_at: str
    expires_at: str

    def materialize(
        self,
        *,
        delegation_id: str,
        job_id: str,
        run_id: str,
    ) -> SequentialRunDelegationScope:
        return SequentialRunDelegationScope(
            {
                "schema_id": "computer.execute.run_delegation_scope.v1",
                "schema_version": 1,
                "delegation_id": delegation_id,
                "actor_id": SEQUENTIAL_RUN_ACTOR_ID,
                "command_origin": self.command_origin,
                "authority_scope": self.authority_scope,
                "challenge_id": self.challenge_id,
                "invocation_id": self.invocation_id,
                "job_id": job_id,
                "run_id": run_id,
                "execution_profile": AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
                "agent_binding_digest": self.agent_binding_digest,
                "computer_binding_digest": self.computer_binding_digest,
                "physical_resource_lock_id": self.physical_resource_lock_id,
                "principal_digest": self.principal_digest,
                "policy_digest": self.policy_digest,
                "limits_digest": self.limits_digest,
                "predicate_count": self.predicate_count,
                "plan_commitment": self.plan_commitment,
                "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
                "allowance_total": self.allowance_total,
                "concurrency": 1,
                "issued_at": self.issued_at,
                "approved_at": self.approved_at,
                "consumed_at": self.consumed_at,
                "expires_at": self.expires_at,
            }
        )
