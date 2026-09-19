from __future__ import annotations

from typing import TYPE_CHECKING

from branespace.app.services.memory.operation_authority.caller_evidence import (
    _build_caller_evidence,
    _transfer_construction_pair_for_finalization,
    _unavailable,
    _validate_execution_identity_final_plan,
    _validate_final_plan,
)
from branespace.app.services.memory.operation_authority.caller_execution_identity import (
    _MemoryProfileCallerExecutionIdentity,
    _mint_legacy_memory_profile_caller_execution_identity,
)
from branespace.app.services.memory.operation_authority.caller_owners import (
    _CONSTRUCTION_GUARD,
    _FINAL_SEAL_GUARD,
    _FinalizedMemoryObserveCallerSeal,
    _FinalizedMemoryRecallCallerSeal,
    _MemoryObserveProfileCallerConstructionClaim,
    _MemoryRecallProfileCallerConstructionClaim,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObservePlan,
    PreparedMemoryRecallPlan,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
    AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)

if TYPE_CHECKING:
    from branespace.app.services.agents.runs.memory_aware.bindings import (
        _AgentRunMemoryAwareOuterPrebinding,
    )
    from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
        _MemoryObservePrebindingSelection,
        _MemoryRecallPrebindingSelection,
    )

__all__: tuple[str, ...] = ()


def _begin_memory_recall_profile_caller_construction(
    *,
    outer_prebinding: _AgentRunMemoryAwareOuterPrebinding,
    selections: tuple[_MemoryRecallPrebindingSelection, ...],
) -> _MemoryRecallProfileCallerConstructionClaim:
    evidence = _build_caller_evidence(
        outer_prebinding=outer_prebinding,
        selections=selections,
        role=AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
        capability_name=MEMORY_RECALL_CAPABILITY_NAME,
    )
    return _MemoryRecallProfileCallerConstructionClaim(
        _guard=_CONSTRUCTION_GUARD,
        evidence=evidence,
    )


def _begin_memory_observe_profile_caller_construction(
    *,
    outer_prebinding: _AgentRunMemoryAwareOuterPrebinding,
    selections: tuple[_MemoryObservePrebindingSelection, ...],
) -> _MemoryObserveProfileCallerConstructionClaim:
    evidence = _build_caller_evidence(
        outer_prebinding=outer_prebinding,
        selections=selections,
        role=AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
        capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
    )
    return _MemoryObserveProfileCallerConstructionClaim(
        _guard=_CONSTRUCTION_GUARD,
        evidence=evidence,
    )


def _finalize_memory_profile_scoped_callers(
    *,
    recall_claim: _MemoryRecallProfileCallerConstructionClaim,
    observe_claim: _MemoryObserveProfileCallerConstructionClaim,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    recall_plan: PreparedMemoryRecallPlan,
    observe_plan: PreparedMemoryObservePlan,
) -> tuple[_FinalizedMemoryRecallCallerSeal, _FinalizedMemoryObserveCallerSeal]:
    """Finalize both Memory lanes against one exact outer state or revoke both."""
    recall_seal: _FinalizedMemoryRecallCallerSeal | None = None
    observe_seal: _FinalizedMemoryObserveCallerSeal | None = None
    try:
        outer_prebinding = _joint_outer_prebinding(
            recall_claim=recall_claim,
            observe_claim=observe_claim,
            recall_plan=recall_plan,
            observe_plan=observe_plan,
        )
        recall_seal = _finalize_memory_recall_profile_caller(
            claim=recall_claim,
            binding=binding,
            authority_scope=authority_scope,
            plan=recall_plan,
        )
        observe_seal = _finalize_memory_observe_profile_caller(
            claim=observe_claim,
            binding=binding,
            authority_scope=authority_scope,
            plan=observe_plan,
        )
        execution_identity = _mint_legacy_memory_profile_caller_execution_identity(
            outer_prebinding=outer_prebinding,
            binding=binding,
            authority_scope=authority_scope,
            recall_plan=recall_plan,
            observe_plan=observe_plan,
        )
        recall_seal._bind_execution_identity_for_joint_finalization(
            execution_identity=execution_identity,
            binding=binding,
            authority_scope=authority_scope,
            plan=recall_plan,
        )
        observe_seal._bind_execution_identity_for_joint_finalization(
            execution_identity=execution_identity,
            binding=binding,
            authority_scope=authority_scope,
            plan=observe_plan,
        )
        return recall_seal, observe_seal
    except BaseException:
        if type(recall_seal) is _FinalizedMemoryRecallCallerSeal:
            recall_seal._revoke()
        if type(observe_seal) is _FinalizedMemoryObserveCallerSeal:
            observe_seal._revoke()
        if type(recall_claim) is _MemoryRecallProfileCallerConstructionClaim:
            recall_claim._revoke()
        if type(observe_claim) is _MemoryObserveProfileCallerConstructionClaim:
            observe_claim._revoke()
        raise


