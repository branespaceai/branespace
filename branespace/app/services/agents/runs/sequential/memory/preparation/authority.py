"""Exact authority-grant adapter for one admitted sequential Memory pair."""

from __future__ import annotations

from contextlib import closing, contextmanager
from pathlib import Path

from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.app.services.extensions.runtime.mounted.observations import (
    observe_runtime_publications,
)
from branespace.app.services.governance.permissions.storage import (
    initial_runtime_authority_snapshot,
    runtime_authority_snapshot,
    runtime_authority_transaction,
)
from branespace.app.services.memory.operation_authority.authority_commands import (
    AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON,
    MemoryOperationAuthorityOutcomeUnknown,
    _ActiveMemoryGrantPair,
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
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

__all__: tuple[str, ...] = ()


@contextmanager
def current_pair_snapshot(home, runtime, recall_plan, observe_plan):
    """Leave the snapshot before a missing grant is created or reactivated."""
    if (
        type(recall_plan) is PreparedMemoryRecallPlan
        and type(observe_plan) is PreparedMemoryObservePlan
        and len(recall_plan.participants) == len(observe_plan.participants) == 1
    ):
        with initial_runtime_authority_snapshot(
            home=home,
            runtime_loading_result=runtime,
            storage_provider=runtime._publication_metadata.storage_provider,
        ) as session:
            if session is not None:
                active_pair = _ActiveMemoryGrantPair(
                    session, recall_plan.participants[0], observe_plan.participants[0]
                )
                with closing(active_pair) as pair:
                    if pair.active():
                        yield pair
                        return
    yield None


@contextmanager
def _pair_writer(*, home, runtime, provider, session, scope, confirm_active):
    if session is None:
        if scope is not None:
            raise ValueError("Memory pair writer is incomplete.")
        with runtime_authority_transaction(
            home=home, runtime_loading_result=runtime, storage_provider=provider
        ) as current:
            yield current
    else:
        if scope is None and not confirm_active:
            raise ValueError("Memory pair writer is incomplete.")
        with runtime_authority_snapshot(
            home=home,
            runtime_loading_result=runtime,
            storage_provider=provider,
            storage_session=session,
            transaction_scope=scope,
        ) as current:
            yield current, scope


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
    _storage_session=None,
    _transaction_scope=None,
    _existing_pair=None,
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
        # The pair is one host-owned authority operation. Both grants and the
        # execution identity use the same fresh writer; no result escapes before
        # its acknowledged commit, and a failed second grant rolls back both.
        try:
            with _pair_writer(
                home=home,
                runtime=runtime_snapshot,
                provider=storage_provider,
                session=_storage_session,
                scope=_transaction_scope,
                confirm_active=_existing_pair is not None,
            ) as (session, transaction):
                with observe_runtime_publications(
                    execution_identity._runtime_publications(),
                    storage_session=session,
                    transaction_scope=transaction,
                ) as observed:
                    execution_identity._revalidate_currentness(runtime_observation=observed)
                recall = _grant_prepared_memory_operation_authority(
                    storage_provider=storage_provider,
                    home=home,
                    prepared=recall_plan.participants[0],
                    command_origin=command_origin,
                    actor_id=actor_id,
                    runtime_snapshot=runtime_snapshot,
                    _storage_session=session,
                    _transaction_scope=transaction,
                    **({"_existing_pair": _existing_pair} if _existing_pair is not None else {}),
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
                    _storage_session=session,
                    _transaction_scope=transaction,
                    **({"_existing_pair": _existing_pair} if _existing_pair is not None else {}),
                )
                execution_identity._revalidate_pair_structure(
                    recall_plan=recall_plan,
                    observe_plan=observe_plan,
                )
        except TransactionOutcomeUnknownError as exc:
            raise MemoryOperationAuthorityOutcomeUnknown(
                AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON
            ) from exc
        return recall, observe
    except BaseException:
        if type(execution_identity) is _MemoryProfileCallerExecutionIdentity:
            execution_identity._revoke()
        raise
