"""Thread-affine callback admission/delivery on explicit worker storage phases."""

from __future__ import annotations

from contextlib import contextmanager
from threading import get_ident
from typing import Any

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.extensions.runtime import Job, MoveState, Run
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
    TransactionScopeError,
)

from .contracts import SequentialAgentSessionCurrentness, SequentialAgentSessionCurrentnessPhase

_SESSION_PREDICATE_GUARD = object()


class InitializedSequentialAgentSessionPredicate:
    """Transaction-serialized session fence for Memory/model Move admission/delivery."""

    __slots__ = (
        "_active_callback",
        "_authority_scope",
        "_binding",
        "_connection",
        "_storage",
        "_currentness",
        "_delegation",
        "_frozen",
        "_history",
        "_job",
        "_last_move",
        "_run",
        "_thread_id",
    )

    def __init__(
        self,
        *,
        _guard: object,
        connection: Any,
        transactions: ScopedTransactionManager,
        job: Job,
        run: Run,
        delegation: SequentialRunDelegation,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        currentness: SequentialAgentSessionCurrentness,
        expected_history: CoreHistoryAdmission | None = None,
        storage,
    ) -> None:
        if _guard is not _SESSION_PREDICATE_GUARD:
            raise TypeError("initialized sequential agent session predicate is not mintable.")
        self._thread_id = get_ident()
        self._connection = connection
        self._storage = storage
        if connection is not None or transactions is not None:
            raise TypeError("sequential session participants are invalid.")
        self._job = job
        self._run = run
        self._delegation = delegation
        self._binding = binding
        self._authority_scope = authority_scope
        self._currentness = currentness
        self._history = expected_history
        self._last_move = None
        self._active_callback: tuple[SequentialMoveRole, int] | None = None
        self._frozen = False
        with self._snapshot(initial=True) as (_, session, _):
            self._require_canonical_session_readback(session)
            prefix = session.sequential_delegations.get_move_prefix(self._run.id)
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
        storage_phase=None,
    ) -> int:
        self._require_thread()
        storage = self._phase_storage(storage_phase, scope)
        if type(self._storage) is not RunStorage:
            storage.history.require_current(self._history, scope=scope)
        if (
            self._frozen
            or self._active_callback is not None
            or not isinstance(role, SequentialMoveRole)
            or type(callback_ordinal) is not int
            or callback_ordinal < 1
        ):
            raise RuntimeError("sequential agent callback admission is unavailable.")
        self._require_canonical_session_readback(storage)
        delegation = self._required_live_delegation(storage)
        prefix = storage.sequential_delegations.get_move_prefix(self._run.id)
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
            last_readback = storage.runtime.get_move(self._last_move.id)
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
            storage_phase=storage_phase,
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
        storage_phase=None,
    ) -> bool:
        self._require_thread()
        if self._active_callback != (role, callback_ordinal) or self._frozen:
            return False
        with self._snapshot(storage_phase) as (scope, storage, storage_phase):
            self._require_history(storage)
            job = storage.runtime.get_job(self._job.id)
            run = storage.runtime.get_run(self._run.id)
            delegation = storage.sequential_delegations.get(self._delegation.delegation_id)
            prefix = storage.sequential_delegations.get_move_prefix(self._run.id)
            move = storage.runtime.get_move(move_id)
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
                    storage_phase=storage_phase,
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
        storage_phase=None,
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
            with self._snapshot(storage_phase) as (scope, storage, storage_phase):
                self._require_history(storage)
                job = storage.runtime.get_job(self._job.id)
                run = storage.runtime.get_run(self._run.id)
                delegation = storage.sequential_delegations.get(self._delegation.delegation_id)
                prefix = storage.sequential_delegations.get_move_prefix(self._run.id)
                move = storage.runtime.get_move(last_move.id)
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
                        storage_phase=storage_phase,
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

    def _require_history(self, storage) -> None:
        if type(self._storage) is not RunStorage:
            storage.history.require_current(self._history)

    def _require_canonical_session_readback(self, storage) -> None:
        self._require_history(storage)
        job = storage.runtime.get_job(self._job.id)
        run = storage.runtime.get_run(self._run.id)
        delegation = storage.sequential_delegations.get(self._delegation.delegation_id)
        if (
            job != self._job
            or run != self._run
            or delegation is None
            or not self._same_delegation_scope(delegation)
        ):
            raise RuntimeError("initialized sequential agent session readback changed.")

    def _required_live_delegation(self, storage) -> SequentialRunDelegation:
        delegation = storage.sequential_delegations.get(self._delegation.delegation_id)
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
        storage_phase=None,
    ) -> None:
        if not self._external_currentness(
            scope=scope,
            phase=phase,
            delegation=delegation,
            role=role,
            callback_ordinal=callback_ordinal,
            move_id=move_id,
            storage_phase=storage_phase,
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
        storage_phase=None,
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
            **({"storage_phase": storage_phase} if type(self._storage) is RunStorage else {}),
        )
        if type(current) is not bool:
            raise RuntimeError("sequential agent currentness result is invalid.")
        return current

    def _phase_storage(self, storage_phase, scope):
        if type(self._storage) is RunStorage:
            if not isinstance(scope, TransactionScope):
                raise TransactionScopeError("Sequential admission requires an active writer.")
            self._storage.require_phase(storage_phase, scope=scope)
            if self._storage.history != self._history:
                raise RuntimeError("Sequential predicate history changed.")
            return storage_phase.session
        if storage_phase is not None:
            raise TypeError("Legacy sequential predicate cannot accept a logical phase.")
        self._storage.require_participants(scope)
        return self._storage

    @contextmanager
    def _snapshot(self, storage_phase=None, *, initial=False):
        if type(self._storage) is RunStorage:
            if self._storage.history != self._history:
                raise RuntimeError("Sequential predicate history changed.")
            if storage_phase is not None:
                self._storage.require_phase(storage_phase)
                yield storage_phase.scope, storage_phase.session, storage_phase
            else:
                with self._storage.read("sequential.predicate") as phase:
                    yield phase.scope, phase.session, phase
        else:
            if storage_phase is not None:
                raise TypeError("Legacy sequential predicate cannot accept a logical phase.")
            if initial:
                with self._storage.read_snapshot():
                    yield None, self._storage, None
            else:
                with runtime_currentness_transaction(self._storage) as scope:
                    yield scope, self._storage, None

    def _require_thread(self) -> None:
        if get_ident() != self._thread_id:
            raise RuntimeError("sequential agent session predicate belongs to another thread.")
