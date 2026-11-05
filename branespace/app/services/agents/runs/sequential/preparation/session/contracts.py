"""Closed application contracts for one initialized sequential agent session."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStoragePhase
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SequentialRunDelegation,
    SequentialRunDelegationScope,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.extensions.runtime import Job, Run
from branespace.kernel.domain.governance.computer_delegation_policy import (
    computer_delegation_deadline,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope


class SequentialAgentSessionCurrentnessPhase(StrEnum):
    ADMISSION = "admission"
    DELIVERY = "delivery"
    FRAME_DELIVERY = "frame_delivery"


class SequentialAgentSessionCurrentness(Protocol):
    """Coordinator-owned live artifact/grant/binding currentness proof."""

    def session_is_current_in_current_transaction(
        self,
        *,
        scope: TransactionScope | None,
        phase: SequentialAgentSessionCurrentnessPhase,
        job: Job,
        run: Run,
        delegation: SequentialRunDelegation,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        role: SequentialMoveRole,
        callback_ordinal: int,
        move_id: str | None,
        storage_phase: RunStoragePhase,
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
    execution_profile: str = AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE
    remote_channel: object | None = None

    def materialize(
        self,
        *,
        delegation_id: str,
        job_id: str,
        run_id: str,
    ) -> SequentialRunDelegationScope:
        from branespace.kernel.domain.agents.sequential.admission.remote_channels import (
            REMOTE_DELEGATION_SCOPE_SCHEMA_ID,
            remote_actor,
        )

        return SequentialRunDelegationScope(
            {
                "schema_id": "computer.execute.run_delegation_scope.v1"
                if self.remote_channel is None
                else REMOTE_DELEGATION_SCOPE_SCHEMA_ID,
                "schema_version": 1,
                "delegation_id": delegation_id,
                "actor_id": SEQUENTIAL_RUN_ACTOR_ID
                if self.remote_channel is None
                else remote_actor(self.remote_channel),
                **({} if self.remote_channel is None else {"remote_channel": self.remote_channel}),
                "command_origin": self.command_origin,
                "authority_scope": self.authority_scope,
                "challenge_id": self.challenge_id,
                "invocation_id": self.invocation_id,
                "job_id": job_id,
                "run_id": run_id,
                "execution_profile": self.execution_profile,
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


def _delegation_scope_seed_for_consumed_challenge(
    *,
    challenge: SequentialRunSupervisedChallenge,
    binding: SequentialAgentRunBinding,
    consumed_at: str,
    lifetime_seconds: int,
) -> SequentialRunDelegationScopeSeed:
    consumed = datetime.strptime(consumed_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    if consumed.strftime("%Y-%m-%dT%H:%M:%SZ") != consumed_at:
        raise ValueError("consumption timestamp is not canonical UTC.")
    payload = challenge.payload
    approved_at = payload["approved_at"]
    if type(approved_at) is not str:
        raise ValueError("approved challenge lacks approved_at.")
    computer = binding.computer_binding
    return SequentialRunDelegationScopeSeed(
        challenge_id=challenge.challenge_id,
        invocation_id=payload["invocation_id"],
        command_origin=payload["command_origin"],
        authority_scope=payload["authority_scope"],
        agent_binding_digest=payload["agent_binding_digest"],
        computer_binding_digest=payload["computer_binding_digest"],
        physical_resource_lock_id=payload["physical_resource_lock_id"],
        principal_digest=computer["principal_digest"],
        policy_digest=payload["policy_digest"],
        limits_digest=payload["limits_digest"],
        predicate_count=payload["predicate_count"],
        plan_commitment=payload["plan_commitment"],
        allowance_total=payload["computer_allowance"],
        issued_at=payload["issued_at"],
        approved_at=approved_at,
        consumed_at=consumed_at,
        expires_at=computer_delegation_deadline(consumed, lifetime_seconds).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
        execution_profile=binding.payload["execution_profile"],
        remote_channel=payload.get("remote_channel"),
    )


def _delegation_scope_seed_for_response_construction_consumed_challenge(
    *,
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    binding: SequentialAgentRunBinding,
    consumed_at: str,
    lifetime_seconds: int,
) -> SequentialRunDelegationScopeSeed:
    """Build the unchanged delegation shape from one exact approved v2 row."""

    if (
        type(challenge) is not SequentialRunResponseConstructionSupervisedChallenge
        or challenge.state is not SequentialRunSupervisedChallengeState.APPROVED
        or type(binding) is not SequentialAgentRunBinding
        or type(lifetime_seconds) is not int
        or lifetime_seconds < 1
    ):
        raise ValueError("response-construction delegation seed inputs are invalid.")
    consumed = datetime.strptime(consumed_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    if consumed.strftime("%Y-%m-%dT%H:%M:%SZ") != consumed_at:
        raise ValueError("consumption timestamp is not canonical UTC.")
    payload = challenge.payload
    approved_at = payload["approved_at"]
    if type(approved_at) is not str or payload["delegation_lifetime_seconds"] != lifetime_seconds:
        raise ValueError("approved v2 challenge lacks exact delegation authority.")
    computer = binding.computer_binding
    return SequentialRunDelegationScopeSeed(
        challenge_id=challenge.challenge_id,
        invocation_id=payload["invocation_id"],
        command_origin=payload["command_origin"],
        authority_scope=payload["authority_scope"],
        agent_binding_digest=payload["agent_binding_digest"],
        computer_binding_digest=payload["computer_binding_digest"],
        physical_resource_lock_id=payload["physical_resource_lock_id"],
        principal_digest=computer["principal_digest"],
        policy_digest=payload["policy_digest"],
        limits_digest=payload["limits_digest"],
        predicate_count=payload["predicate_count"],
        plan_commitment=payload["plan_commitment"],
        allowance_total=payload["computer_allowance"],
        issued_at=payload["issued_at"],
        approved_at=approved_at,
        consumed_at=consumed_at,
        expires_at=computer_delegation_deadline(consumed, lifetime_seconds).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
        execution_profile=binding.payload["execution_profile"],
    )


def _require_exact_consumed_session_correlation(
    *,
    session: object,
    challenge: SequentialRunSupervisedChallenge
    | SequentialRunResponseConstructionSupervisedChallenge,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    response_construction: bool,
) -> None:
    """Authenticate common lifecycle facts without projecting either challenge family."""

    expected_type = (
        SequentialRunResponseConstructionSupervisedChallenge
        if response_construction
        else SequentialRunSupervisedChallenge
    )
    family = " v2" if response_construction else ""
    if type(response_construction) is not bool or type(challenge) is not expected_type:
        raise RuntimeError(
            f"initialized sequential agent session does not match consumed{family} challenge."
        )
    payload = challenge.payload
    retained_binding = session._binding
    retained_authority = session._authority_scope
    delegation = session._delegation
    if (
        challenge.state is not SequentialRunSupervisedChallengeState.CONSUMED
        or session._claimed
        or binding is not retained_binding
        or authority_scope is not retained_authority
        or (payload["job_id"], payload["run_id"], payload["delegation_id"])
        != (session._job.id, session._run.id, delegation.delegation_id)
        or payload["agent_binding_digest"] != retained_binding.digest
        or payload["computer_binding_digest"] != retained_binding.computer_binding_digest
        or payload["plan_commitment"] != retained_authority.payload["plan_commitment"]
        or delegation.scope.payload["challenge_id"] != challenge.challenge_id
        or delegation.scope.payload["invocation_id"] != payload["invocation_id"]
        or (
            response_construction
            and payload["host_generation_id"] != retained_binding.payload["host_generation_id"]
        )
    ):
        raise RuntimeError(
            f"initialized sequential agent session does not match consumed{family} challenge."
        )
