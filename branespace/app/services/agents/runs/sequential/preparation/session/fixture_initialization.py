"""Explicit fixture-only seams for sequential session initialization."""

from __future__ import annotations

from pathlib import Path

from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunPrepareResult,
    SequentialRunSupervisedChallenge,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerLimits,
    SequentialRunComputerPolicy,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialWorkerSettings,
)

from .contracts import (
    SequentialRunDelegationScopeSeed,
)
from .initialization import (
    _FIXTURE_CHALLENGE_CONSUMPTION_GUARD,
    SequentialAgentSessionInitializationResult,
    _initialize_sequential_agent_session,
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
    storage_provider,
) -> SequentialAgentSessionInitializationResult:
    """Create a fixture prefix using the caller's retained selected provider."""

    if storage_provider is None:
        raise TypeError("Fixture initialization requires a retained storage provider.")
    return _initialize_sequential_agent_session(
        app_home=app_home,
        storage_provider=storage_provider,
        fixture_history=_fixture_history(storage_provider),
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
    storage_provider,
) -> SequentialAgentSessionInitializationResult:
    """Atomically consume fixture consent without claiming production authority."""

    if storage_provider is None:
        raise TypeError("Fixture consumption requires a retained storage provider.")
    return _initialize_sequential_agent_session(
        app_home=app_home,
        storage_provider=storage_provider,
        fixture_history=_fixture_history(storage_provider) if sealed_authority is None else None,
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


def _fixture_history(provider):
    """Capture synthetic fixture admission before entering the production owner."""
    with provider.session(readonly=True) as session, session.read_snapshot():
        return session.history.current()
