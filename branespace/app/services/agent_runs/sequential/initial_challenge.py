"""Private CLI-only ADR-123 initial Run consent coordinator."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from branespace.app.runtime.computer_execution_terminal import (
    ComputerExecutionControllingTerminalInputError,
    ComputerExecutionControllingTerminalUnavailableError,
)
from branespace.app.services.agent_runs.sequential.initial_challenge_persistence import (
    SequentialRunInitialChallengePersistenceOutcomeUnknownError,
    SequentialRunInitialChallengePersistenceUnavailableError,
    access_durable_sequential_run_challenge,
    apply_cli_sequential_run_challenge_decision,
    invalidate_durable_sequential_run_challenge,
    prepare_durable_sequential_run_challenge,
    read_durable_sequential_run_challenge,
)
from branespace.app.services.agent_runs.sequential.initial_challenge_presenter import (
    LocalSequentialRunInitialChallengePresenter,
)
from branespace.app.services.agent_runs.sequential.initial_currentness import (
    SequentialRunConsumedLiveCustody,
    SequentialRunInitialCurrentnessCustody,
)
from branespace.app.services.agent_runs.sequential.initial_memory_owner import (
    SequentialBoundMemoryRunCustody,
)
from branespace.app.services.agent_runs.sequential.session_contracts import (
    _delegation_scope_seed_for_consumed_challenge,
)
from branespace.app.services.agent_runs.sequential.session_fixture_initialization import (
    _consume_approved_challenge_for_test_fixture,
)
from branespace.app.services.agent_runs.sequential.session_initialization import (
    InitializedSequentialAgentSessionCustody,
    _consume_approved_challenge_and_initialize_sequential_agent_session,
)
from branespace.app.services.computer_executions.live_challenge_owners import (
    claim_live_computer_challenge_owner_transition,
    live_computer_challenge_transition,
    reconcile_live_computer_challenge_owner,
    register_sequential_live_computer_challenge_owner,
    release_live_computer_challenge_owner,
    revoke_live_computer_challenge_owner,
)
from branespace.kernel.domain.agents.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SEQUENTIAL_RUN_COMPUTER_WARNING_ID,
    SequentialRunComputerLimits,
    SequentialRunComputerPolicy,
)
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SequentialRunChallengeTokenCustody,
    SequentialRunConsumedChallengeClaim,
    SequentialRunPrepareResult,
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeInvalidationCode,
    SequentialRunSupervisedChallengeState,
    new_prepared_sequential_run_challenge,
    parse_sequential_run_prepare_result,
    sequential_run_cli_approval_phrase,
)
from branespace.kernel.domain.agents.sequential_session_metadata import (
    SequentialAgentRunBinding,
    sequential_agent_run_authority_scope,
)
from branespace.kernel.ports.sequential_run_challenges import (
    SequentialRunChallengePreparationState,
)


class SequentialRunInitialChallengePreparationState(StrEnum):
    PREPARED = "prepared"
    RESOURCE_QUARANTINED = "resource_quarantined"
    APPROVED_EXISTS = "approved_exists"
    ACTIVE_LIMIT_REACHED = "active_limit_reached"
    UNAVAILABLE = "unavailable"
    OUTCOME_UNKNOWN = "outcome_unknown"


class SequentialRunInitialChallengeState(StrEnum):
    INITIALIZED = "initialized"
    DENIED = "denied"
    EXPIRED = "expired"
    ALREADY_DECIDED = "already_decided"
    UNAVAILABLE = "unavailable"
    OUTCOME_UNKNOWN = "outcome_unknown"


@dataclass(frozen=True, slots=True)
class PreparedSequentialRunInitialChallenge:
    state: SequentialRunInitialChallengePreparationState
    reason: str
    challenge: SequentialRunSupervisedChallenge | None
    token_custody: SequentialRunChallengeTokenCustody | None
    live_currentness: SequentialRunInitialCurrentnessCustody | None

    def __post_init__(self) -> None:
        if type(self.state) is not SequentialRunInitialChallengePreparationState:
            raise TypeError("initial Run preparation state is invalid.")
        if self.state is SequentialRunInitialChallengePreparationState.PREPARED:
            if (
                type(self.challenge) is not SequentialRunSupervisedChallenge
                or type(self.token_custody) is not SequentialRunChallengeTokenCustody
                or type(self.live_currentness) is not SequentialRunInitialCurrentnessCustody
                or self.challenge.state is not SequentialRunSupervisedChallengeState.PREPARED
            ):
                raise TypeError("prepared initial Run result is incomplete.")
        elif (
            self.challenge is not None
            or self.token_custody is not None
            or self.live_currentness is not None
        ):
            raise TypeError("refused initial Run preparation exposes challenge material.")


@dataclass(frozen=True, slots=True)
class _FixturePreparedSequentialRunInitialChallenge:
    """Explicit test-only persistence fixture; never accepted by production."""

    state: SequentialRunInitialChallengePreparationState
    reason: str
    challenge: SequentialRunSupervisedChallenge | None
    token_custody: SequentialRunChallengeTokenCustody | None

    def __post_init__(self) -> None:
        if type(self.state) is not SequentialRunInitialChallengePreparationState:
            raise TypeError("fixture initial Run preparation state is invalid.")
        if self.state is SequentialRunInitialChallengePreparationState.PREPARED:
            if (
                type(self.challenge) is not SequentialRunSupervisedChallenge
                or type(self.token_custody) is not SequentialRunChallengeTokenCustody
                or self.challenge.state is not SequentialRunSupervisedChallengeState.PREPARED
            ):
                raise TypeError("fixture prepared initial Run result is incomplete.")
        elif self.challenge is not None or self.token_custody is not None:
            raise TypeError("refused fixture preparation exposes challenge material.")


@dataclass(frozen=True, slots=True)
class SequentialRunInitialChallengeResult:
    state: SequentialRunInitialChallengeState
    reason: str
    challenge: SequentialRunSupervisedChallenge | None
    live_custody: SequentialRunConsumedLiveCustody | None

    def __post_init__(self) -> None:
        if type(self.state) is not SequentialRunInitialChallengeState:
            raise TypeError("initial Run result state is invalid.")
        if self.state is SequentialRunInitialChallengeState.INITIALIZED:
            if (
                type(self.challenge) is not SequentialRunSupervisedChallenge
                or self.challenge.state is not SequentialRunSupervisedChallengeState.CONSUMED
                or type(self.live_custody) is not SequentialRunConsumedLiveCustody
            ):
                raise TypeError("initialized Run result lacks its exact live custody.")
        elif self.live_custody is not None:
            raise TypeError("non-initialized Run result exposes launch custody.")


@dataclass(frozen=True, slots=True)
class _FixtureSequentialRunInitialChallengeResult:
    state: SequentialRunInitialChallengeState
    reason: str
    challenge: SequentialRunSupervisedChallenge | None
    session_custody: InitializedSequentialAgentSessionCustody | None
    token_claim: SequentialRunConsumedChallengeClaim | None

    def __post_init__(self) -> None:
        if type(self.state) is not SequentialRunInitialChallengeState:
            raise TypeError("initial Run result state is invalid.")
        if self.state is SequentialRunInitialChallengeState.INITIALIZED:
            if (
                type(self.challenge) is not SequentialRunSupervisedChallenge
                or self.challenge.state is not SequentialRunSupervisedChallengeState.CONSUMED
                or type(self.session_custody) is not InitializedSequentialAgentSessionCustody
                or type(self.token_claim) is not SequentialRunConsumedChallengeClaim
            ):
                raise TypeError("fixture initialized Run result lacks its exact custody.")
        elif self.session_custody is not None or self.token_claim is not None:
            raise TypeError("non-initialized Run result exposes launch custody.")


def _prepare_local_cli_sequential_run_initial_challenge(
    *,
    app_home: Path,
    authority_scope: str,
    prepare_result: SequentialRunPrepareResult,
    binding: SequentialAgentRunBinding,
    computer_policy: SequentialRunComputerPolicy,
    computer_limits: SequentialRunComputerLimits,
    live_currentness: SequentialRunInitialCurrentnessCustody,
    now: str,
) -> PreparedSequentialRunInitialChallenge:
    """Persist one CLI challenge carrying exact process-local live custody."""

    result = _prepare_local_cli_sequential_run_initial_challenge_common(
        app_home=app_home,
        authority_scope=authority_scope,
        prepare_result=prepare_result,
        binding=binding,
        computer_policy=computer_policy,
        computer_limits=computer_limits,
        now=now,
        live_currentness=live_currentness,
    )
    if type(result) is not PreparedSequentialRunInitialChallenge:
        raise RuntimeError("production initial Run challenge preparation lost live custody.")
    return result


def _prepare_local_cli_sequential_run_initial_challenge_for_test_fixture(
    *,
    app_home: Path,
    authority_scope: str,
    prepare_result: SequentialRunPrepareResult,
    binding: SequentialAgentRunBinding,
    computer_policy: SequentialRunComputerPolicy,
    computer_limits: SequentialRunComputerLimits,
    now: str,
) -> _FixturePreparedSequentialRunInitialChallenge:
    """Persist synthetic contract fixtures without making them launch eligible."""

    result = _prepare_local_cli_sequential_run_initial_challenge_common(
        app_home=app_home,
        authority_scope=authority_scope,
        prepare_result=prepare_result,
        binding=binding,
        computer_policy=computer_policy,
        computer_limits=computer_limits,
        now=now,
        live_currentness=None,
    )
    if type(result) is not _FixturePreparedSequentialRunInitialChallenge:
        raise RuntimeError("fixture initial Run challenge preparation is inexact.")
    return result


def _prepare_local_cli_sequential_run_initial_challenge_common(
    *,
    app_home: Path,
    authority_scope: str,
    prepare_result: SequentialRunPrepareResult,
    binding: SequentialAgentRunBinding,
    computer_policy: SequentialRunComputerPolicy,
    computer_limits: SequentialRunComputerLimits,
    now: str,
    live_currentness: SequentialRunInitialCurrentnessCustody | None,
) -> PreparedSequentialRunInitialChallenge | _FixturePreparedSequentialRunInitialChallenge:
    """Shared persistence mechanics; only the live branch is production eligible."""

    try:
        exact = _require_cli_composition(
            authority_scope=authority_scope,
            prepare_result=prepare_result,
            binding=binding,
            computer_policy=computer_policy,
            computer_limits=computer_limits,
        )
        if live_currentness is not None:
            if type(live_currentness) is not SequentialRunInitialCurrentnessCustody:
                raise TypeError("initial Run live currentness is inexact.")
            live_currentness._require_exact_initial_inputs(
                prepare_result=exact,
                binding=binding,
                computer_policy=computer_policy,
                computer_limits=computer_limits,
            )
        if now != exact.plan.payload["issued_at"]:
            raise ValueError("challenge preparation time is not the plan snapshot.")
        challenge = new_prepared_sequential_run_challenge(
            exact,
            physical_resource_lock_id=binding.computer_binding["physical_resource_lock_id"],
        )
        with live_computer_challenge_transition(
            app_home=app_home,
            authority_scope=challenge.payload["authority_scope"],
            physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
        ):
            persisted = prepare_durable_sequential_run_challenge(
                app_home=app_home,
                challenge=challenge,
                now=now,
            )
            try:
                reconcile_live_computer_challenge_owner(
                    app_home=app_home,
                    authority_scope=challenge.payload["authority_scope"],
                    physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
                )
            except Exception:
                _revoke_live(live_currentness)
                return _preparation_result(
                    SequentialRunInitialChallengePreparationState.OUTCOME_UNKNOWN,
                    fixture=live_currentness is None,
                )

            state = SequentialRunInitialChallengePreparationState(persisted.state.value)
            if persisted.state is not SequentialRunChallengePreparationState.PREPARED:
                _revoke_live(live_currentness)
                return _preparation_result(state, fixture=live_currentness is None)
            if persisted.challenge != challenge:
                _revoke_live(live_currentness)
                return _preparation_result(
                    SequentialRunInitialChallengePreparationState.OUTCOME_UNKNOWN,
                    fixture=live_currentness is None,
                )
            try:
                custody = SequentialRunChallengeTokenCustody(
                    prepare_result=exact,
                    prepared_challenge=challenge,
                )
                if live_currentness is None:
                    return _FixturePreparedSequentialRunInitialChallenge(
                        state=state,
                        reason="test-fixture initial Run challenge prepared.",
                        challenge=challenge,
                        token_custody=custody,
                    )
                register_sequential_live_computer_challenge_owner(
                    app_home=app_home,
                    authority_scope=challenge.payload["authority_scope"],
                    physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
                    challenge_id=challenge.challenge_id,
                    expires_at=challenge.payload["expires_at"],
                    owner=live_currentness,
                    utc_clock=_live_challenge_registry_utc_clock,
                )
                return PreparedSequentialRunInitialChallenge(
                    state=state,
                    reason="initial Run challenge prepared.",
                    challenge=challenge,
                    token_custody=custody,
                    live_currentness=live_currentness,
                )
            except Exception:
                _revoke_live(live_currentness)
                return _preparation_result(
                    SequentialRunInitialChallengePreparationState.OUTCOME_UNKNOWN,
                    fixture=live_currentness is None,
                )
    except SequentialRunInitialChallengePersistenceOutcomeUnknownError:
        _revoke_live(live_currentness)
        return _preparation_result(
            SequentialRunInitialChallengePreparationState.OUTCOME_UNKNOWN,
            fixture=live_currentness is None,
        )
    except SequentialRunInitialChallengePersistenceUnavailableError:
        _revoke_live(live_currentness)
        return _preparation_result(
            SequentialRunInitialChallengePreparationState.UNAVAILABLE,
            fixture=live_currentness is None,
        )
    except Exception:
        _revoke_live(live_currentness)
        return _preparation_result(
            SequentialRunInitialChallengePreparationState.UNAVAILABLE,
            fixture=live_currentness is None,
        )


_FIXTURE_PRESENT_GUARD = object()


def _present_and_initialize_local_cli_sequential_run(
    *,
    app_home: Path,
    prepared: PreparedSequentialRunInitialChallenge,
    binding: SequentialAgentRunBinding,
    computer_policy: SequentialRunComputerPolicy,
    computer_limits: SequentialRunComputerLimits,
) -> SequentialRunInitialChallengeResult:
    """Production path: live currentness is mandatory before lifecycle creation."""

    result = _present_and_initialize_local_cli_sequential_run_common(
        app_home=app_home,
        prepared=prepared,
        binding=binding,
        computer_policy=computer_policy,
        computer_limits=computer_limits,
        fixture_guard=None,
    )
    if (
        result.state is SequentialRunInitialChallengeState.INITIALIZED
        and type(result.live_custody) is not SequentialRunConsumedLiveCustody
    ):
        raise RuntimeError("production initial Run launch lost live custody.")
    return result


def _present_and_initialize_local_cli_sequential_run_for_test_fixture(
    *,
    app_home: Path,
    prepared: _FixturePreparedSequentialRunInitialChallenge,
    binding: SequentialAgentRunBinding,
    computer_policy: SequentialRunComputerPolicy,
    computer_limits: SequentialRunComputerLimits,
) -> _FixtureSequentialRunInitialChallengeResult:
    """Exercise persistence/lifecycle contracts without production eligibility."""

    return _present_and_initialize_local_cli_sequential_run_common(
        app_home=app_home,
        prepared=prepared,
        binding=binding,
        computer_policy=computer_policy,
        computer_limits=computer_limits,
        fixture_guard=_FIXTURE_PRESENT_GUARD,
    )


def _present_and_initialize_local_cli_sequential_run_common(
    *,
    app_home: Path,
    prepared: PreparedSequentialRunInitialChallenge | _FixturePreparedSequentialRunInitialChallenge,
    binding: SequentialAgentRunBinding,
    computer_policy: SequentialRunComputerPolicy,
    computer_limits: SequentialRunComputerLimits,
    fixture_guard: object | None,
) -> SequentialRunInitialChallengeResult | _FixtureSequentialRunInitialChallengeResult:
    """Shared ceremony mechanics behind disjoint production and fixture gates."""

    production = type(prepared) is PreparedSequentialRunInitialChallenge
    fixture = (
        type(prepared) is _FixturePreparedSequentialRunInitialChallenge
        and fixture_guard is _FIXTURE_PRESENT_GUARD
    )
    if (
        not (production or fixture)
        or prepared.state is not SequentialRunInitialChallengePreparationState.PREPARED
        or prepared.challenge is None
        or prepared.token_custody is None
    ):
        return _result(
            SequentialRunInitialChallengeState.UNAVAILABLE,
            fixture=fixture,
        )
    live_currentness = prepared.live_currentness if production else None
    if production and type(live_currentness) is not SequentialRunInitialCurrentnessCustody:
        return _result(SequentialRunInitialChallengeState.UNAVAILABLE, fixture=False)
    custody = prepared.token_custody
    live_transition = None

    def abandon(
        state: SequentialRunInitialChallengeState,
        *,
        challenge: SequentialRunSupervisedChallenge | None = None,
    ) -> SequentialRunInitialChallengeResult | _FixtureSequentialRunInitialChallengeResult:
        try:
            return _abandon_result(
                live_currentness,
                state,
                app_home=app_home,
                registered_challenge=prepared.challenge,
                challenge=challenge,
                fixture=fixture,
            )
        finally:
            if live_transition is not None:
                live_transition.release()

    try:
        prepare_result = _require_cli_composition(
            authority_scope=prepared.challenge.payload["authority_scope"],
            prepare_result=custody.prepare_result,
            binding=binding,
            computer_policy=computer_policy,
            computer_limits=computer_limits,
        )
        if live_currentness is not None:
            live_currentness._require_exact_initial_inputs(
                prepare_result=prepare_result,
                binding=binding,
                computer_policy=computer_policy,
                computer_limits=computer_limits,
            )
        immutable = read_durable_sequential_run_challenge(
            app_home=app_home,
            challenge_id=custody.challenge_id,
        )
        if immutable != prepared.challenge:
            return abandon(
                SequentialRunInitialChallengeState.ALREADY_DECIDED,
                challenge=immutable,
            )
        custody.validate_snapshot(immutable)
        accessed = access_durable_sequential_run_challenge(
            app_home=app_home,
            challenge_id=custody.challenge_id,
            now=_current_utc_timestamp(),
        )
        if accessed is None:
            return abandon(SequentialRunInitialChallengeState.UNAVAILABLE)
        if accessed.state is SequentialRunSupervisedChallengeState.EXPIRED:
            return abandon(
                SequentialRunInitialChallengeState.EXPIRED,
                challenge=accessed,
            )
        if accessed.state is not SequentialRunSupervisedChallengeState.PREPARED:
            return abandon(
                SequentialRunInitialChallengeState.ALREADY_DECIDED,
                challenge=accessed,
            )
        custody.validate_snapshot(accessed)
        presenter_approved = LocalSequentialRunInitialChallengePresenter().present(prepare_result)
    except SequentialRunInitialChallengePersistenceOutcomeUnknownError:
        return abandon(SequentialRunInitialChallengeState.OUTCOME_UNKNOWN)
    except (
        ComputerExecutionControllingTerminalInputError,
        ComputerExecutionControllingTerminalUnavailableError,
        SequentialRunInitialChallengePersistenceUnavailableError,
    ):
        return abandon(SequentialRunInitialChallengeState.UNAVAILABLE)
    except Exception:
        return abandon(SequentialRunInitialChallengeState.UNAVAILABLE)
    except BaseException:
        abandon(SequentialRunInitialChallengeState.OUTCOME_UNKNOWN)
        raise

    try:
        decision_time = _current_utc_timestamp()
        decision = apply_cli_sequential_run_challenge_decision(
            app_home=app_home,
            expected=accessed,
            prepare_result=prepare_result,
            approval_phrase=(
                sequential_run_cli_approval_phrase(prepare_result.plan_commitment)
                if presenter_approved
                else None
            ),
            transitioned_at=decision_time,
        )
    except SequentialRunInitialChallengePersistenceOutcomeUnknownError:
        return abandon(SequentialRunInitialChallengeState.OUTCOME_UNKNOWN)
    except Exception:
        return abandon(SequentialRunInitialChallengeState.UNAVAILABLE)

    if decision.state is SequentialRunSupervisedChallengeState.EXPIRED:
        return abandon(
            SequentialRunInitialChallengeState.EXPIRED,
            challenge=decision,
        )
    if decision.state is SequentialRunSupervisedChallengeState.INVALIDATED:
        return abandon(
            SequentialRunInitialChallengeState.DENIED,
            challenge=decision,
        )
    if decision.state is not SequentialRunSupervisedChallengeState.APPROVED:
        return abandon(
            SequentialRunInitialChallengeState.ALREADY_DECIDED,
            challenge=decision,
        )

    if live_currentness is not None:
        try:
            live_transition = claim_live_computer_challenge_owner_transition(
                app_home=app_home,
                authority_scope=decision.payload["authority_scope"],
                physical_resource_lock_id=decision.payload["physical_resource_lock_id"],
                challenge_id=decision.challenge_id,
                profile="sequential",
            )
        except Exception:
            return abandon(SequentialRunInitialChallengeState.UNAVAILABLE)

    try:
        consumed_at = _current_utc_timestamp()
        current = access_durable_sequential_run_challenge(
            app_home=app_home,
            challenge_id=decision.challenge_id,
            now=consumed_at,
        )
        if current is None:
            return abandon(SequentialRunInitialChallengeState.UNAVAILABLE)
        if current.state is SequentialRunSupervisedChallengeState.EXPIRED:
            return abandon(
                SequentialRunInitialChallengeState.EXPIRED,
                challenge=current,
            )
        if current != decision:
            return abandon(
                SequentialRunInitialChallengeState.ALREADY_DECIDED,
                challenge=current,
            )
        custody.validate_snapshot(current)
        if live_currentness is None:
            sealed_authority = None
            initiator = AgentRunInitiator.for_local_operator(command_origin="local.cli")
            authority = sequential_agent_run_authority_scope(
                initiator=initiator,
                binding=binding,
                plan_commitment=current.payload["plan_commitment"],
            )
            memory_owner = None
        else:
            currentness, sealed_authority = live_currentness.inspect_and_seal_before_consumption(
                challenge=current,
                prepare_result=prepare_result,
                binding=binding,
            )
            if currentness.state == "unavailable":
                return abandon(SequentialRunInitialChallengeState.UNAVAILABLE)
            if currentness.state == "drift":
                if currentness.invalidation_code is None:
                    return abandon(SequentialRunInitialChallengeState.UNAVAILABLE)
                invalidated = invalidate_durable_sequential_run_challenge(
                    app_home=app_home,
                    expected=current,
                    invalidation_code=currentness.invalidation_code,
                    transitioned_at=consumed_at,
                )
                if (
                    invalidated.state is SequentialRunSupervisedChallengeState.INVALIDATED
                    and invalidated.invalidation_code is currentness.invalidation_code
                ):
                    return abandon(
                        SequentialRunInitialChallengeState.DENIED,
                        challenge=invalidated,
                    )
                return abandon(
                    SequentialRunInitialChallengeState.ALREADY_DECIDED,
                    challenge=invalidated,
                )
            initiator = live_currentness.initiator
            authority = live_currentness.authority_scope
            memory_owner = live_currentness.memory_owner
        sealed_worker_settings = (
            None
            if live_currentness is None
            else live_currentness._worker_settings_for_consumption(
                prepare_result=prepare_result,
                binding=binding,
            )
        )
        seed = _delegation_scope_seed_for_consumed_challenge(
            challenge=current,
            binding=binding,
            consumed_at=consumed_at,
            lifetime_seconds=computer_policy.payload["delegation_lifetime_seconds"],
        )
        if live_currentness is not None and binding.payload["memory_mode"] == "bound":
            if memory_owner is None:
                invalidated = invalidate_durable_sequential_run_challenge(
                    app_home=app_home,
                    expected=current,
                    invalidation_code=(
                        SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE
                    ),
                    transitioned_at=consumed_at,
                )
                return abandon(
                    SequentialRunInitialChallengeState.DENIED,
                    challenge=invalidated,
                )
            try:
                memory_owner.claim_for_consumption(
                    challenge=current,
                    prepare_result=prepare_result,
                    binding=binding,
                    authority_scope=authority,
                )
            except Exception:
                invalidated = invalidate_durable_sequential_run_challenge(
                    app_home=app_home,
                    expected=current,
                    invalidation_code=(
                        SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE
                    ),
                    transitioned_at=consumed_at,
                )
                return abandon(
                    SequentialRunInitialChallengeState.DENIED,
                    challenge=invalidated,
                )
        initializer = (
            _consume_approved_challenge_for_test_fixture
            if fixture
            else _consume_approved_challenge_and_initialize_sequential_agent_session
        )
        initialized = initializer(
            app_home=app_home,
            initiator=initiator,
            binding=binding,
            authority_scope=authority,
            delegation_scope_seed=seed,
            computer_policy=computer_policy,
            computer_limits=computer_limits,
            approved_challenge=current,
            prepare_result=prepare_result,
            sealed_worker_settings=sealed_worker_settings,
            sealed_authority=sealed_authority,
        )
        if initialized.state == "outcome_unknown":
            return abandon(SequentialRunInitialChallengeState.OUTCOME_UNKNOWN)
        if initialized.state == "invalidated":
            invalidated = initialized.invalidated_challenge
            if (
                invalidated is None
                or invalidated.state is not SequentialRunSupervisedChallengeState.INVALIDATED
                or invalidated.invalidation_code
                not in {
                    SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED,
                    SequentialRunSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED,
                    SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE,
                }
            ):
                return abandon(SequentialRunInitialChallengeState.OUTCOME_UNKNOWN)
            return abandon(
                SequentialRunInitialChallengeState.DENIED,
                challenge=invalidated,
            )
        if initialized.state != "initialized":
            return abandon(SequentialRunInitialChallengeState.UNAVAILABLE)
    except SequentialRunInitialChallengePersistenceOutcomeUnknownError:
        return abandon(SequentialRunInitialChallengeState.OUTCOME_UNKNOWN)
    except Exception:
        return abandon(SequentialRunInitialChallengeState.UNAVAILABLE)
    except BaseException:
        try:
            abandon(SequentialRunInitialChallengeState.OUTCOME_UNKNOWN)
        finally:
            raise

    # Lifecycle initialization has now returned its strict success proof.  Every
    # remaining operation is post-commit: a consumed-row read, its correlation
    # check, token-custody transfer, or result construction can fail only as an
    # uncertain return path.  Never downgrade that committed lifecycle to a
    # pre-effect ``unavailable`` result or make it appear safe to retry.
    memory_run_custody: SequentialBoundMemoryRunCustody | None = None
    live_custody: SequentialRunConsumedLiveCustody | None = None
    try:
        if initialized.custody is None or initialized.consumed_challenge is None:
            raise ValueError("initialized challenge launch proof is incomplete.")
        consumed = read_durable_sequential_run_challenge(
            app_home=app_home,
            challenge_id=current.challenge_id,
        )
        if (
            consumed is None
            or consumed.state is not SequentialRunSupervisedChallengeState.CONSUMED
            or consumed != initialized.consumed_challenge
        ):
            return abandon(SequentialRunInitialChallengeState.OUTCOME_UNKNOWN)
        token_claim = custody.claim_consumed(consumed)
        if live_currentness is not None:
            if memory_owner is not None:
                memory_run_custody = memory_owner.transfer_after_readback(
                    consumed_claim=token_claim,
                    session_custody=initialized.custody,
                )
            live_custody = live_currentness.transfer_after_readback(
                consumed_claim=token_claim,
                session=initialized.custody,
                memory=memory_run_custody,
            )
            release_live_computer_challenge_owner(
                app_home=app_home,
                authority_scope=consumed.payload["authority_scope"],
                physical_resource_lock_id=consumed.payload["physical_resource_lock_id"],
                challenge_id=consumed.challenge_id,
                profile="sequential",
            )
        if live_transition is not None:
            live_transition.release()
        if production:
            return SequentialRunInitialChallengeResult(
                state=SequentialRunInitialChallengeState.INITIALIZED,
                reason="initial Run challenge consumed and session initialized.",
                challenge=consumed,
                live_custody=live_custody,
            )
        return _FixtureSequentialRunInitialChallengeResult(
            state=SequentialRunInitialChallengeState.INITIALIZED,
            reason="test-fixture initial Run challenge consumed and session initialized.",
            challenge=consumed,
            session_custody=initialized.custody,
            token_claim=token_claim,
        )
    except Exception:
        if live_custody is not None:
            live_custody._revoke_before_worker_launch()
        elif memory_run_custody is not None:
            memory_run_custody.revoke_before_runtime_transfer()
        return abandon(SequentialRunInitialChallengeState.OUTCOME_UNKNOWN)
    except BaseException:
        try:
            abandon(SequentialRunInitialChallengeState.OUTCOME_UNKNOWN)
        finally:
            raise


def _require_cli_composition(
    *,
    authority_scope: str,
    prepare_result: SequentialRunPrepareResult,
    binding: SequentialAgentRunBinding,
    computer_policy: SequentialRunComputerPolicy,
    computer_limits: SequentialRunComputerLimits,
) -> SequentialRunPrepareResult:
    if (
        type(prepare_result) is not SequentialRunPrepareResult
        or type(binding) is not SequentialAgentRunBinding
        or type(computer_policy) is not SequentialRunComputerPolicy
        or type(computer_limits) is not SequentialRunComputerLimits
        or type(authority_scope) is not str
    ):
        raise TypeError("initial Run composition values are not exact.")
    parsed = parse_sequential_run_prepare_result(prepare_result.to_transport_payload())
    if parsed.to_transport_payload() != prepare_result.to_transport_payload():
        raise ValueError("initial Run prepare result failed strict round-trip.")
    plan = prepare_result.plan.payload
    computer = binding.computer_binding
    policy = computer_policy.payload
    descriptor = prepare_result.challenge_packet.safe_computer_resource_descriptor.payload
    pairs = (
        (plan["command_origin"], "local.cli"),
        (plan["authority_scope"], authority_scope),
        (plan["presenter_id"], SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID),
        (plan["approval_method"], SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD),
        (plan["warning_id"], SEQUENTIAL_RUN_COMPUTER_WARNING_ID),
        (plan["presenter_session_id"], None),
        (plan["host_generation_id"], binding.payload["host_generation_id"]),
        (plan["agent_provider_id"], binding.payload["agent_provider_id"]),
        (
            plan["agent_provider_plugin_id"],
            binding.payload["agent_provider_plugin_id"],
        ),
        (
            plan["agent_runtime_artifact_revision"],
            binding.payload["agent_runtime_artifact_revision"],
        ),
        (plan["model_provider_id"], binding.payload["model_provider_id"]),
        (
            plan["model_provider_plugin_id"],
            binding.payload["model_provider_plugin_id"],
        ),
        (plan["model_id"], binding.payload["model_id"]),
        (plan["memory_mode"], binding.payload["memory_mode"]),
        (plan["memory_plugin_id"], binding.payload["memory_plugin_id"]),
        (
            plan["memory_recall_provider_id"],
            binding.payload["memory_recall_provider_id"],
        ),
        (
            plan["memory_observe_provider_id"],
            binding.payload["memory_observe_provider_id"],
        ),
        (plan["memory_scope_id"], binding.payload["memory_scope_id"]),
        (plan["agent_binding_digest"], binding.digest),
        (plan["computer_binding_digest"], binding.computer_binding_digest),
        (plan["resource_reference"], computer["resource_reference"]),
        (
            plan["resource_descriptor_digest"],
            computer["resource_descriptor_digest"],
        ),
        (plan["principal_class"], computer["principal_class"]),
        (plan["policy_digest"], computer_policy.digest),
        (plan["limits_digest"], computer_limits.digest),
        (plan["computer_output_flow_id"], SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID),
        (plan["concurrency"], 1),
        (policy["presenter_id"], plan["presenter_id"]),
        (policy["approval_method"], plan["approval_method"]),
        (policy["warning_id"], plan["warning_id"]),
        (policy["limits_digest"], computer_limits.digest),
        (policy["predicate_count"], len(plan["computer_predicates"])),
        (policy["computer_allowance"], plan["computer_allowance"]),
        (
            policy["delegation_lifetime_seconds"],
            plan["delegation_lifetime_seconds"],
        ),
        (policy["computer_output_flow_id"], plan["computer_output_flow_id"]),
        (computer["policy_digest"], computer_policy.digest),
        (computer["limits_digest"], computer_limits.digest),
        (descriptor["resource_reference"], computer["resource_reference"]),
        (descriptor["descriptor_digest"], computer["resource_descriptor_digest"]),
        (
            descriptor["descriptor_revision"],
            computer["resource_descriptor_revision"],
        ),
        (descriptor["principal_class"], computer["principal_class"]),
        (descriptor["trust_class"], computer["trust_class"]),
        (descriptor["containment"], computer["containment"]),
        (descriptor["contract_id"], computer["contract_id"]),
        (descriptor["contract_digest"], computer["contract_digest"]),
        (
            descriptor["contract_steward_plugin_id"],
            computer["contract_steward_plugin_id"],
        ),
    )
    if any(left != right for left, right in pairs) or "local.cli" not in tuple(
        policy["allowed_origins"]
    ):
        raise ValueError("initial Run CLI composition is inconsistent.")
    return prepare_result


def _preparation_result(
    state: SequentialRunInitialChallengePreparationState,
    *,
    fixture: bool,
) -> PreparedSequentialRunInitialChallenge | _FixturePreparedSequentialRunInitialChallenge:
    if fixture:
        return _FixturePreparedSequentialRunInitialChallenge(
            state=state,
            reason=f"test-fixture initial Run challenge {state.value}.",
            challenge=None,
            token_custody=None,
        )
    return PreparedSequentialRunInitialChallenge(
        state=state,
        reason=f"initial Run challenge {state.value}.",
        challenge=None,
        token_custody=None,
        live_currentness=None,
    )


def _revoke_live(
    live_currentness: SequentialRunInitialCurrentnessCustody | None,
) -> None:
    if live_currentness is not None:
        live_currentness.revoke_memory_owner()


def _abandon_result(
    live_currentness: SequentialRunInitialCurrentnessCustody | None,
    state: SequentialRunInitialChallengeState,
    *,
    app_home: Path,
    registered_challenge: SequentialRunSupervisedChallenge,
    challenge: SequentialRunSupervisedChallenge | None = None,
    fixture: bool,
) -> SequentialRunInitialChallengeResult | _FixtureSequentialRunInitialChallengeResult:
    if live_currentness is not None:
        revoke_live_computer_challenge_owner(
            app_home=app_home,
            authority_scope=registered_challenge.payload["authority_scope"],
            physical_resource_lock_id=registered_challenge.payload["physical_resource_lock_id"],
            challenge_id=registered_challenge.challenge_id,
            profile="sequential",
        )
    _revoke_live(live_currentness)
    return _result(state, challenge=challenge, fixture=fixture)


def _result(
    state: SequentialRunInitialChallengeState,
    *,
    challenge: SequentialRunSupervisedChallenge | None = None,
    fixture: bool,
) -> SequentialRunInitialChallengeResult | _FixtureSequentialRunInitialChallengeResult:
    if fixture:
        return _FixtureSequentialRunInitialChallengeResult(
            state=state,
            reason=f"test-fixture initial Run challenge {state.value}.",
            challenge=challenge,
            session_custody=None,
            token_claim=None,
        )
    return SequentialRunInitialChallengeResult(
        state=state,
        reason=f"initial Run challenge {state.value}.",
        challenge=challenge,
        live_custody=None,
    )


def _parse_timestamp(value: str) -> datetime:
    parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    if _format_timestamp(parsed) != value:
        raise ValueError("timestamp is not canonical UTC.")
    return parsed


def _format_timestamp(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _current_utc_timestamp() -> str:
    return _format_timestamp(datetime.now(UTC).replace(microsecond=0))


def _live_challenge_registry_utc_clock() -> datetime:
    return datetime.now(UTC)


__all__ = (
    "PreparedSequentialRunInitialChallenge",
    "SequentialRunInitialChallengePreparationState",
    "SequentialRunInitialChallengeResult",
    "SequentialRunInitialChallengeState",
)
