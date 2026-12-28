"""Prepare the native projection updates, returning None for exact replays.

Opening and settlement validate their inputs before checking the live Job. A
terminal outcome instead checks for a replay before validating a new timestamp.
"""

from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperation,
    RelevanceHostProjectionOperationKind,
    RelevanceHostProjectionRankingDescriptor,
    RelevanceHostProjectionValidationError,
    validate_relevance_host_projection_coverage_state,
    validate_relevance_host_projection_lifecycle_state,
    validate_relevance_host_projection_operation_kind,
)
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)

from .projection_checks import (
    _digest,
    _positive_revision,
    _ranking_descriptor,
    _revision,
    _text,
    _timestamp,
    checkpoint_update,
    operation_to_open,
    provider_outcome_update,
)
from .projection_records import checkpoint_values, opening_values, provider_outcome_values


def verify_live_observation(
    current: RelevanceHostProjectionCoordinationRecord, observed_job
) -> bool:
    """Reject inactive coordination. A missing observation requires a native Job read."""
    if current.lifecycle_state is not RelevanceHostProjectionLifecycleState.ACTIVE:
        raise RelevanceHostProjectionValidationError(
            "only active relevance projection coordination can dispatch work."
        )
    if observed_job is None:
        return False
    from branespace.kernel.domain.relevance.host_projection_jobs import (
        require_projection_job_authorization,
    )

    require_projection_job_authorization(current.authorization, observed_job)
    return True


def opening(
    connection,
    current: RelevanceHostProjectionCoordinationRecord,
    require_live_active,
    *,
    expected_acquisition_generation: int,
    expected_checkpoint_revision: int,
    expected_target_revision: int,
    operation_id: str,
    operation_kind: RelevanceHostProjectionOperationKind,
    from_revision: int,
    through_revision: int,
    batch_digest: str | None,
    now: str,
) -> tuple[str | int | None, ...] | None:
    exact_acquisition = _positive_revision(
        "expected_acquisition_generation", expected_acquisition_generation
    )
    exact_checkpoint = _revision("expected_checkpoint_revision", expected_checkpoint_revision)
    exact_target = _revision("expected_target_revision", expected_target_revision)
    exact_kind = validate_relevance_host_projection_operation_kind(operation_kind)
    exact_now = _timestamp("now", now)
    exact_from = _revision("from_revision", from_revision)
    exact_through = _revision("through_revision", through_revision)
    exact_batch = None if batch_digest is None else _digest("batch_digest", batch_digest)
    require_live_active(connection, current)
    operation = operation_to_open(
        current,
        expected_acquisition_generation=exact_acquisition,
        expected_checkpoint_revision=exact_checkpoint,
        expected_target_revision=exact_target,
        operation_id=operation_id,
        operation_kind=exact_kind,
        from_revision=exact_from,
        through_revision=exact_through,
        batch_digest=exact_batch,
        now=exact_now,
    )
    if operation is None:
        return None
    return opening_values(
        current, operation, exact_now, exact_acquisition, exact_checkpoint, exact_target
    )


def checkpoint(
    connection,
    current: RelevanceHostProjectionCoordinationRecord,
    require_live_active,
    *,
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
    observed_job,
) -> tuple[str | int | None, ...] | None:
    exact_acquisition = _positive_revision(
        "expected_acquisition_generation", expected_acquisition_generation
    )
    exact_checkpoint = _revision("expected_checkpoint_revision", expected_checkpoint_revision)
    exact_target = _revision("expected_target_revision", expected_target_revision)
    exact_operation_id = _text("operation_id", operation_id)
    exact_kind = validate_relevance_host_projection_operation_kind(operation_kind)
    exact_batch = None if batch_digest is None else _digest("batch_digest", batch_digest)
    exact_indexed = _revision("indexed_through_revision", indexed_through_revision)
    exact_coverage = validate_relevance_host_projection_coverage_state(coverage)
    exact_descriptor = _ranking_descriptor(ranking_descriptor)
    exact_receipt = _digest("provider_receipt_digest", provider_receipt_digest)
    exact_now = _timestamp("now", now)
    require_live_active(connection, current, observed_job=observed_job)
    update = checkpoint_update(
        current,
        expected_acquisition_generation=exact_acquisition,
        expected_checkpoint_revision=exact_checkpoint,
        expected_target_revision=exact_target,
        operation_id=exact_operation_id,
        operation_kind=exact_kind,
        batch_digest=exact_batch,
        indexed_through_revision=exact_indexed,
        coverage=exact_coverage,
        ranking_descriptor=exact_descriptor,
        provider_receipt_digest=exact_receipt,
    )
    if update is None:
        return None
    operation, prospective, readiness = update
    return checkpoint_values(
        current,
        operation,
        prospective,
        readiness,
        exact_now,
        exact_acquisition,
        exact_checkpoint,
        exact_target,
    )


def provider_outcome(
    current: RelevanceHostProjectionCoordinationRecord,
    *,
    expected_lifecycle_state: RelevanceHostProjectionLifecycleState,
    expected_acquisition_generation: int,
    expected_checkpoint_revision: int,
    expected_target_revision: int,
    expected_inflight_operation: RelevanceHostProjectionOperation,
    terminal_provider_outcome: str,
    terminal_provider_outcome_digest: str,
    now: str,
) -> tuple[str | int | None, ...] | None:
    exact_lifecycle = validate_relevance_host_projection_lifecycle_state(expected_lifecycle_state)
    exact_acquisition = _revision(
        "expected_acquisition_generation", expected_acquisition_generation
    )
    exact_checkpoint = _revision("expected_checkpoint_revision", expected_checkpoint_revision)
    exact_target = _revision("expected_target_revision", expected_target_revision)
    operation = expected_inflight_operation
    update = provider_outcome_update(
        current,
        operation,
        exact_lifecycle,
        exact_acquisition,
        exact_checkpoint,
        exact_target,
        terminal_provider_outcome,
        terminal_provider_outcome_digest,
    )
    if update is None:
        return None
    target_lifecycle, outcome_digest = update
    exact_now = _timestamp("now", now)
    return provider_outcome_values(
        current,
        operation,
        target_lifecycle,
        terminal_provider_outcome,
        outcome_digest,
        exact_now,
        exact_acquisition,
        exact_checkpoint,
        exact_target,
    )