def _finalize_sequential_memory_profile_scoped_callers(
    *,
    recall_claim: _MemoryRecallProfileCallerConstructionClaim,
    observe_claim: _MemoryObserveProfileCallerConstructionClaim,
    recall_plan: PreparedMemoryRecallPlan,
    observe_plan: PreparedMemoryObservePlan,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
) -> tuple[_FinalizedMemoryRecallCallerSeal, _FinalizedMemoryObserveCallerSeal]:
    """Finalize both Memory lanes for one exact sequential execution identity."""
    try:
        from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
            _AgentRunSequentialMemoryOuterPrebinding,
        )

        if type(execution_identity) is not _MemoryProfileCallerExecutionIdentity:
            raise _unavailable()
        _, _, identity_recall_plan, identity_observe_plan = (
            execution_identity._sequential_evidence()
        )
        if identity_recall_plan is not recall_plan or identity_observe_plan is not observe_plan:
            raise _unavailable()
        outer_prebinding = _joint_outer_prebinding(
            recall_claim=recall_claim,
            observe_claim=observe_claim,
            recall_plan=recall_plan,
            observe_plan=observe_plan,
        )
        if type(outer_prebinding) is not _AgentRunSequentialMemoryOuterPrebinding:
            raise _unavailable()
        return _finalize_profile_scoped_callers(
            recall_claim=recall_claim,
            observe_claim=observe_claim,
            recall_plan=recall_plan,
            observe_plan=observe_plan,
            execution_identity=execution_identity,
        )
    except BaseException as error:
        if type(recall_claim) is _MemoryRecallProfileCallerConstructionClaim:
            recall_claim._revoke()
        if type(observe_claim) is _MemoryObserveProfileCallerConstructionClaim:
            observe_claim._revoke()
        if isinstance(error, Exception):
            raise _unavailable() from None
        raise


def _joint_outer_prebinding(
    *,
    recall_claim: _MemoryRecallProfileCallerConstructionClaim,
    observe_claim: _MemoryObserveProfileCallerConstructionClaim,
    recall_plan: PreparedMemoryRecallPlan,
    observe_plan: PreparedMemoryObservePlan,
) -> object:
    if (
        type(recall_claim) is not _MemoryRecallProfileCallerConstructionClaim
        or type(observe_claim) is not _MemoryObserveProfileCallerConstructionClaim
    ):
        raise _unavailable()
    outer_prebinding = recall_claim._outer_prebinding_for_joint_finalization(plan=recall_plan)
    if outer_prebinding is not observe_claim._outer_prebinding_for_joint_finalization(
        plan=observe_plan
    ):
        raise _unavailable()
    return outer_prebinding


def _finalize_profile_scoped_callers(
    *,
    recall_claim: _MemoryRecallProfileCallerConstructionClaim,
    observe_claim: _MemoryObserveProfileCallerConstructionClaim,
    recall_plan: PreparedMemoryRecallPlan,
    observe_plan: PreparedMemoryObservePlan,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
) -> tuple[_FinalizedMemoryRecallCallerSeal, _FinalizedMemoryObserveCallerSeal]:
    recall_seal: _FinalizedMemoryRecallCallerSeal | None = None
    observe_seal: _FinalizedMemoryObserveCallerSeal | None = None
    try:
        if (
            type(recall_claim) is not _MemoryRecallProfileCallerConstructionClaim
            or type(observe_claim) is not _MemoryObserveProfileCallerConstructionClaim
            or type(execution_identity) is not _MemoryProfileCallerExecutionIdentity
        ):
            raise _unavailable()
        _joint_outer_prebinding(
            recall_claim=recall_claim,
            observe_claim=observe_claim,
            recall_plan=recall_plan,
            observe_plan=observe_plan,
        )
        execution_identity._revalidate_pair(
            recall_plan=recall_plan,
            observe_plan=observe_plan,
        )
        recall_seal = _finalize_memory_recall_profile_caller_for_execution_identity(
            claim=recall_claim,
            plan=recall_plan,
            execution_identity=execution_identity,
        )
        observe_seal = _finalize_memory_observe_profile_caller_for_execution_identity(
            claim=observe_claim,
            plan=observe_plan,
            execution_identity=execution_identity,
        )
        recall_seal._revalidate_execution_identity_and_seal_structure(
            execution_identity=execution_identity,
            plan=recall_plan,
        )
        observe_seal._revalidate_execution_identity_and_seal_structure(
            execution_identity=execution_identity,
            plan=observe_plan,
        )
        recall_evidence = recall_seal._evidence_for_construction_pair_transfer(
            execution_identity=execution_identity,
            plan=recall_plan,
        )
        observe_evidence = observe_seal._evidence_for_construction_pair_transfer(
            execution_identity=execution_identity,
            plan=observe_plan,
        )
        _transfer_construction_pair_for_finalization(
            recall_evidence=recall_evidence,
            observe_evidence=observe_evidence,
            execution_identity=execution_identity,
        )
        return recall_seal, observe_seal
    except BaseException:
        if type(recall_seal) is _FinalizedMemoryRecallCallerSeal:
            recall_seal._revoke()
        if type(observe_seal) is _FinalizedMemoryObserveCallerSeal:
            observe_seal._revoke()
        if type(recall_claim) is _MemoryRecallProfileCallerConstructionClaim:
            recall_claim._revoke()
        if type(observe_claim) is _MemoryObserveProfileCallerConstructionClaim:
            observe_claim._revoke()
        raise


