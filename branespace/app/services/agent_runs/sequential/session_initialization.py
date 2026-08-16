"""Private ADR-123 lifecycle/delegation initialization and launch fence."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from threading import get_ident
from typing import Any
from uuid import uuid4

from branespace.app.services.agent_runs.sequential.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.app.services.agent_runs.sequential.session_challenge_initialization import (
    _consume_approved_challenge_and_initialize_sequential_agent_session,  # noqa: F401
    _invalidate_if_consumption_seal_changed_in_current_transaction,
    _scope_seed_matches_approved_challenge,
    _scope_seed_matches_computer_profile,
    _sealed_authorities_match_binding,
    _seed_at_authoritative_consumption,
    _strict_sequential_run_challenge_readback,
    _transaction_utc_timestamp,
)
from branespace.app.services.agent_runs.sequential.session_contracts import (
    SequentialAgentSessionCurrentness,
    SequentialAgentSessionCurrentnessPhase,
    SequentialRunDelegationScopeSeed,
    _require_exact_consumed_session_correlation,
)
from branespace.app.services.agent_runs.sequential.session_readback import (
    _strict_session_initialization_readback,
)
from branespace.data_layer.sqlite.agent_run_challenges import (
    SQLiteSequentialRunChallengeStore,
)
from branespace.data_layer.sqlite.agent_run_delegations.store import (
    SQLiteSequentialInitializationRuntimeStore,
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential_computer_executions import (
    SequentialRunComputerLimits,
    SequentialRunComputerPolicy,
)
from branespace.kernel.domain.agents.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
)
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SequentialRunPrepareResult,
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeState,
    consume_sequential_run_challenge,
    revalidate_sequential_run_supervised_challenge,
    validate_sequential_run_challenge_prepare_result,
)
from branespace.kernel.domain.agents.sequential_run_delegations import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SequentialRunDelegation,
    SequentialRunDelegationState,
    new_active_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
    sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sequential_worker_contracts import (
    AgentRunSequentialWorkerSettings,
)
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    MoveState,
    Run,
    RunState,
)
from branespace.kernel.ports.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScope,
)
from branespace.kernel.services.runtime.service import RuntimeService

SEQUENTIAL_SESSION_INITIALIZATION_UNAVAILABLE_REASON = (
    "sequential agent session initialization is unavailable."
)
SEQUENTIAL_SESSION_INITIALIZATION_OUTCOME_UNKNOWN_REASON = (
    "sequential agent session initialization outcome is unknown."
)
_SESSION_CLAIM_GUARD = object()
_SESSION_PREDICATE_GUARD = object()
_SESSION_CUSTODY_GUARD = object()
_FIXTURE_CHALLENGE_CONSUMPTION_GUARD = object()


class InitializedSequentialAgentSessionClaim:
    """Thread-affine canonical lifecycle/delegation readback for the coordinator."""

    __slots__ = (
        "_authority_scope",
        "_binding",
        "_delegation",
        "_job",
        "_predicate_bound",
        "_run",
        "_thread_id",
    )

    def __init__(
        self,
        *,
        _guard: object,
        job: Job,
        run: Run,
        delegation: SequentialRunDelegation,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
    ) -> None:
        if _guard is not _SESSION_CLAIM_GUARD:
            raise TypeError("initialized sequential agent session claim is not mintable.")
        self._thread_id = get_ident()
        self._job = job
        self._run = run
        self._delegation = delegation
        self._binding = binding
        self._authority_scope = authority_scope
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
        connection: Any,
        transactions: SQLiteUnitOfWork,
        currentness: SequentialAgentSessionCurrentness,
    ) -> InitializedSequentialAgentSessionPredicate:
        """Bind the canonical claim to one exact SQLite callback transaction lane."""

        self._require_thread()
        if self._predicate_bound:
            raise RuntimeError("initialized sequential agent session predicate was already bound.")
        if type(transactions) is not SQLiteUnitOfWork:
            raise TypeError("sequential agent session predicate participants are invalid.")
        if not callable(getattr(currentness, "session_is_current_in_current_transaction", None)):
            raise TypeError("sequential agent session currentness predicate is invalid.")
        predicate = InitializedSequentialAgentSessionPredicate(
            _guard=_SESSION_PREDICATE_GUARD,
            connection=connection,
            transactions=transactions,
            job=self._job,
            run=self._run,
            delegation=self._delegation,
            binding=self._binding,
            authority_scope=self._authority_scope,
            currentness=currentness,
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


class InitializedSequentialAgentSessionPredicate:
    """SQLite-serialized session fence for Memory/model Move admission/delivery."""

    __slots__ = (
        "_active_callback",
        "_authority_scope",
        "_binding",
        "_connection",
        "_currentness",
        "_delegation",
        "_delegations",
        "_frozen",
        "_job",
        "_last_move",
        "_run",
        "_runtime",
        "_thread_id",
        "_transactions",
    )

    def __init__(
        self,
        *,
        _guard: object,
        connection: Any,
        transactions: SQLiteUnitOfWork,
        job: Job,
        run: Run,
        delegation: SequentialRunDelegation,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        currentness: SequentialAgentSessionCurrentness,
    ) -> None:
        if _guard is not _SESSION_PREDICATE_GUARD:
            raise TypeError("initialized sequential agent session predicate is not mintable.")
        self._thread_id = get_ident()
        self._connection = connection
        self._transactions = transactions
        self._runtime = SQLiteRuntimeStore(connection)
        self._delegations = SQLiteSequentialRunDelegationStore(
            connection,
            transactions=transactions,
        )
        self._job = job
        self._run = run
        self._delegation = delegation
        self._binding = binding
        self._authority_scope = authority_scope
        self._currentness = currentness
        self._last_move = None
        self._active_callback: tuple[SequentialMoveRole, int] | None = None
        self._frozen = False
        self._require_canonical_session_readback()
        prefix = self._delegations.get_move_prefix(self._run.id)
        if (
            prefix is None
            or prefix.delegation_id != self._delegation.delegation_id
            or prefix.move_count != 0
            or prefix.last_move_id is not None
            or prefix.last_move_state is not None
        ):
            raise RuntimeError("initialized sequential agent session no longer has zero Moves.")

    def require_callback_admission_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        role: SequentialMoveRole,
        callback_ordinal: int,
    ) -> int:
        self._require_thread()
        self._transactions.require_active_for_connection(
            scope,
            connection=self._connection,
        )
        if (
            self._frozen
            or self._active_callback is not None
            or not isinstance(role, SequentialMoveRole)
            or type(callback_ordinal) is not int
            or callback_ordinal < 1
        ):
            raise RuntimeError("sequential agent callback admission is unavailable.")
        self._require_canonical_session_readback()
        delegation = self._required_live_delegation()
        prefix = self._delegations.get_move_prefix(self._run.id)
        expected_ordinal = 1 if self._last_move is None else self._last_move.sequence + 1
        if (
            prefix is None
            or prefix.delegation_id != delegation.delegation_id
            or prefix.move_count != callback_ordinal - 1
            or callback_ordinal != expected_ordinal
        ):
            raise RuntimeError("sequential agent Move prefix is not admissible.")
        if self._last_move is None:
            if prefix.last_move_id is not None or prefix.last_move_state is not None:
                raise RuntimeError("sequential agent Move prefix is not admissible.")
        else:
            last_readback = self._runtime.get_move(self._last_move.id)
            if (
                prefix.last_move_id != self._last_move.id
                or prefix.last_move_state is not MoveState.COMPLETED
                or last_readback != self._last_move
                or last_readback.state is not MoveState.COMPLETED
            ):
                raise RuntimeError("sequential agent Move prefix is not admissible.")
        self._require_external_currentness(
            scope=scope,
            phase=SequentialAgentSessionCurrentnessPhase.ADMISSION,
            delegation=delegation,
            role=role,
            callback_ordinal=callback_ordinal,
            move_id=None,
        )
        self._delegation = delegation
        self._active_callback = (role, callback_ordinal)
        return (
            delegation.revision + 1
            if role is SequentialMoveRole.COMPUTER_EXECUTION
            else delegation.revision
        )

    def callback_delivery_is_current(
        self,
        *,
        role: SequentialMoveRole,
        callback_ordinal: int,
        move_id: str,
    ) -> bool:
        self._require_thread()
        if self._active_callback != (role, callback_ordinal) or self._frozen:
            return False
        with self._transactions.transaction() as scope:
            job = self._runtime.get_job(self._job.id)
            run = self._runtime.get_run(self._run.id)
            delegation = self._delegations.get(self._delegation.delegation_id)
            prefix = self._delegations.get_move_prefix(self._run.id)
            move = self._runtime.get_move(move_id)
            current = (
                job == self._job
                and run == self._run
                and delegation is not None
                and self._same_delegation_scope(delegation)
                and delegation.state
                in {
                    SequentialRunDelegationState.ACTIVE,
                    SequentialRunDelegationState.EXHAUSTED,
                    SequentialRunDelegationState.EXPIRED,
                }
                and prefix is not None
                and prefix.delegation_id == delegation.delegation_id
                and prefix.move_count == callback_ordinal
                and prefix.last_move_id == move_id
                and prefix.last_move_state in {MoveState.COMPLETED, MoveState.FAILED}
                and move is not None
                and move.run_id == self._run.id
                and move.sequence == callback_ordinal
                and move.move_type == role.move_type
                and move.state in {MoveState.COMPLETED, MoveState.FAILED}
            )
            if current:
                assert delegation is not None
                current = self._external_currentness(
                    scope=scope,
                    phase=SequentialAgentSessionCurrentnessPhase.DELIVERY,
                    delegation=delegation,
                    role=role,
                    callback_ordinal=callback_ordinal,
                    move_id=move_id,
                )
        self._active_callback = None
        if not current:
            self._frozen = True
            return False
        assert delegation is not None
        assert move is not None
        self._delegation = delegation
        self._last_move = move
        return True

    def frame_delivery_is_current(
        self,
        *,
        role: SequentialMoveRole,
        callback_ordinal: int,
    ) -> bool:
        """Linearize one terminal callback frame against cancellation/currentness."""

        self._require_thread()
        last_move = self._last_move
        if (
            self._frozen
            or self._active_callback is not None
            or not isinstance(role, SequentialMoveRole)
            or type(callback_ordinal) is not int
            or callback_ordinal < 1
            or last_move is None
            or last_move.sequence != callback_ordinal
            or last_move.move_type != role.move_type
            or last_move.state not in {MoveState.COMPLETED, MoveState.FAILED}
        ):
            self._frozen = True
            return False
        try:
            with self._transactions.transaction() as scope:
                job = self._runtime.get_job(self._job.id)
                run = self._runtime.get_run(self._run.id)
                delegation = self._delegations.get(self._delegation.delegation_id)
                prefix = self._delegations.get_move_prefix(self._run.id)
                move = self._runtime.get_move(last_move.id)
                current = (
                    job == self._job
                    and run == self._run
                    and delegation == self._delegation
                    and delegation.state
                    in {
                        SequentialRunDelegationState.ACTIVE,
                        SequentialRunDelegationState.EXHAUSTED,
                        SequentialRunDelegationState.EXPIRED,
                    }
                    and prefix is not None
                    and prefix.delegation_id == delegation.delegation_id
                    and prefix.move_count == callback_ordinal
                    and prefix.last_move_id == last_move.id
                    and prefix.last_move_state is last_move.state
                    and move == last_move
                )
                if current:
                    assert delegation is not None
                    current = self._external_currentness(
                        scope=scope,
                        phase=SequentialAgentSessionCurrentnessPhase.FRAME_DELIVERY,
                        delegation=delegation,
                        role=role,
                        callback_ordinal=callback_ordinal,
                        move_id=last_move.id,
                    )
        except Exception:
            self._frozen = True
            raise
        if not current:
            self._frozen = True
            return False
        return True

    def freeze(self) -> None:
        self._require_thread()
        self._frozen = True

    def __copy__(self) -> Any:
        raise TypeError("initialized sequential agent session predicate is noncopyable.")

    def __deepcopy__(self, memo: object) -> Any:
        del memo
        raise TypeError("initialized sequential agent session predicate is noncopyable.")

    def __reduce__(self) -> Any:
        raise TypeError("initialized sequential agent session predicate is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> Any:
        del protocol
        raise TypeError("initialized sequential agent session predicate is nonserializable.")

    def _require_canonical_session_readback(self) -> None:
        job = self._runtime.get_job(self._job.id)
        run = self._runtime.get_run(self._run.id)
        delegation = self._delegations.get(self._delegation.delegation_id)
        if (
            job != self._job
            or run != self._run
            or delegation is None
            or not self._same_delegation_scope(delegation)
        ):
            raise RuntimeError("initialized sequential agent session readback changed.")

    def _required_live_delegation(self) -> SequentialRunDelegation:
        delegation = self._delegations.get(self._delegation.delegation_id)
        if (
            delegation is None
            or not self._same_delegation_scope(delegation)
            or delegation.state
            not in {
                SequentialRunDelegationState.ACTIVE,
                SequentialRunDelegationState.EXHAUSTED,
                SequentialRunDelegationState.EXPIRED,
            }
        ):
            raise RuntimeError("sequential agent delegation is not live.")
        return delegation

    def _same_delegation_scope(self, current: SequentialRunDelegation) -> bool:
        return (
            current.scope == self._delegation.scope
            and current.delegation_scope_digest == self._delegation.delegation_scope_digest
        )

    def _require_external_currentness(
        self,
        *,
        scope: TransactionScope,
        phase: SequentialAgentSessionCurrentnessPhase,
        delegation: SequentialRunDelegation,
        role: SequentialMoveRole,
        callback_ordinal: int,
        move_id: str | None,
    ) -> None:
        if not self._external_currentness(
            scope=scope,
            phase=phase,
            delegation=delegation,
            role=role,
            callback_ordinal=callback_ordinal,
            move_id=move_id,
        ):
            raise RuntimeError("sequential agent binding or authority is no longer current.")

    def _external_currentness(
        self,
        *,
        scope: TransactionScope,
        phase: SequentialAgentSessionCurrentnessPhase,
        delegation: SequentialRunDelegation,
        role: SequentialMoveRole,
        callback_ordinal: int,
        move_id: str | None,
    ) -> bool:
        current = self._currentness.session_is_current_in_current_transaction(
            scope=scope,
            phase=phase,
            job=self._job,
            run=self._run,
            delegation=delegation,
            binding=self._binding,
            authority_scope=self._authority_scope,
            role=role,
            callback_ordinal=callback_ordinal,
            move_id=move_id,
        )
        if type(current) is not bool:
            raise RuntimeError("sequential agent currentness result is invalid.")
        return current

    def _require_thread(self) -> None:
        if get_ident() != self._thread_id:
            raise RuntimeError("sequential agent session predicate belongs to another thread.")


class InitializedSequentialAgentSessionCustody:
    """One-use handoff from committed initialization to the live coordinator."""

    __slots__ = "_authority_scope _binding _claimed _delegation _job _run _thread_id".split()  # noqa: SIM905

    def __init__(
        self,
        *,
        _guard: object,
        job: Job,
        run: Run,
        delegation: SequentialRunDelegation,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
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

    def claim_for_worker_launch(self) -> InitializedSequentialAgentSessionClaim:
        self._require_thread()
        if self._claimed:
            raise RuntimeError("initialized sequential agent session was already claimed.")
        self._claimed = True
        return InitializedSequentialAgentSessionClaim(
            _guard=_SESSION_CLAIM_GUARD,
            job=self._job,
            run=self._run,
            delegation=self._delegation,
            binding=self._binding,
            authority_scope=self._authority_scope,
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
        from . import response_construction_worker_launch_handoff as handoff

        handoff._deposit_response_construction_worker_launch_claim_from_session(
            self, destination=destination
        )

    def _acknowledge_response_construction_worker_launch(self, *, destination: object) -> None:
        from . import response_construction_worker_launch_handoff as handoff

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
) -> SequentialAgentSessionInitializationResult:
    """Initialize either the explicit fixture seam or the production launch fence."""

    job: Job | None = None
    run: Run | None = None
    delegation: SequentialRunDelegation | None = None
    consumed_challenge: SequentialRunSupervisedChallenge | None = None
    invalidated_challenge: SequentialRunSupervisedChallenge | None = None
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
            initiator.actor_id != SEQUENTIAL_RUN_ACTOR_ID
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

        with closing(connect_existing_database(database_path(app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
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
            challenge_store = SQLiteSequentialRunChallengeStore(
                connection,
                transactions=transactions,
            )
            with transactions.transaction() as transaction_scope:
                effective_seed = delegation_scope_seed
                durable_challenge = None
                if approved_challenge is not None:
                    if prepare_result is None:
                        raise ValueError("challenge launch material disappeared.")
                    transaction_now = _transaction_utc_timestamp(connection)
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
                        invalidated_challenge = (
                            _invalidate_if_consumption_seal_changed_in_current_transaction(
                                connection=connection,
                                transactions=transactions,
                                scope=transaction_scope,
                                challenge_store=challenge_store,
                                challenge=durable_challenge,
                                settings=sealed_worker_settings,
                                authority=sealed_authority,
                                transitioned_at=transaction_now,
                            )
                        )
                if expired_after_lock:
                    transactions.require_active_for_connection(
                        transaction_scope,
                        connection=connection,
                    )
                elif invalidated_challenge is None:
                    scope = effective_seed.materialize(
                        delegation_id=delegation_id,
                        job_id=job_id,
                        run_id=run_id,
                    )
                    delegation = new_active_sequential_run_delegation(scope)
                    job_payload = sequential_agent_run_job_metadata(
                        invocation_id=scope.invocation_id,
                        initiator=initiator,
                        binding=binding,
                        authority_scope=authority_scope,
                        delegation_id=delegation_id,
                        delegation_scope_digest=scope.digest,
                        plan_commitment=scope.payload["plan_commitment"],
                    )
                    job = runtime.create_job_in_current_transaction(
                        scope=transaction_scope,
                        job_type=SEQUENTIAL_AGENT_RUN_JOB_TYPE,
                        payload=job_payload,
                        actor_id=initiator.actor_id,
                    )
                    job = runtime.transition_job_in_current_transaction(
                        scope=transaction_scope,
                        job_id=job.id,
                        state=JobState.RUNNING,
                        actor_id=initiator.actor_id,
                    )
                    run = runtime.create_run_in_current_transaction(
                        scope=transaction_scope,
                        job_id=job.id,
                        actor_id=binding.payload["agent_provider_plugin_id"],
                    )
                    run = runtime.transition_run_in_current_transaction(
                        scope=transaction_scope,
                        run_id=run.id,
                        state=RunState.RUNNING,
                        actor_id=binding.payload["agent_provider_plugin_id"],
                    )
                    delegation = delegation_store.create(
                        scope=transaction_scope,
                        delegation=delegation,
                    )
                    if approved_challenge is not None:
                        assert prepare_result is not None
                        assert durable_challenge is not None
                        consumed_challenge = consume_sequential_run_challenge(
                            durable_challenge,
                            prepare_result=prepare_result,
                            job_id=job.id,
                            run_id=run.id,
                            delegation_id=delegation.delegation_id,
                            transitioned_at=effective_seed.consumed_at,
                        )
                        persisted_challenge = challenge_store.compare_and_set(
                            scope=transaction_scope,
                            expected=durable_challenge,
                            replacement=consumed_challenge,
                        )
                        if persisted_challenge != consumed_challenge:
                            raise ValueError("consumed challenge write is inexact.")
            committed = True
    except TransactionOutcomeUnknownError:
        return SequentialAgentSessionInitializationResult(
            state="outcome_unknown",
            reason=SEQUENTIAL_SESSION_INITIALIZATION_OUTCOME_UNKNOWN_REASON,
            custody=None,
            consumed_challenge=None,
        )
    except Exception:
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
        try:
            durable_invalidated = _strict_sequential_run_challenge_readback(
                app_home=app_home,
                expected=invalidated_challenge,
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
    try:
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
        if consumed_challenge is not None:
            durable_consumed = _strict_sequential_run_challenge_readback(
                app_home=app_home,
                expected=consumed_challenge,
            )
    except Exception:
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
            job=readback[0],
            run=readback[1],
            delegation=readback[2],
            binding=binding,
            authority_scope=authority_scope,
        ),
        consumed_challenge=durable_consumed,
    )
