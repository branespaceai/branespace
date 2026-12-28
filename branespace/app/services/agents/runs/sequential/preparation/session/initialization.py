"""Private ADR-123 lifecycle/delegation initialization and launch fence."""

from __future__ import annotations

from contextlib import closing, suppress
from dataclasses import dataclass
from pathlib import Path
from threading import get_ident
from typing import Any
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    _transaction_utc_timestamp,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunPrepareResult,
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeState,
    revalidate_sequential_run_supervised_challenge,
    validate_sequential_run_challenge_prepare_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerLimits,
    SequentialRunComputerPolicy,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialWorkerSettings,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnRecord
from branespace.kernel.domain.extensions.runtime import (
    Job,
    Run,
)
from branespace.kernel.domain.governance.agent_run_policy import (
    agent_run_policy_snapshot_from_value,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
)

from .callback_predicate import _SESSION_PREDICATE_GUARD, InitializedSequentialAgentSessionPredicate
from .challenge_initialization import (
    _consume_approved_challenge_and_initialize_sequential_agent_session,  # noqa: F401
    _consume_initial_challenge_in_transaction,
    _invalidate_if_consumption_seal_changed_in_current_transaction,
    _require_initialization_turn_readback,
    _scope_seed_matches_approved_challenge,
    _scope_seed_matches_computer_profile,
    _sealed_authorities_match_binding,
    _seed_at_authoritative_consumption,
    _strict_sequential_run_challenge_readback,
)
from .contracts import (
    SequentialAgentSessionCurrentness,
    SequentialRunDelegationScopeSeed,
    _require_exact_consumed_session_correlation,
)
from .diagnostics import report_run_failure
from .lifecycle import _create_zero_move_lifecycle_in_current_transaction
from .readback import (
    _strict_session_initialization_readback,
)

SEQUENTIAL_SESSION_INITIALIZATION_UNAVAILABLE_REASON = (
    "sequential agent session initialization is unavailable."
)
SEQUENTIAL_SESSION_INITIALIZATION_OUTCOME_UNKNOWN_REASON = (
    "sequential agent session initialization outcome is unknown."
)
_SESSION_CLAIM_GUARD = object()
_SESSION_CUSTODY_GUARD = object()
_FIXTURE_CHALLENGE_CONSUMPTION_GUARD = object()