def _finalize_memory_recall_profile_caller(
    *,
    claim: _MemoryRecallProfileCallerConstructionClaim,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    plan: PreparedMemoryRecallPlan,
) -> _FinalizedMemoryRecallCallerSeal:
    if type(claim) is not _MemoryRecallProfileCallerConstructionClaim:
        raise _unavailable()
    evidence = claim._take_for_finalization(plan=plan)
    seal: _FinalizedMemoryRecallCallerSeal | None = None
    try:
        _validate_final_plan(
            evidence=evidence,
            binding=binding,
            authority_scope=authority_scope,
            plan=plan,
        )
        seal = _FinalizedMemoryRecallCallerSeal(
            _guard=_FINAL_SEAL_GUARD,
            evidence=evidence,
            binding=binding,
            authority_scope=authority_scope,
            plan=plan,
        )
        claim._complete_finalization(evidence, seal)
        return seal
    except BaseException:
        if type(seal) is _FinalizedMemoryRecallCallerSeal:
            seal._revoke()
        claim._revoke()
        raise


def _finalize_memory_observe_profile_caller(
    *,
    claim: _MemoryObserveProfileCallerConstructionClaim,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    plan: PreparedMemoryObservePlan,
) -> _FinalizedMemoryObserveCallerSeal:
    if type(claim) is not _MemoryObserveProfileCallerConstructionClaim:
        raise _unavailable()
    evidence = claim._take_for_finalization(plan=plan)
    seal: _FinalizedMemoryObserveCallerSeal | None = None
    try:
        _validate_final_plan(
            evidence=evidence,
            binding=binding,
            authority_scope=authority_scope,
            plan=plan,
        )
        seal = _FinalizedMemoryObserveCallerSeal(
            _guard=_FINAL_SEAL_GUARD,
            evidence=evidence,
            binding=binding,
            authority_scope=authority_scope,
            plan=plan,
        )
        claim._complete_finalization(evidence, seal)
        return seal
    except BaseException:
        if type(seal) is _FinalizedMemoryObserveCallerSeal:
            seal._revoke()
        claim._revoke()
        raise


def _finalize_memory_recall_profile_caller_for_execution_identity(
    *,
    claim: _MemoryRecallProfileCallerConstructionClaim,
    plan: PreparedMemoryRecallPlan,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
) -> _FinalizedMemoryRecallCallerSeal:
    if type(claim) is not _MemoryRecallProfileCallerConstructionClaim:
        raise _unavailable()
    evidence = claim._take_for_finalization(plan=plan)
    seal: _FinalizedMemoryRecallCallerSeal | None = None
    try:
        _validate_execution_identity_final_plan(
            evidence=evidence,
            execution_identity=execution_identity,
            plan=plan,
        )
        seal = _FinalizedMemoryRecallCallerSeal(
            _guard=_FINAL_SEAL_GUARD,
            evidence=evidence,
            execution_identity=execution_identity,
            plan=plan,
        )
        claim._complete_finalization(evidence, seal)
        return seal
    except BaseException:
        if type(seal) is _FinalizedMemoryRecallCallerSeal:
            seal._revoke()
        claim._revoke()
        raise


def _finalize_memory_observe_profile_caller_for_execution_identity(
    *,
    claim: _MemoryObserveProfileCallerConstructionClaim,
    plan: PreparedMemoryObservePlan,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
) -> _FinalizedMemoryObserveCallerSeal:
    if type(claim) is not _MemoryObserveProfileCallerConstructionClaim:
        raise _unavailable()
    evidence = claim._take_for_finalization(plan=plan)
    seal: _FinalizedMemoryObserveCallerSeal | None = None
    try:
        _validate_execution_identity_final_plan(
            evidence=evidence,
            execution_identity=execution_identity,
            plan=plan,
        )
        seal = _FinalizedMemoryObserveCallerSeal(
            _guard=_FINAL_SEAL_GUARD,
            evidence=evidence,
            execution_identity=execution_identity,
            plan=plan,
        )
        claim._complete_finalization(evidence, seal)
        return seal
    except BaseException:
        if type(seal) is _FinalizedMemoryObserveCallerSeal:
            seal._revoke()
        claim._revoke()
        raise
