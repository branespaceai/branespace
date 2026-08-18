"""One-owner process-local replay claims for private construction custody.

This is a secondary in-process fence only. The operation sink's atomic claim is
the release authority, and durable sinks remain responsible for restart safety.
"""

from __future__ import annotations

from dataclasses import dataclass
from threading import Lock

from branespace.kernel.domain.construction_flows.executions import (
    ConstructionGenerationRef,
    InvokeSinkAction,
    approved_release_commitment,
    generation_commitment,
)
from branespace.kernel.domain.construction_flows.plans import SealedConstructionPlan
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionExecutionId,
    ConstructionOperationId,
    Sha256Digest,
)


@dataclass(frozen=True, slots=True, repr=False)
class _ConstructionExecutionClaimIdentity:
    plan_commitment: Sha256Digest
    execution_id: ConstructionExecutionId
    sink_binding_commitment: Sha256Digest
    destination_scope_commitment: Sha256Digest

    def __repr__(self) -> str:
        return "<construction execution claim identity>"


@dataclass(frozen=True, slots=True, repr=False)
class _ConstructionExecutionReplayKey:
    operation_id: ConstructionOperationId
    execution_id: ConstructionExecutionId

    def __repr__(self) -> str:
        return "<construction execution replay key>"


@dataclass(frozen=True, slots=True, repr=False)
class _ConstructionReleaseReplayKey:
    destination_scope_commitment: Sha256Digest
    release_commitment: Sha256Digest

    def __repr__(self) -> str:
        return "<construction release replay key>"


class _ConstructionFlowClaimRegistry:
    """One operation owner's one-use execution and secondary release claims."""

    __slots__ = (
        "_execution_identity",
        "_execution_key",
        "_lock",
        "_release_key",
    )

    def __init__(self) -> None:
        self._lock = Lock()
        self._execution_key: _ConstructionExecutionReplayKey | None = None
        self._execution_identity: _ConstructionExecutionClaimIdentity | None = None
        self._release_key: _ConstructionReleaseReplayKey | None = None

    def __repr__(self) -> str:
        return "<construction flow claim registry>"

    def claim_execution(
        self,
        *,
        plan: SealedConstructionPlan,
        execution_id: ConstructionExecutionId,
    ) -> bool:
        if (
            type(plan) is not SealedConstructionPlan
            or type(execution_id) is not ConstructionExecutionId
        ):
            return False
        identity = _ConstructionExecutionClaimIdentity(
            plan_commitment=plan.plan_commitment,
            execution_id=execution_id,
            sink_binding_commitment=plan.sink_binding_commitment,
            destination_scope_commitment=plan.sink.destination_scope_commitment,
        )
        replay_key = _ConstructionExecutionReplayKey(
            operation_id=plan.operation_id,
            execution_id=execution_id,
        )
        with self._lock:
            if self._execution_key is not None or self._execution_identity is not None:
                return False
            self._execution_key = replay_key
            self._execution_identity = identity
            return True

    def claim_release(
        self,
        *,
        plan: SealedConstructionPlan,
        action: InvokeSinkAction,
    ) -> bool:
        if (
            type(plan) is not SealedConstructionPlan
            or type(action) is not InvokeSinkAction
            or action.plan_commitment != plan.plan_commitment
            or action.sink_binding_commitment != plan.sink_binding_commitment
        ):
            return False
        generation = action.generation
        if type(generation) is not ConstructionGenerationRef:
            return False
        execution_identity = _ConstructionExecutionClaimIdentity(
            plan_commitment=plan.plan_commitment,
            execution_id=action.execution_id,
            sink_binding_commitment=plan.sink_binding_commitment,
            destination_scope_commitment=plan.sink.destination_scope_commitment,
        )
        execution_key = _ConstructionExecutionReplayKey(
            operation_id=plan.operation_id,
            execution_id=action.execution_id,
        )
        try:
            expected_generation = generation_commitment(
                execution_id=generation.execution_id,
                execution_commitment=generation.execution_commitment,
                ordinal=generation.ordinal,
                subject_contract=generation.subject_contract,
                subject_commitment=generation.subject_commitment,
                predecessor_commitment=generation.predecessor_commitment,
                producing_stage_commitment=generation.producing_stage_commitment,
            )
            expected_release = approved_release_commitment(
                execution_id=action.execution_id,
                plan_commitment=action.plan_commitment,
                execution_commitment=action.execution_commitment,
                generation_commitment=generation.generation_commitment,
                gate_result_commitment=action.gate_result_commitment,
                sink_binding_commitment=action.sink_binding_commitment,
            )
        except BaseException:
            return False
        if (
            generation.execution_id != action.execution_id
            or generation.execution_commitment != action.execution_commitment
            or generation.subject_contract != plan.subject_contract
            or generation.ordinal != len(plan.stages)
            or expected_generation != generation.generation_commitment
            or expected_release != action.release_commitment
        ):
            return False
        replay_key = _ConstructionReleaseReplayKey(
            destination_scope_commitment=plan.sink.destination_scope_commitment,
            release_commitment=action.release_commitment,
        )
        with self._lock:
            if (
                self._execution_key != execution_key
                or self._execution_identity != execution_identity
                or self._release_key is not None
            ):
                return False
            self._release_key = replay_key
            return True
