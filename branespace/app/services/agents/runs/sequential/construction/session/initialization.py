"""Private same-transaction session initialization for exact ADR-125 v2 consent."""

from __future__ import annotations

from contextlib import closing, suppress
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.construction.initial.challenge import (
    ApprovedSequentialRunResponseConstructionInitialChallenge,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge_persistence import (
    SequentialRunResponseConstructionChallengeConsumptionReceipt,
    read_durable_sequential_run_response_construction_challenge,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge_persistence import (
    consume_sequential_run_response_construction_challenge_in_current_transaction_with_receipt as _consume_v2_challenge,
)
from branespace.app.services.agents.runs.sequential.construction.initial.currentness import (
    CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN,
    SequentialRunResponseConstructionInitialCurrentnessCustody,
)
from branespace.app.services.agents.runs.sequential.construction.initial.memory_owner import (
    SequentialResponseConstructionBoundMemoryInitialOwner,
    SequentialResponseConstructionBoundMemoryRunCustody,
    _require_sequential_response_construction_initial_memory_owner_mode,
)
from branespace.app.services.agents.runs.sequential.preparation.session.challenge_initialization import (
    _scope_seed_matches_computer_profile,
    _transaction_utc_timestamp,
)
from branespace.app.services.agents.runs.sequential.preparation.session.consumption_authority import (
    _memory_consumption_authority_facts,
    _memory_consumption_authority_is_current_in_current_transaction,
)
from branespace.app.services.agents.runs.sequential.preparation.session.contracts import (
    SequentialRunDelegationScopeSeed,
    _delegation_scope_seed_for_response_construction_consumed_challenge,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    _SESSION_CUSTODY_GUARD,
    InitializedSequentialAgentSessionCustody,
)
from branespace.app.services.agents.runs.sequential.preparation.session.readback import (
    _strict_session_initialization_readback,
)
from branespace.app.services.computer_executions.custody.live_challenge_owners import (
    LiveComputerChallengeOwnerTransitionCustody,
    claim_live_computer_challenge_owner_transition,
)
from branespace.data_layer.sqlite.agents.challenges import (
    SQLiteSequentialRunChallengeStore,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialInitializationRuntimeStore,
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_custody import (
    SequentialRunResponseConstructionChallengeTokenCustody,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionPrepareResult,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
    invalidate_sequential_run_response_construction_challenge,
    validate_sequential_run_response_construction_challenge_prepare_result,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SequentialRunDelegation,
    new_active_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerLimits,
    SequentialRunComputerPolicy,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
    sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import Job, JobState, Run, RunState
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScope,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService

from .cleanup import (
    SequentialResponseConstructionSessionInitializationHandoff,
    SequentialRunResponseConstructionSessionCleanupCustody,
    _mint_sequential_response_construction_session_cleanup_custody,
    _recover_prior_session_initialization_publication_state,
)
from .consumed_live import (
    SequentialRunResponseConstructionConsumedLiveCustody,
)
from .failure_cleanup import (
    _deposit_pre_live_session_recovery_record,
    _recover_committed_pre_live_session_cleanup,
)

_INITIALIZATION_UNAVAILABLE = "selected v2 sequential session initialization is unavailable."
_INITIALIZATION_OUTCOME_UNKNOWN = (
    "selected v2 sequential session initialization outcome is unknown."
)


class _ConsumptionClaimLost(RuntimeError):
    pass


@dataclass(frozen=True, slots=True, repr=False)
class SequentialResponseConstructionAgentSessionInitializationResult:
    """Content-free publication status for a caller-retained exact handoff."""

    state: str
    reason: str
    invalidated_challenge: SequentialRunResponseConstructionSupervisedChallenge | None = None

    def __post_init__(self) -> None:
        if self.state not in {
            "initialized",
            "invalidated",
            "unavailable",
            "outcome_unknown",
            "cleanup_required",
        }:
            raise TypeError("selected v2 session initialization result state is invalid.")
        if self.state == "invalidated":
            if (
                type(self.invalidated_challenge)
                is not SequentialRunResponseConstructionSupervisedChallenge
                or self.invalidated_challenge.state
                is not SequentialRunSupervisedChallengeState.INVALIDATED
            ):
                raise TypeError("selected v2 invalidated session result is incomplete.")
        elif self.invalidated_challenge is not None:
            raise TypeError("selected v2 session status exposes an invalidated row.")

    def __repr__(self) -> str:
        return f"<selected v2 session initialization state={self.state}>"


def _initialize_approved_sequential_response_construction_agent_session(
    *,
    approved: ApprovedSequentialRunResponseConstructionInitialChallenge,
    handoff: SequentialResponseConstructionSessionInitializationHandoff,
) -> SequentialResponseConstructionAgentSessionInitializationResult:
    """Consume exact approved v2 consent with its zero-Move lifecycle prefix."""

    committed = False
    claimed = False
    app_home: Path | None = None
    approved_challenge: SequentialRunResponseConstructionSupervisedChallenge | None = None
    currentness: SequentialRunResponseConstructionInitialCurrentnessCustody | None = None
    receipt: SequentialRunResponseConstructionChallengeConsumptionReceipt | None = None
    invalidated: SequentialRunResponseConstructionSupervisedChallenge | None = None
    job: Job | None = None
    run: Run | None = None
    delegation: SequentialRunDelegation | None = None
    exact_memory_owner: SequentialResponseConstructionBoundMemoryInitialOwner | None = None
    memory_run_custody: SequentialResponseConstructionBoundMemoryRunCustody | None = None
    live_custody: SequentialRunResponseConstructionConsumedLiveCustody | None = None
    live_transition: LiveComputerChallengeOwnerTransitionCustody | None = None
    cleanup_custody: SequentialRunResponseConstructionSessionCleanupCustody | None = None
    initiator: AgentRunInitiator | None = None
    binding: SequentialAgentRunBinding | None = None
    authority_scope: SequentialAgentRunAuthorityScope | None = None
    failure_state: str | None = None
    try:
        prior_publication = _recover_prior_session_initialization_publication_state(
            handoff,
            destination=approved,
        )
        if prior_publication == "initialized":
            return _initialized_result()
        if prior_publication == "cleanup_required":
            return _cleanup_required_result()
        if prior_publication in {"outcome_unknown", "unavailable"}:
            return _failed_result(prior_publication)
        if (
            type(approved) is not ApprovedSequentialRunResponseConstructionInitialChallenge
            or type(handoff) is not SequentialResponseConstructionSessionInitializationHandoff
        ):
            raise TypeError(_INITIALIZATION_UNAVAILABLE)
        handoff._bind_approved_destination(approved)
        (
            app_home,
            approved_challenge,
            token_custody,
            currentness,
            binding,
            authority_scope,
            computer_policy,
            computer_limits,
            exact_memory_owner,
        ) = approved._claim_for_session_initialization(handoff=handoff)
        del approved
        claimed = True
        handoff._bind(challenge_id=approved_challenge.challenge_id)
        prepare_result = _require_initialization_inputs(
            app_home=app_home,
            challenge=approved_challenge,
            token_custody=token_custody,
            currentness=currentness,
            binding=binding,
            authority_scope=authority_scope,
            computer_policy=computer_policy,
            computer_limits=computer_limits,
        )
        exact_memory_owner = _require_sequential_response_construction_initial_memory_owner_mode(
            binding=binding,
            authority_scope=authority_scope,
            prepare_result=prepare_result,
            memory_owner=exact_memory_owner,
        )
        initiator = AgentRunInitiator.for_local_operator(
            command_origin=approved_challenge.payload["command_origin"]
        )
        _require_initialization_lineage(
            challenge=approved_challenge,
            prepare_result=prepare_result,
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
            computer_policy=computer_policy,
            computer_limits=computer_limits,
        )
        claim_live_computer_challenge_owner_transition(
            app_home=app_home,
            authority_scope=approved_challenge.payload["authority_scope"],
            physical_resource_lock_id=approved_challenge.payload["physical_resource_lock_id"],
            challenge_id=approved_challenge.challenge_id,
            profile="sequential",
            _response_construction_handoff=handoff,
        )
        live_transition = handoff._claim_live_transition()
        delegation_id = str(uuid4())
        job_id = str(uuid4())
        run_id = str(uuid4())
        handoff._bind_lifecycle_candidate(
            challenge_id=approved_challenge.challenge_id,
            invocation_id=approved_challenge.payload["invocation_id"],
            job_id=job_id,
            run_id=run_id,
            delegation_id=delegation_id,
            memory_mode=binding.payload["memory_mode"],
        )
        if exact_memory_owner is not None:
            exact_memory_owner.claim_for_consumption(
                challenge=approved_challenge,
                prepare_result=prepare_result,
                binding=binding,
                authority_scope=authority_scope,
            )

        with closing(connect_existing_database(database_path(app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            challenge_store = SQLiteSequentialRunChallengeStore(
                connection,
                transactions=transactions,
            )
            with transactions.transaction() as scope:
                transaction_now = _transaction_utc_timestamp(connection)
                inspection = currentness.inspect_before_consumption(challenge=approved_challenge)
                if inspection.state == "drift":
                    if inspection.invalidation_code is None:
                        raise RuntimeError(_INITIALIZATION_UNAVAILABLE)
                    invalidated = _invalidate_currentness_drift_in_current_transaction(
                        scope=scope,
                        store=challenge_store,
                        expected=approved_challenge,
                        invalidation_code=inspection.invalidation_code,
                        transitioned_at=transaction_now,
                    )
                elif inspection is not CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN:
                    raise RuntimeError(_INITIALIZATION_UNAVAILABLE)
                elif exact_memory_owner is not None:
                    recall, observe = exact_memory_owner._exact_plans_for_consumption_fence(
                        prepare_result=prepare_result,
                        binding=binding,
                        authority_scope=authority_scope,
                    )
                    facts = _memory_consumption_authority_facts(
                        recall=recall,
                        observe=observe,
                    )
                    if not _memory_consumption_authority_is_current_in_current_transaction(
                        connection=connection,
                        transactions=transactions,
                        scope=scope,
                        facts=facts,
                    ):
                        invalidated = _invalidate_currentness_drift_in_current_transaction(
                            scope=scope,
                            store=challenge_store,
                            expected=approved_challenge,
                            invalidation_code=(
                                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE
                            ),
                            transitioned_at=transaction_now,
                        )
                if invalidated is None:
                    seed = _delegation_scope_seed_for_response_construction_consumed_challenge(
                        challenge=approved_challenge,
                        binding=binding,
                        consumed_at=transaction_now,
                        lifetime_seconds=computer_policy.payload["delegation_lifetime_seconds"],
                    )
                    job, run, delegation = _create_zero_move_lifecycle_in_current_transaction(
                        connection=connection,
                        transactions=transactions,
                        scope=scope,
                        initiator=initiator,
                        binding=binding,
                        authority_scope=authority_scope,
                        seed=seed,
                        job_id=job_id,
                        run_id=run_id,
                        delegation_id=delegation_id,
                    )
                    receipt = _consume_v2_challenge(
                        scope=scope,
                        store=challenge_store,
                        expected=approved_challenge,
                        prepare_result=prepare_result,
                        job_id=job.id,
                        run_id=run.id,
                        delegation_id=delegation.delegation_id,
                        transitioned_at=transaction_now,
                    )
                    if not receipt.applied:
                        raise _ConsumptionClaimLost(_INITIALIZATION_UNAVAILABLE)
                    _require_exact_consumption_receipt(
                        receipt=receipt,
                        challenge=approved_challenge,
                        job=job,
                        run=run,
                        delegation=delegation,
                    )
                    _deposit_pre_live_session_recovery_record(
                        handoff,
                        app_home=app_home,
                        challenge=approved_challenge,
                        currentness=currentness,
                        receipt=receipt,
                        job=job,
                        run=run,
                        delegation=delegation,
                        initiator=initiator,
                        binding=binding,
                        authority_scope=authority_scope,
                    )
                transactions.require_active_for_connection(scope, connection=connection)
            if invalidated is None:
                handoff._mark_lifecycle_committed()
                committed = True
    except TransactionOutcomeUnknownError:
        failure_state = "outcome_unknown"
    except Exception:
        failure_state = "outcome_unknown" if committed else "unavailable"
    except BaseException:
        failure_state = "outcome_unknown" if committed else "unavailable"

    if failure_state is not None:
        recovered = _recover_committed_pre_live_session_cleanup(
            handoff,
            app_home=app_home,
            challenge=approved_challenge,
            currentness=currentness if claimed else None,
            receipt=receipt,
            job=job,
            run=run,
            delegation=delegation,
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
        )
        if recovered:
            return _cleanup_required_result()
        return _failed_result(failure_state)

    if invalidated is not None:
        try:
            durable_invalidated = _strict_v2_challenge_readback(
                app_home=app_home,
                expected=invalidated,
            )
        except Exception:
            return _failed_result("outcome_unknown")
        except BaseException:
            return _failed_result("outcome_unknown")
        try:
            handoff.settle_pre_lifecycle_abandon()
        except BaseException:
            return _failed_result("outcome_unknown")
        return SequentialResponseConstructionAgentSessionInitializationResult(
            state="invalidated",
            reason="selected v2 construction changed before consumption.",
            invalidated_challenge=durable_invalidated,
        )

    try:
        if (
            app_home is None
            or approved_challenge is None
            or currentness is None
            or receipt is None
            or job is None
            or run is None
            or delegation is None
        ):
            raise RuntimeError(_INITIALIZATION_OUTCOME_UNKNOWN)
        readback = _strict_session_initialization_readback(
            app_home=app_home,
            expected_job=job,
            expected_run=run,
            expected_delegation=delegation,
            initiator=initiator,
            agent_provider_plugin_id=binding.payload["agent_provider_plugin_id"],
            binding=binding,
            authority_scope=authority_scope,
        )
        durable_consumed = _strict_v2_challenge_readback(
            app_home=app_home,
            expected=receipt.challenge,
        )
        consumed_claim = token_custody.claim_consumed(durable_consumed)
        if exact_memory_owner is not None:
            memory_run_custody = exact_memory_owner.transfer_after_readback(
                consumed_claim=consumed_claim,
            )
        session_custody = InitializedSequentialAgentSessionCustody(
            _guard=_SESSION_CUSTODY_GUARD,
            job=readback[0],
            run=readback[1],
            delegation=readback[2],
            binding=binding,
            authority_scope=authority_scope,
        )
        live_custody = currentness._transfer_after_consumed_readback(
            consumed_claim=consumed_claim,
            session=session_custody,
            memory=memory_run_custody,
        )
        cleanup_custody = _mint_sequential_response_construction_session_cleanup_custody(
            app_home=app_home,
            authority_scope=durable_consumed.payload["authority_scope"],
            physical_resource_lock_id=durable_consumed.payload["physical_resource_lock_id"],
            challenge_id=durable_consumed.challenge_id,
            currentness=currentness,
            live=live_custody,
            terminal_projection=handoff._claim_terminal_projection_source(),
            transition=live_transition,
            registry_owned=True,
        )
        initialized = _initialized_result()
        live_custody._attach_session_tail_cleanup_backstop(cleanup_custody)
        handoff._deposit(live=live_custody, cleanup=cleanup_custody)
        handoff._publish_initialized()
        return initialized
    except BaseException:
        publication = _publish_tail_cleanup(
            handoff=handoff,
            live=live_custody,
            cleanup=cleanup_custody,
        )
        if publication is None:
            with suppress(BaseException):
                publication = _recover_prior_session_initialization_publication_state(
                    handoff,
                    destination=None,
                )
        if publication == "initialized":
            return _initialized_result()
        if publication == "cleanup_required":
            return _cleanup_required_result()
        if _recover_committed_pre_live_session_cleanup(
            handoff,
            app_home=app_home,
            challenge=approved_challenge,
            currentness=currentness,
            receipt=receipt,
            job=job,
            run=run,
            delegation=delegation,
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
        ):
            return _cleanup_required_result()
        return _failed_result("outcome_unknown")


def _require_initialization_inputs(
    *,
    app_home: object,
    challenge: object,
    token_custody: object,
    currentness: object,
    binding: object,
    authority_scope: object,
    computer_policy: object,
    computer_limits: object,
) -> SequentialRunResponseConstructionPrepareResult:
    if (
        not isinstance(app_home, Path)
        or type(challenge) is not SequentialRunResponseConstructionSupervisedChallenge
        or challenge.state is not SequentialRunSupervisedChallengeState.APPROVED
        or type(token_custody) is not SequentialRunResponseConstructionChallengeTokenCustody
        or token_custody.claimed
        or type(currentness) is not SequentialRunResponseConstructionInitialCurrentnessCustody
        or type(binding) is not SequentialAgentRunBinding
        or binding.payload["memory_mode"] != challenge.payload["memory_mode"]
        or type(authority_scope) is not SequentialAgentRunAuthorityScope
        or type(computer_policy) is not SequentialRunComputerPolicy
        or type(computer_limits) is not SequentialRunComputerLimits
    ):
        raise TypeError(_INITIALIZATION_UNAVAILABLE)
    prepare_result = token_custody.prepare_result
    if type(prepare_result) is not SequentialRunResponseConstructionPrepareResult:
        raise TypeError(_INITIALIZATION_UNAVAILABLE)
    currentness._require_exact_initial_inputs(
        prepare_result=prepare_result,
        binding=binding,
        authority_scope=authority_scope,
        computer_policy=computer_policy,
        computer_limits=computer_limits,
    )
    validate_sequential_run_response_construction_challenge_prepare_result(
        challenge,
        prepare_result=prepare_result,
    )
    token_custody.validate_snapshot(challenge)
    return prepare_result


def _require_initialization_lineage(
    *,
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    initiator: AgentRunInitiator,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    computer_policy: SequentialRunComputerPolicy,
    computer_limits: SequentialRunComputerLimits,
) -> None:
    payload = challenge.payload
    seed = _delegation_scope_seed_for_response_construction_consumed_challenge(
        challenge=challenge,
        binding=binding,
        consumed_at=payload["approved_at"],
        lifetime_seconds=computer_policy.payload["delegation_lifetime_seconds"],
    )
    if (
        initiator.actor_id != SEQUENTIAL_RUN_ACTOR_ID
        or initiator.actor_id != payload["actor_id"]
        or initiator.command_origin != payload["command_origin"]
        or payload["agent_binding_digest"] != binding.digest
        or payload["computer_binding_digest"] != binding.computer_binding_digest
        or payload["plan_commitment"] != prepare_result.plan_commitment
        or authority_scope.payload["initiator"] != initiator.payload
        or authority_scope.payload["binding_digest"] != binding.digest
        or authority_scope.payload["plan_commitment"] != prepare_result.plan_commitment
        or authority_scope.payload["computer_output_flow_id"]
        != binding.payload["computer_output_flow_id"]
        or not _scope_seed_matches_computer_profile(
            seed=seed,
            policy=computer_policy,
            limits=computer_limits,
        )
    ):
        raise ValueError(_INITIALIZATION_UNAVAILABLE)
    computer = binding.computer_binding
    if any(
        left != right
        for left, right in (
            (payload["physical_resource_lock_id"], computer["physical_resource_lock_id"]),
            (seed.principal_digest, computer["principal_digest"]),
            (payload["policy_digest"], computer["policy_digest"]),
            (payload["limits_digest"], computer["limits_digest"]),
        )
    ):
        raise ValueError(_INITIALIZATION_UNAVAILABLE)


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


def _invalidate_currentness_drift_in_current_transaction(
    *,
    scope: TransactionScope,
    store: SQLiteSequentialRunChallengeStore,
    expected: SequentialRunResponseConstructionSupervisedChallenge,
    invalidation_code: object,
    transitioned_at: str,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    current = store.access(
        scope=scope,
        challenge_id=expected.challenge_id,
        now=transitioned_at,
    )
    if current != expected:
        raise _ConsumptionClaimLost(_INITIALIZATION_UNAVAILABLE)
    replacement = invalidate_sequential_run_response_construction_challenge(
        expected,
        invalidation_code=invalidation_code,
        transitioned_at=transitioned_at,
    )
    persisted = store.compare_and_set(
        scope=scope,
        expected=expected,
        replacement=replacement,
    )
    if persisted != replacement:
        raise RuntimeError(_INITIALIZATION_UNAVAILABLE)
    return replacement


def _require_exact_consumption_receipt(
    *,
    receipt: SequentialRunResponseConstructionChallengeConsumptionReceipt,
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    job: Job,
    run: Run,
    delegation: SequentialRunDelegation,
) -> None:
    consumed = receipt.challenge
    if (
        type(receipt) is not SequentialRunResponseConstructionChallengeConsumptionReceipt
        or not receipt.applied
        or type(consumed) is not SequentialRunResponseConstructionSupervisedChallenge
        or consumed.state is not SequentialRunSupervisedChallengeState.CONSUMED
        or consumed.challenge_id != challenge.challenge_id
        or consumed.payload["job_id"] != job.id
        or consumed.payload["run_id"] != run.id
        or consumed.payload["delegation_id"] != delegation.delegation_id
    ):
        raise RuntimeError(_INITIALIZATION_UNAVAILABLE)


def _strict_v2_challenge_readback(
    *,
    app_home: Path,
    expected: SequentialRunResponseConstructionSupervisedChallenge,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    current = read_durable_sequential_run_response_construction_challenge(
        app_home=app_home,
        challenge_id=expected.challenge_id,
    )
    if current != expected:
        raise RuntimeError(_INITIALIZATION_OUTCOME_UNKNOWN)
    return expected


def _failed_result(state: str) -> SequentialResponseConstructionAgentSessionInitializationResult:
    return SequentialResponseConstructionAgentSessionInitializationResult(
        state=state,
        reason=(
            _INITIALIZATION_OUTCOME_UNKNOWN
            if state == "outcome_unknown"
            else _INITIALIZATION_UNAVAILABLE
        ),
    )


def _cleanup_required_result() -> SequentialResponseConstructionAgentSessionInitializationResult:
    return SequentialResponseConstructionAgentSessionInitializationResult(
        state="cleanup_required",
        reason="selected v2 session cleanup requires exact retry.",
    )


def _initialized_result() -> SequentialResponseConstructionAgentSessionInitializationResult:
    return SequentialResponseConstructionAgentSessionInitializationResult(
        state="initialized",
        reason="selected v2 challenge consumed and session initialized.",
    )


def _publish_tail_cleanup(
    *,
    handoff: object,
    live: object,
    cleanup: object,
) -> str | None:
    """Deposit/publish exact cleanup without raising through an active handler."""

    try:
        if type(handoff) is not SequentialResponseConstructionSessionInitializationHandoff:
            return None
        with handoff._lock:
            exact_live = live if live is not None else handoff._live
            exact_cleanup = cleanup if cleanup is not None else handoff._cleanup
            state = handoff._state
            retained_live = handoff._live
            retained_cleanup = handoff._cleanup
        if (
            type(exact_live) is not SequentialRunResponseConstructionConsumedLiveCustody
            or type(exact_cleanup) is not SequentialRunResponseConstructionSessionCleanupCustody
        ):
            return None
        if retained_live is exact_live and retained_cleanup is exact_cleanup:
            if state == "published_initialized":
                return "initialized"
            if state == "published_cleanup_required":
                return "cleanup_required"
        with suppress(BaseException):
            handoff._deposit(live=exact_live, cleanup=exact_cleanup)
        with suppress(BaseException):
            handoff._publish_cleanup_required()
        with handoff._lock:
            if handoff._live is exact_live and handoff._cleanup is exact_cleanup:
                if handoff._state == "published_initialized":
                    return "initialized"
                if handoff._state == "published_cleanup_required":
                    return "cleanup_required"
        return None
    except BaseException:
        return None


__all__: tuple[str, ...] = ()