class InitializedSequentialAgentSessionClaim:
    """Thread-affine canonical lifecycle/delegation readback for the coordinator."""

    __slots__ = (
        "_authority_scope",
        "_binding",
        "_delegation",
        "_job",
        "_history",
        "_storage_provider",
        "_predicate_bound",
        "_run",
        "_thread_id",
    )

    def __init__(
        self,
        *,
        _guard: object,
        storage_provider,
        job: Job,
        run: Run,
        delegation: SequentialRunDelegation,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        expected_history: CoreHistoryAdmission | None = None,
    ) -> None:
        if _guard is not _SESSION_CLAIM_GUARD:
            raise TypeError("initialized sequential agent session claim is not mintable.")
        self._thread_id = get_ident()
        self._job = job
        self._run = run
        self._delegation = delegation
        self._binding = binding
        self._authority_scope = authority_scope
        self._history = expected_history
        self._storage_provider = storage_provider
        self._predicate_bound = False

    @property
    def job(self) -> Job:
        self._require_thread()
        return self._job

    @property
    def run(self) -> Run:
        self._require_thread()
        return self._run

    @property
    def delegation(self) -> SequentialRunDelegation:
        self._require_thread()
        return self._delegation

    @property
    def binding(self) -> SequentialAgentRunBinding:
        self._require_thread()
        return self._binding

    @property
    def authority_scope(self) -> SequentialAgentRunAuthorityScope:
        self._require_thread()
        return self._authority_scope

    def bind_move_session_predicate(
        self,
        *,
        storage: RunStorage,
        currentness: SequentialAgentSessionCurrentness,
    ) -> InitializedSequentialAgentSessionPredicate:
        """Bind the canonical claim to one exact provider callback transaction lane."""

        self._require_thread()
        if self._predicate_bound:
            raise RuntimeError("initialized sequential agent session predicate was already bound.")
        if type(storage) is not RunStorage or (
            storage.provider is not self._storage_provider or storage.history != self._history
        ):
            raise TypeError("sequential agent session predicate storage owner is invalid.")
        if not callable(getattr(currentness, "session_is_current_in_current_transaction", None)):
            raise TypeError("sequential agent session currentness predicate is invalid.")
        predicate = InitializedSequentialAgentSessionPredicate(
            _guard=_SESSION_PREDICATE_GUARD,
            storage=storage,
            job=self._job,
            run=self._run,
            delegation=self._delegation,
            binding=self._binding,
            authority_scope=self._authority_scope,
            currentness=currentness,
            expected_history=self._history,
        )
        self._predicate_bound = True
        return predicate

    def __copy__(self) -> Any:
        raise TypeError("initialized sequential agent session claim is noncopyable.")

    def __deepcopy__(self, memo: object) -> Any:
        del memo
        raise TypeError("initialized sequential agent session claim is noncopyable.")

    def __reduce__(self) -> Any:
        raise TypeError("initialized sequential agent session claim is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> Any:
        del protocol
        raise TypeError("initialized sequential agent session claim is nonserializable.")

    def _require_thread(self) -> None:
        if get_ident() != self._thread_id:
            raise RuntimeError(
                "initialized sequential agent session claim belongs to another thread."
            )


class InitializedSequentialAgentSessionCustody:
    """One-use handoff from committed initialization to the live coordinator."""

    __slots__ = (
        "_authority_scope",
        "_binding",
        "_claimed",
        "_delegation",
        "_history",
        "_storage_provider",
        "_job",
        "_run",
        "_thread_id",
        "_function_tool_readback",
    )

    def __init__(
        self,
        *,
        _guard: object,
        storage_provider,
        job: Job,
        run: Run,
        delegation: SequentialRunDelegation,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        expected_history: CoreHistoryAdmission | None = None,
        _function_tool_readback=None,
    ) -> None:
        if _guard is not _SESSION_CUSTODY_GUARD:
            raise TypeError("initialized sequential agent session custody is not mintable.")
        self._thread_id = get_ident()
        self._claimed = False
        self._job = job
        self._run = run
        self._delegation = delegation
        self._binding = binding
        self._authority_scope = authority_scope
        self._history = expected_history
        self._storage_provider = storage_provider
        self._function_tool_readback = _function_tool_readback

    def _take_confirmed_function_tool_turn(self, *, consent, challenge):
        """Transfer acknowledged metadata; actual disclosure observes current facts."""
        self._require_thread()
        receipt = self._function_tool_readback
        if (
            self._claimed
            or type(receipt) is not tuple
            or len(receipt) != 3
            or receipt[0] is not consent
            or type(receipt[1]) is not SequentialRunSupervisedChallenge
            or receipt[1] != challenge
            or type(receipt[2]) is not AgentSessionTurnRecord
        ):
            raise RuntimeError("Initialized function-tool turn receipt is unavailable.")
        turn = receipt[2]
        if (
            turn.job_id != self._job.id
            or turn.run_id != self._run.id
            or turn.move_id is not None
            or turn.agent_run_invocation_id != challenge.payload["invocation_id"]
        ):
            raise RuntimeError("Initialized function-tool turn receipt is inexact.")
        self._function_tool_readback = None
        return turn

    def claim_for_worker_launch(self) -> InitializedSequentialAgentSessionClaim:
        self._require_thread()
        if self._claimed:
            raise RuntimeError("initialized sequential agent session was already claimed.")
        self._claimed = True
        self._function_tool_readback = None
        return InitializedSequentialAgentSessionClaim(
            _guard=_SESSION_CLAIM_GUARD,
            storage_provider=self._storage_provider,
            job=self._job,
            run=self._run,
            delegation=self._delegation,
            binding=self._binding,
            authority_scope=self._authority_scope,
            expected_history=self._history,
        )

    def _require_exact_consumed_challenge(
        self,
        *,
        challenge: SequentialRunSupervisedChallenge,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
    ) -> None:
        self._require_thread()
        _require_exact_consumed_session_correlation(
            session=self,
            challenge=challenge,
            binding=binding,
            authority_scope=authority_scope,
            response_construction=False,
        )

    def _require_exact_consumed_response_construction_challenge(
        self,
        *,
        challenge: SequentialRunResponseConstructionSupervisedChallenge,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
    ) -> None:
        self._require_thread()
        _require_exact_consumed_session_correlation(
            session=self,
            challenge=challenge,
            binding=binding,
            authority_scope=authority_scope,
            response_construction=True,
        )

    def _deposit_response_construction_worker_launch_claim(self, *, destination: object) -> None:
        from ...construction.production import worker_launch_handoff as handoff

        handoff._deposit_response_construction_worker_launch_claim_from_session(
            self, destination=destination
        )

    def _acknowledge_response_construction_worker_launch(self, *, destination: object) -> None:
        from ...construction.production import worker_launch_handoff as handoff

        handoff._acknowledge_response_construction_worker_launch_from_session(
            self, destination=destination
        )

    def _delegation_expires_at_for_worker_plan(self) -> str:
        """Expose only the strict-readback expiry to the private live transfer."""

        self._require_thread()
        if self._claimed:
            raise RuntimeError("initialized sequential agent session was already claimed.")
        return self._delegation.scope.expires_at

    def __copy__(self) -> Any:
        raise TypeError("initialized sequential agent session custody is noncopyable.")

    def __deepcopy__(self, memo: object) -> Any:
        del memo
        raise TypeError("initialized sequential agent session custody is noncopyable.")

    def __reduce__(self) -> Any:
        raise TypeError("initialized sequential agent session custody is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> Any:
        del protocol
        raise TypeError("initialized sequential agent session custody is nonserializable.")

    def _require_thread(self) -> None:
        if get_ident() != self._thread_id:
            raise RuntimeError(
                "initialized sequential agent session custody belongs to another thread."
            )


@dataclass(frozen=True, slots=True)
class SequentialAgentSessionInitializationResult:
    state: str
    reason: str
    custody: InitializedSequentialAgentSessionCustody | None
    consumed_challenge: SequentialRunSupervisedChallenge | None
    invalidated_challenge: SequentialRunSupervisedChallenge | None = None


def _initialize_sequential_agent_session(
    *,
    app_home: Path,
    initiator: AgentRunInitiator,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    delegation_scope_seed: SequentialRunDelegationScopeSeed,
    computer_policy: SequentialRunComputerPolicy,
    computer_limits: SequentialRunComputerLimits,
    approved_challenge: SequentialRunSupervisedChallenge | None,
    prepare_result: SequentialRunPrepareResult | None,
    sealed_worker_settings: AgentRunSequentialWorkerSettings | None,
    sealed_authority: object | None,
    fixture_challenge_consumption_guard: object | None,
    storage_provider: ConversationStorageProvider | None = None,
    fixture_history: CoreHistoryAdmission | None = None,
) -> SequentialAgentSessionInitializationResult:
    """Initialize either the explicit fixture seam or the production launch fence."""

    job: Job | None = None
    run: Run | None = None
    delegation: SequentialRunDelegation | None = None
    consumed_challenge: SequentialRunSupervisedChallenge | None = None
    invalidated_challenge: SequentialRunSupervisedChallenge | None = None
    refusal = None
    committed = False
    try:
        fixture_challenge_consumption = (
            fixture_challenge_consumption_guard is _FIXTURE_CHALLENGE_CONSUMPTION_GUARD
            and approved_challenge is not None
            and prepare_result is not None
            and sealed_worker_settings is None
            and sealed_authority is None
        )
        if fixture_challenge_consumption_guard is not None and not fixture_challenge_consumption:
            raise ValueError("fixture challenge consumption guard is invalid.")
        if not isinstance(initiator, AgentRunInitiator):
            raise ValueError("initiator is not exact.")
        if not isinstance(binding, SequentialAgentRunBinding):
            raise ValueError("binding is not exact.")
        if not isinstance(authority_scope, SequentialAgentRunAuthorityScope):
            raise ValueError("authority scope is not exact.")
        if not isinstance(delegation_scope_seed, SequentialRunDelegationScopeSeed):
            raise ValueError("delegation scope seed is not exact.")
        if (
            type(computer_policy) is not SequentialRunComputerPolicy
            or type(computer_limits) is not SequentialRunComputerLimits
        ):
            raise ValueError("sequential computer policy or limits are not exact.")
        if (approved_challenge is None) != (prepare_result is None):
            raise ValueError("challenge launch proof is incomplete.")
        if (
            approved_challenge is not None
            and not fixture_challenge_consumption
            and (sealed_worker_settings is None or sealed_authority is None)
        ):
            raise ValueError("production challenge consumption authority is incomplete.")
        if not fixture_challenge_consumption and not _sealed_authorities_match_binding(
            binding,
            sealed_worker_settings,
            sealed_authority,
        ):
            raise ValueError("sealed consumption authorities do not match the binding.")
        if approved_challenge is not None:
            approved_challenge = revalidate_sequential_run_supervised_challenge(approved_challenge)
            if (
                approved_challenge.state is not SequentialRunSupervisedChallengeState.APPROVED
                or prepare_result is None
                or not _scope_seed_matches_approved_challenge(
                    seed=delegation_scope_seed,
                    challenge=approved_challenge,
                )
            ):
                raise ValueError("approved challenge launch proof is inconsistent.")
            validate_sequential_run_challenge_prepare_result(
                approved_challenge,
                prepare_result=prepare_result,
            )
        if (
            initiator.actor_id != computer_policy.payload["actor_id"]
            or initiator.payload.get("remote_channel") != delegation_scope_seed.remote_channel
            or initiator.command_origin != delegation_scope_seed.command_origin
            or delegation_scope_seed.agent_binding_digest != binding.digest
            or delegation_scope_seed.computer_binding_digest != binding.computer_binding_digest
            or authority_scope.payload["initiator"] != initiator.payload
            or authority_scope.payload["binding_digest"] != binding.digest
            or authority_scope.payload["plan_commitment"] != delegation_scope_seed.plan_commitment
            or authority_scope.payload["computer_output_flow_id"]
            != binding.payload["computer_output_flow_id"]
            or not _scope_seed_matches_computer_profile(
                seed=delegation_scope_seed,
                policy=computer_policy,
                limits=computer_limits,
            )
        ):
            raise ValueError("session initialization lineage is inconsistent.")
        computer_binding = binding.computer_binding
        for scope_value, binding_value in (
            (
                delegation_scope_seed.physical_resource_lock_id,
                computer_binding["physical_resource_lock_id"],
            ),
            (delegation_scope_seed.principal_digest, computer_binding["principal_digest"]),
            (delegation_scope_seed.policy_digest, computer_binding["policy_digest"]),
            (delegation_scope_seed.limits_digest, computer_binding["limits_digest"]),
        ):
            if scope_value != binding_value:
                raise ValueError("delegation scope does not match its computer binding.")

        delegation_id = str(uuid4())
        job_id = str(uuid4())
        run_id = str(uuid4())
        expired_after_lock = False

        if sealed_authority is not None:
            provider = sealed_authority.storage_provider
            expected_history = sealed_authority.history
            if storage_provider is not None and storage_provider is not provider:
                raise ValueError("Initialization provider differs from sealed authority.")
        else:
            if storage_provider is None:
                raise ValueError("Fixture initialization requires its owning selected storage.")
            provider = storage_provider
            expected_history = fixture_history
        with closing(RunStorage(provider, expected_history)) as owner:
            with owner.write("sequential.initialize") as phase:
                session, transaction_scope = phase.session, phase.scope
                challenge_store = session.sequential_challenges
                effective_seed = delegation_scope_seed
                durable_challenge = None
                if approved_challenge is not None:
                    if prepare_result is None:
                        raise ValueError("challenge launch material disappeared.")
                    transaction_now = _transaction_utc_timestamp(session, transaction_scope)
                    durable_challenge = challenge_store.access(
                        scope=transaction_scope,
                        challenge_id=approved_challenge.challenge_id,
                        now=transaction_now,
                    )
                    if (
                        durable_challenge is not None
                        and durable_challenge.state is SequentialRunSupervisedChallengeState.EXPIRED
                    ):
                        expired_after_lock = True
                    elif durable_challenge != approved_challenge:
                        raise ValueError("approved challenge launch claim was lost.")
                    effective_seed = _seed_at_authoritative_consumption(
                        delegation_scope_seed,
                        consumed_at=transaction_now,
                        lifetime_seconds=computer_policy.payload["delegation_lifetime_seconds"],
                    )
                    if not expired_after_lock and not fixture_challenge_consumption:
                        invalidated_challenge, refusal = (
                            _invalidate_if_consumption_seal_changed_in_current_transaction(
                                storage=session,
                                scope=transaction_scope,
                                challenge_store=challenge_store,
                                challenge=durable_challenge,
                                settings=sealed_worker_settings,
                                authority=sealed_authority,
                                transitioned_at=transaction_now,
                            )
                        )
                if expired_after_lock:
                    session.require_participants(transaction_scope)
                elif invalidated_challenge is None:
                    session.require_participants(transaction_scope)
                    consent = (
                        None if sealed_authority is None else sealed_authority.function_tool_consent
                    )
                    if consent is not None and consent.memory_owner is not None:
                        # This exact Run-creation writer owns both consumption
                        # checks. No earlier allow or read snapshot is carried in.
                        consent.memory_owner.claim_for_consumption(
                            challenge=durable_challenge,
                            prepare_result=prepare_result,
                            binding=binding,
                            authority_scope=authority_scope,
                            storage_session=session,
                            transaction_scope=transaction_scope,
                        )
                    session.computer_delegation_policy.inspect().policy.require_permits(
                        computer_allowance=computer_policy.payload["computer_allowance"],
                        delegation_lifetime_seconds=(
                            computer_policy.payload["delegation_lifetime_seconds"]
                        ),
                    )
                    job, run, delegation = _create_zero_move_lifecycle_in_current_transaction(
                        storage=session,
                        scope=transaction_scope,
                        initiator=initiator,
                        binding=binding,
                        authority_scope=authority_scope,
                        seed=effective_seed,
                        job_id=job_id,
                        run_id=run_id,
                        delegation_id=delegation_id,
                        agent_run_policy=(
                            agent_run_policy_snapshot_from_value(
                                prepare_result.plan.payload["agent_run_policy"]
                            )
                            if prepare_result is not None
                            and "agent_run_policy" in prepare_result.plan.payload
                            else session.agent_run_policy.inspect()
                            if binding.payload["execution_profile"]
                            in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
                            else None
                        ),
                    )
                    if approved_challenge is not None:
                        consumed_challenge = _consume_initial_challenge_in_transaction(
                            connection=None,
                            transactions=None,
                            storage=session,
                            scope=transaction_scope,
                            challenge_store=challenge_store,
                            challenge=durable_challenge,
                            prepare_result=prepare_result,
                            delegation=delegation,
                            consumed_at=effective_seed.consumed_at,
                            authority=sealed_authority,
                        )
            committed = True
    except TransactionOutcomeUnknownError, TransactionCommittedCleanupError:
        return SequentialAgentSessionInitializationResult(
            state="outcome_unknown",
            reason=SEQUENTIAL_SESSION_INITIALIZATION_OUTCOME_UNKNOWN_REASON,
            custody=None,
            consumed_challenge=None,
        )
    except Exception as error:
        if not committed:
            report_run_failure(
                challenge_id=(
                    approved_challenge.challenge_id
                    if isinstance(approved_challenge, SequentialRunSupervisedChallenge)
                    else None
                ),
                stage="initialization",
                error=error,
            )
        return SequentialAgentSessionInitializationResult(
            state="outcome_unknown" if committed else "unavailable",
            reason=(
                SEQUENTIAL_SESSION_INITIALIZATION_OUTCOME_UNKNOWN_REASON
                if committed
                else SEQUENTIAL_SESSION_INITIALIZATION_UNAVAILABLE_REASON
            ),
            custody=None,
            consumed_challenge=None,
        )

    if invalidated_challenge is not None:
        # Keep diagnostic handlers outside the writer. Only the exact readback
        # below can establish that no Run was created.
        if refusal is not None:
            report_run_failure(
                challenge_id=invalidated_challenge.challenge_id, stage="consumption", error=refusal
            )
        try:
            with (
                closing(RunStorage(provider, expected_history)) as owner,
                owner.read("sequential.initialize_confirmation") as phase,
            ):
                durable_invalidated = _strict_sequential_run_challenge_readback(
                    expected=invalidated_challenge,
                    storage_phase=phase,
                )
        except Exception:
            return SequentialAgentSessionInitializationResult(
                state="outcome_unknown",
                reason=SEQUENTIAL_SESSION_INITIALIZATION_OUTCOME_UNKNOWN_REASON,
                custody=None,
                consumed_challenge=None,
            )
        return SequentialAgentSessionInitializationResult(
            state="invalidated",
            reason="sequential authority changed before challenge consumption.",
            custody=None,
            consumed_challenge=None,
            invalidated_challenge=durable_invalidated,
        )

    if expired_after_lock or job is None or run is None or delegation is None:
        return SequentialAgentSessionInitializationResult(
            state="unavailable",
            reason=SEQUENTIAL_SESSION_INITIALIZATION_UNAVAILABLE_REASON,
            custody=None,
            consumed_challenge=None,
        )
    durable_consumed: SequentialRunSupervisedChallenge | None = None
    confirmed_turn = None
    try:
        with (
            closing(RunStorage(provider, expected_history)) as owner,
            owner.read("sequential.initialize_confirmation") as phase,
        ):
            readback = _strict_session_initialization_readback(
                storage_phase=phase,
                expected_job=job,
                expected_run=run,
                expected_delegation=delegation,
                initiator=initiator,
                agent_provider_plugin_id=binding.payload["agent_provider_plugin_id"],
                binding=binding,
                authority_scope=authority_scope,
                require_turn_binding=sealed_authority is not None
                and sealed_authority.function_tool_consent is not None,
            )
            if consumed_challenge is not None:
                durable_consumed = _strict_sequential_run_challenge_readback(
                    expected=consumed_challenge,
                    storage_phase=phase,
                )
                confirmed_turn = _require_initialization_turn_readback(
                    challenge=durable_consumed, authority=sealed_authority, storage_phase=phase
                )
    except Exception as error:
        with suppress(BaseException):
            report_run_failure(
                challenge_id=None
                if consumed_challenge is None
                else consumed_challenge.challenge_id,
                run_id=run.id,
                stage="initialization",
                error=error,
            )
        return SequentialAgentSessionInitializationResult(
            state="outcome_unknown",
            reason=SEQUENTIAL_SESSION_INITIALIZATION_OUTCOME_UNKNOWN_REASON,
            custody=None,
            consumed_challenge=None,
        )
    return SequentialAgentSessionInitializationResult(
        state="initialized",
        reason="sequential agent session initialized.",
        custody=InitializedSequentialAgentSessionCustody(
            _guard=_SESSION_CUSTODY_GUARD,
            storage_provider=provider,
            expected_history=expected_history,
            job=readback[0],
            run=readback[1],
            delegation=readback[2],
            binding=binding,
            authority_scope=authority_scope,
            _function_tool_readback=(
                None
                if confirmed_turn is None
                else (sealed_authority.function_tool_consent, durable_consumed, confirmed_turn)
            ),
        ),
        consumed_challenge=durable_consumed,
    )
