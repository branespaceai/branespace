"""Projection transitions behind each store's native writer boundary.

The concrete class supplies its operation module, integrity exception and
whether mutations take an explicit transaction manager. Keep that selection
separate from the store's overridable read helpers.
"""

from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperation,
    RelevanceHostProjectionOperationKind,
    RelevanceHostProjectionRankingDescriptor,
    RelevanceHostProjectionValidationError,
)
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)


def begin_operation(
    self,
    *,
    job_id: str,
    authorization_digest: str,
    expected_acquisition_generation: int,
    expected_checkpoint_revision: int,
    expected_target_revision: int,
    operation_id: str,
    operation_kind: RelevanceHostProjectionOperationKind,
    from_revision: int,
    through_revision: int,
    batch_digest: str | None,
    now: str,
) -> RelevanceHostProjectionCoordinationRecord:
    operations, integrity_error, pass_transactions = type(self)._projection_writer()
    try:
        return operations.begin_operation(
            self._connection,
            current=self._exact_record(job_id, authorization_digest),
            expected_acquisition_generation=expected_acquisition_generation,
            expected_checkpoint_revision=expected_checkpoint_revision,
            expected_target_revision=expected_target_revision,
            operation_id=operation_id,
            operation_kind=operation_kind,
            from_revision=from_revision,
            through_revision=through_revision,
            batch_digest=batch_digest,
            now=now,
            **({"transactions": self._transactions} if pass_transactions else {}),
        )
    except integrity_error as exc:
        raise RelevanceHostProjectionValidationError(
            "host relevance projection operation violated durable coordination."
        ) from exc


def advance_checkpoint(
    self,
    *,
    job_id: str,
    authorization_digest: str,
    expected_acquisition_generation: int,
    expected_checkpoint_revision: int,
    expected_target_revision: int,
    operation_id: str,
    operation_kind: RelevanceHostProjectionOperationKind,
    batch_digest: str | None,
    indexed_through_revision: int,
    coverage: RelevanceHostProjectionCoverageState,
    ranking_descriptor: RelevanceHostProjectionRankingDescriptor,
    provider_receipt_digest: str,
    now: str,
) -> RelevanceHostProjectionCoordinationRecord:
    operations, integrity_error, pass_transactions = type(self)._projection_writer()
    try:
        return operations.advance_checkpoint(
            self._connection,
            current=self._exact_record(job_id, authorization_digest),
            expected_acquisition_generation=expected_acquisition_generation,
            expected_checkpoint_revision=expected_checkpoint_revision,
            expected_target_revision=expected_target_revision,
            operation_id=operation_id,
            operation_kind=operation_kind,
            batch_digest=batch_digest,
            indexed_through_revision=indexed_through_revision,
            coverage=coverage,
            ranking_descriptor=ranking_descriptor,
            provider_receipt_digest=provider_receipt_digest,
            now=now,
            **({"transactions": self._transactions} if pass_transactions else {}),
        )
    except integrity_error as exc:
        raise RelevanceHostProjectionValidationError(
            "host relevance projection settlement violated durable coordination."
        ) from exc


def invalidate_after_terminal_provider_outcome(
    self,
    *,
    job_id: str,
    authorization_digest: str,
    expected_lifecycle_state: RelevanceHostProjectionLifecycleState,
    expected_acquisition_generation: int,
    expected_checkpoint_revision: int,
    expected_target_revision: int,
    expected_inflight_operation: RelevanceHostProjectionOperation,
    terminal_provider_outcome: str,
    terminal_provider_outcome_digest: str,
    now: str,
) -> RelevanceHostProjectionCoordinationRecord:
    operations, _, pass_transactions = type(self)._projection_writer()
    return operations.record_terminal_provider_recovery_outcome(
        self._connection,
        current=self._exact_record(job_id, authorization_digest),
        expected_lifecycle_state=expected_lifecycle_state,
        expected_acquisition_generation=expected_acquisition_generation,
        expected_checkpoint_revision=expected_checkpoint_revision,
        expected_target_revision=expected_target_revision,
        expected_inflight_operation=expected_inflight_operation,
        terminal_provider_outcome=terminal_provider_outcome,
        terminal_provider_outcome_digest=terminal_provider_outcome_digest,
        now=now,
        **({"transactions": self._transactions} if pass_transactions else {}),
    )


def freeze_after_unknown_provider_effect(
    self,
    *,
    job_id: str,
    authorization_digest: str,
    expected_lifecycle_state: RelevanceHostProjectionLifecycleState,
    expected_acquisition_generation: int,
    expected_checkpoint_revision: int,
    expected_target_revision: int,
    expected_inflight_operation: RelevanceHostProjectionOperation,
    terminal_provider_outcome_digest: str,
    now: str,
) -> RelevanceHostProjectionCoordinationRecord:
    operations, _, pass_transactions = type(self)._projection_writer()
    return operations.record_terminal_provider_recovery_outcome(
        self._connection,
        current=self._exact_record(job_id, authorization_digest),
        expected_lifecycle_state=expected_lifecycle_state,
        expected_acquisition_generation=expected_acquisition_generation,
        expected_checkpoint_revision=expected_checkpoint_revision,
        expected_target_revision=expected_target_revision,
        expected_inflight_operation=expected_inflight_operation,
        terminal_provider_outcome="outcome_unknown",
        terminal_provider_outcome_digest=terminal_provider_outcome_digest,
        now=now,
        **({"transactions": self._transactions} if pass_transactions else {}),
    )
