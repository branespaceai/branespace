"""Exact authority-grant adapter for one admitted sequential Memory pair."""

from __future__ import annotations

from pathlib import Path

from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.app.services.memory.operation_authority.authority_commands import (
    _grant_prepared_memory_operation_authority,
)
from branespace.app.services.memory.operation_authority.caller_execution_identity import (
    _MemoryProfileCallerExecutionIdentity,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryOperationAuthorityCommandResult,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryObservePlan,
    PreparedMemoryRecallParticipant,
    PreparedMemoryRecallPlan,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider

__all__: tuple[str, ...] = ()


def _grant_sequential_memory_profile_pair_authority(
    *,
    storage_provider: ConversationStorageProvider,
    home: Path | None,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
    recall_plan: PreparedMemoryRecallPlan,
    observe_plan: PreparedMemoryObservePlan,
    command_origin: str | None,
    actor_id: str | None = None,
    runtime_snapshot: PluginRuntimeLoadingResult,
) -> tuple[
    MemoryOperationAuthorityCommandResult,
    MemoryOperationAuthorityCommandResult,
]:
    """Grant both already-derived ADR-121 participants under one ADR-123 proof."""

    try:
        if (
            type(execution_identity) is not _MemoryProfileCallerExecutionIdentity
            or type(recall_plan) is not PreparedMemoryRecallPlan
            or type(observe_plan) is not PreparedMemoryObservePlan
        ):
            raise TypeError("sequential Memory pair authority unavailable")
        execution_identity._revalidate_currentness()
        _, _, retained_recall, retained_observe = (
            execution_identity._sequential_evidence_structure()
        )
        if retained_recall is not recall_plan or retained_observe is not observe_plan:
            raise RuntimeError("sequential Memory pair authority unavailable")
        execution_identity._revalidate_pair_structure(
            recall_plan=recall_plan,
            observe_plan=observe_plan,
        )
        if (
            len(recall_plan.participants) != 1
            or len(observe_plan.participants) != 1
            or type(recall_plan.participants[0]) is not PreparedMemoryRecallParticipant
            or type(observe_plan.participants[0]) is not PreparedMemoryObserveParticipant
        ):
            raise RuntimeError("sequential Memory pair authority unavailable")
        recall = _grant_prepared_memory_operation_authority(
            storage_provider=storage_provider,
            home=home,
            prepared=recall_plan.participants[0],
            command_origin=command_origin,
            actor_id=actor_id,
            runtime_snapshot=runtime_snapshot,
        )
        execution_identity._revalidate_pair_structure(
            recall_plan=recall_plan,
            observe_plan=observe_plan,
        )
        observe = _grant_prepared_memory_operation_authority(
            storage_provider=storage_provider,
            home=home,
            prepared=observe_plan.participants[0],
            command_origin=command_origin,
            actor_id=actor_id,
            runtime_snapshot=runtime_snapshot,
        )
        execution_identity._revalidate_pair_structure(
            recall_plan=recall_plan,
            observe_plan=observe_plan,
        )
        return recall, observe
    except BaseException:
        if type(execution_identity) is _MemoryProfileCallerExecutionIdentity:
            execution_identity._revoke()
        raise
