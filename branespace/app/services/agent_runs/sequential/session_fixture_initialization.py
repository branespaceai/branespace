"""Explicit fixture-only seams for sequential session initialization."""

from __future__ import annotations

from pathlib import Path

from branespace.app.services.agent_runs.sequential.session_contracts import (
    SequentialRunDelegationScopeSeed,
)
from branespace.app.services.agent_runs.sequential.session_initialization import (
    _FIXTURE_CHALLENGE_CONSUMPTION_GUARD,
    SequentialAgentSessionInitializationResult,
    _initialize_sequential_agent_session,
)
from branespace.kernel.domain.agents.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential_computer_executions import (
    SequentialRunComputerLimits,
    SequentialRunComputerPolicy,
)
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SequentialRunPrepareResult,
    SequentialRunSupervisedChallenge,
)
from branespace.kernel.domain.agents.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.agents.sequential_worker_contracts import (
    AgentRunSequentialWorkerSettings,
)


def _initialize_sequential_agent_session_for_test_fixture(
    *,
    app_home: Path,
    initiator: AgentRunInitiator,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    delegation_scope_seed: SequentialRunDelegationScopeSeed,
    computer_policy: SequentialRunComputerPolicy,
    computer_limits: SequentialRunComputerLimits,
) -> SequentialAgentSessionInitializationResult:
    """Create the post-consumption atomic prefix without claiming consent proof."""

    return _initialize_sequential_agent_session(
        app_home=app_home,
        initiator=initiator,
        binding=binding,
        authority_scope=authority_scope,
        delegation_scope_seed=delegation_scope_seed,
        computer_policy=computer_policy,
        computer_limits=computer_limits,
        approved_challenge=None,
        prepare_result=None,
        sealed_worker_settings=None,
        sealed_authority=None,
        fixture_challenge_consumption_guard=None,
    )


def _consume_approved_challenge_for_test_fixture(
    *,
    app_home: Path,
    initiator: AgentRunInitiator,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    delegation_scope_seed: SequentialRunDelegationScopeSeed,
    computer_policy: SequentialRunComputerPolicy,
    computer_limits: SequentialRunComputerLimits,
    approved_challenge: SequentialRunSupervisedChallenge,
    prepare_result: SequentialRunPrepareResult,
    sealed_worker_settings: AgentRunSequentialWorkerSettings | None,
    sealed_authority: object | None,
) -> SequentialAgentSessionInitializationResult:
    """Atomically consume fixture consent without claiming production authority."""

    return _initialize_sequential_agent_session(
        app_home=app_home,
        initiator=initiator,
        binding=binding,
        authority_scope=authority_scope,
        delegation_scope_seed=delegation_scope_seed,
        computer_policy=computer_policy,
        computer_limits=computer_limits,
        approved_challenge=approved_challenge,
        prepare_result=prepare_result,
        sealed_worker_settings=sealed_worker_settings,
        sealed_authority=sealed_authority,
        fixture_challenge_consumption_guard=_FIXTURE_CHALLENGE_CONSUMPTION_GUARD,
    )
