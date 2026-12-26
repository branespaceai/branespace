"""Common host projection value, replay and retirement checks for all five stores."""

import re

from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.relevance.host_projection_jobs import (
    MAX_RELEVANCE_HOST_PROJECTION_REVISION,
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionCheckpoint,
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionJobMetadata,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperation,
    RelevanceHostProjectionOperationKind,
    RelevanceHostProjectionPromotionMetadata,
    RelevanceHostProjectionRankingDescriptor,
    RelevanceHostProjectionReadinessState,
    RelevanceHostProjectionValidationError,
    validate_relevance_host_projection_lifecycle_state,
)
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)

ABANDONED = "kernel.relevance.projection.abandoned"
MAX_RELEVANCE_HOST_PROJECTION_RECOVERY_ITEMS = 256
SOURCE = "kernel.relevance.projection_maintenance"
_DIGEST_PATTERN = re.compile("^sha256:[0-9a-f]{64}$")


def _text(field_name: str, value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise RelevanceHostProjectionValidationError(
            f"{field_name} must be a non-empty unpadded string."
        )
    return value


def source_provider_values(
    source_authority_id: str,
    source_corpus_id: str,
    source_plugin_id: str,
    provider_id: str,
    provider_plugin_id: str,
) -> tuple[str, ...]:
    return (
        _text("source_authority_id", source_authority_id),
        _text("source_corpus_id", source_corpus_id),
        _text("source_plugin_id", source_plugin_id),
        _text("provider_id", provider_id),
        _text("provider_plugin_id", provider_plugin_id),
    )


def _digest(field_name: str, value: object) -> str:
    exact = _text(field_name, value)
    if _DIGEST_PATTERN.fullmatch(exact) is None:
        raise RelevanceHostProjectionValidationError(f"{field_name} is invalid.")
    return exact


def _timestamp(field_name: str, value: object) -> str:
    return _text(field_name, value)


def _revision(field_name: str, value: object) -> int:
    if type(value) is not int or value < 0 or value > MAX_RELEVANCE_HOST_PROJECTION_REVISION:
        raise RelevanceHostProjectionValidationError(
            f"{field_name} must be a nonnegative JSON-safe integer."
        )
    return value


def _positive_revision(field_name: str, value: object) -> int:
    exact = _revision(field_name, value)
    if exact == 0:
        raise RelevanceHostProjectionValidationError(f"{field_name} must be positive.")
    return exact


def _recovery_limit(value: object) -> int:
    if type(value) is not int or not 1 <= value <= MAX_RELEVANCE_HOST_PROJECTION_RECOVERY_ITEMS:
        raise RelevanceHostProjectionValidationError(
            "host relevance projection recovery limit is invalid."
        )
    return value


def _authorization(value: object) -> RelevanceHostProjectionJobAuthorization:
    if type(value) is not RelevanceHostProjectionJobAuthorization:
        raise RelevanceHostProjectionValidationError(
            "authorization must be a RelevanceHostProjectionJobAuthorization."
        )
    return value


def authorized_coordination(
    record: RelevanceHostProjectionCoordinationRecord | None, authorization_digest: str
) -> RelevanceHostProjectionCoordinationRecord:
    if record is None or record.authorization_digest != _digest(
        "authorization_digest", authorization_digest
    ):
        raise RelevanceHostProjectionValidationError(
            "host relevance projection coordination does not match its authorization."
        )
    return record


def require_live_projection_job(row) -> None:
    if (
        row is None
        or row["job_type"] != RELEVANCE_HOST_PROJECTION_JOB_TYPE
        or row["state"] not in {JobState.QUEUED.value, JobState.RUNNING.value}
    ):
        raise RelevanceHostProjectionValidationError(
            "host relevance projection authorization requires its exact nonterminal Job."
        )


def require_projection_job_metadata(
    authorization: RelevanceHostProjectionJobAuthorization,
    metadata: RelevanceHostProjectionJobMetadata,
) -> None:
    expected = RelevanceHostProjectionJobAuthorization.from_metadata(
        job_id=authorization.job_id, metadata=metadata
    )
    if expected.payload != authorization.payload:
        raise RelevanceHostProjectionValidationError(
            "host relevance projection Job metadata does not match authorization."
        )


def _ranking_descriptor(value: object) -> RelevanceHostProjectionRankingDescriptor:
    if type(value) is not RelevanceHostProjectionRankingDescriptor:
        raise RelevanceHostProjectionValidationError(
            "ranking_descriptor must be a RelevanceHostProjectionRankingDescriptor."
        )
    return value


def _same_operation_request(
    operation: RelevanceHostProjectionOperation,
    *,
    expected_checkpoint_revision: int,
    expected_target_revision: int,
    operation_id: str,
    operation_kind: RelevanceHostProjectionOperationKind,
    from_revision: int,
    through_revision: int,
    batch_digest: str | None,
) -> bool:
    return (
        operation.operation_id == operation_id
        and operation.opening_checkpoint_revision == expected_checkpoint_revision
        and (operation.opening_target_revision == expected_target_revision)
        and (operation.operation_kind is operation_kind)
        and (operation.from_revision == from_revision)
        and (operation.through_revision == through_revision)
        and (operation.batch_digest == batch_digest)
    )


def _same_settlement(
    current: RelevanceHostProjectionCoordinationRecord,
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
) -> bool:
    checkpoint = current.checkpoint
    return (
        checkpoint.settled_operation_id == operation_id
        and checkpoint.settled_operation_kind is operation_kind
        and (checkpoint.settled_batch_digest == batch_digest)
        and (checkpoint.indexed_through_revision == indexed_through_revision)
        and (checkpoint.coverage is coverage)
        and (checkpoint.provider_receipt_digest == provider_receipt_digest)
        and (current.acquisition_generation == expected_acquisition_generation)
        and (checkpoint.revision == expected_checkpoint_revision + 1)
        and (checkpoint.target_revision == expected_target_revision)
        and (current.ranking_descriptor == ranking_descriptor)
    )


def operation_to_open(
    current: RelevanceHostProjectionCoordinationRecord,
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
) -> RelevanceHostProjectionOperation | None:
    """Build the operation after the live Job check, or return None for an exact replay."""
    if current.inflight_operation is not None:
        if current.acquisition_generation != expected_acquisition_generation:
            raise RelevanceHostProjectionValidationError(
                "in-flight relevance operation belongs to a stale acquisition."
            )
        if _same_operation_request(
            current.inflight_operation,
            expected_checkpoint_revision=expected_checkpoint_revision,
            expected_target_revision=expected_target_revision,
            operation_id=operation_id,
            operation_kind=operation_kind,
            from_revision=from_revision,
            through_revision=through_revision,
            batch_digest=batch_digest,
        ):
            return None
        raise RelevanceHostProjectionValidationError(
            "another host relevance projection operation is already in flight."
        )

    base = current.base_generation
    if operation_kind is RelevanceHostProjectionOperationKind.SEED:
        if (
            base is None
            or current.checkpoint.revision != 0
            or current.checkpoint.indexed_through_revision != 0
            or from_revision != 0
            or through_revision != base.indexed_through_revision
            or batch_digest is not None
        ):
            raise RelevanceHostProjectionValidationError(
                "seed operation does not match the selected promoted base."
            )
    elif base is not None and current.checkpoint.revision == 0:
        raise RelevanceHostProjectionValidationError(
            "successor relevance projection must seed its promoted base first."
        )

    return RelevanceHostProjectionOperation(
        operation_id=operation_id,
        operation_kind=operation_kind,
        opening_acquisition_generation=expected_acquisition_generation,
        opening_checkpoint_revision=expected_checkpoint_revision,
        opening_target_revision=expected_target_revision,
        target_generation_digest=current.target_generation_digest,
        base_generation_digest=None if base is None else base.digest,
        target_corpus_revision=current.checkpoint.target_corpus_revision,
        from_revision=from_revision,
        through_revision=through_revision,
        batch_digest=batch_digest,
        opened_at=now,
    )


def checkpoint_update(
    current: RelevanceHostProjectionCoordinationRecord,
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
) -> (
    tuple[
        RelevanceHostProjectionOperation,
        RelevanceHostProjectionCheckpoint,
        RelevanceHostProjectionReadinessState,
    ]
    | None
):
    """Prepare the fenced checkpoint write, or return None for an exact settlement replay."""
    if ranking_descriptor != current.ranking_descriptor:
        raise RelevanceHostProjectionValidationError(
            "provider ranking descriptor does not match the target generation."
        )

    operation = current.inflight_operation
    if operation is None:
        if _same_settlement(
            current,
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
        ):
            return None
        raise RelevanceHostProjectionValidationError(
            "host relevance projection operation is not in flight."
        )
    if (
        operation.operation_id != operation_id
        or operation.operation_kind is not operation_kind
        or operation.batch_digest != batch_digest
    ):
        raise RelevanceHostProjectionValidationError(
            "host relevance projection receipt does not match the in-flight operation."
        )
    if operation.operation_kind is RelevanceHostProjectionOperationKind.SEED:
        base = current.base_generation
        if (
            base is None
            or indexed_through_revision != base.indexed_through_revision
            or indexed_through_revision != operation.through_revision
        ):
            raise RelevanceHostProjectionValidationError(
                "seed receipt does not match the selected promoted base."
            )
    elif operation.operation_kind is RelevanceHostProjectionOperationKind.APPLY:
        if indexed_through_revision != operation.through_revision:
            raise RelevanceHostProjectionValidationError(
                "apply receipt must settle the entire sealed batch."
            )
    elif indexed_through_revision != current.checkpoint.indexed_through_revision:
        raise RelevanceHostProjectionValidationError(
            "finalize receipt must preserve its sealed indexed-through watermark."
        )
    expected_coverage = (
        RelevanceHostProjectionCoverageState.PARTIAL
        if operation_kind is RelevanceHostProjectionOperationKind.FINALIZE
        and coverage is RelevanceHostProjectionCoverageState.PARTIAL
        else (
            RelevanceHostProjectionCoverageState.COMPLETE
            if indexed_through_revision == current.checkpoint.target_corpus_revision
            else RelevanceHostProjectionCoverageState.LAGGING
        )
    )
    if coverage is not expected_coverage:
        raise RelevanceHostProjectionValidationError(
            "projection operation coverage does not match its settled watermark."
        )

    prospective = RelevanceHostProjectionCheckpoint(
        revision=expected_checkpoint_revision + 1,
        target_revision=expected_target_revision,
        target_corpus_revision=current.checkpoint.target_corpus_revision,
        indexed_through_revision=indexed_through_revision,
        coverage=coverage,
        settled_operation_id=operation.operation_id,
        settled_operation_kind=operation.operation_kind,
        settled_batch_digest=operation.batch_digest,
        provider_receipt_digest=provider_receipt_digest,
    )
    readiness = (
        RelevanceHostProjectionReadinessState.DEGRADED
        if coverage is RelevanceHostProjectionCoverageState.PARTIAL
        else RelevanceHostProjectionReadinessState.INDEXING
    )
    return operation, prospective, readiness


def provider_outcome_update(
    current: RelevanceHostProjectionCoordinationRecord,
    operation: RelevanceHostProjectionOperation,
    lifecycle: RelevanceHostProjectionLifecycleState,
    acquisition: int,
    checkpoint: int,
    target: int,
    terminal_provider_outcome: str,
    terminal_provider_outcome_digest: str,
) -> tuple[RelevanceHostProjectionLifecycleState, str] | None:
    """Return no update for an exact replay, before checking a new write timestamp."""
    if (
        lifecycle is not RelevanceHostProjectionLifecycleState.ACTIVE
        or type(operation) is not RelevanceHostProjectionOperation
        or current.inflight_operation != operation
        or terminal_provider_outcome not in {"not_committed", "outcome_unknown"}
    ):
        raise RelevanceHostProjectionValidationError(
            "terminal provider outcome does not match the in-flight operation."
        )
    outcome_digest = _digest("terminal_provider_outcome_digest", terminal_provider_outcome_digest)
    target_lifecycle = (
        RelevanceHostProjectionLifecycleState.INVALIDATED
        if terminal_provider_outcome == "not_committed"
        else RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN
    )
    if current.lifecycle_state is target_lifecycle:
        if (
            current.acquisition_generation == acquisition
            and current.checkpoint.revision == checkpoint
            and current.checkpoint.target_revision == target
            and current.terminal_provider_outcome == terminal_provider_outcome
            and current.terminal_provider_outcome_digest == outcome_digest
        ):
            return None
        raise RelevanceHostProjectionValidationError(
            "terminal provider outcome lost its exact fence."
        )
    return target_lifecycle, outcome_digest


def acquisition_fence(
    expected_lifecycle_state: RelevanceHostProjectionLifecycleState,
    expected_acquisition_generation: int,
) -> tuple[RelevanceHostProjectionLifecycleState, int]:
    exact_state = validate_relevance_host_projection_lifecycle_state(expected_lifecycle_state)
    if exact_state not in {
        RelevanceHostProjectionLifecycleState.ACTIVE,
        RelevanceHostProjectionLifecycleState.PROMOTION_RESERVED,
    }:
        raise RelevanceHostProjectionValidationError(
            "only active or promotion-reserved coordination can be acquired."
        )
    exact_generation = _revision("expected_acquisition_generation", expected_acquisition_generation)
    if exact_generation == MAX_RELEVANCE_HOST_PROJECTION_REVISION:
        raise RelevanceHostProjectionValidationError(
            "host relevance projection acquisition generation is exhausted."
        )
    return exact_state, exact_generation


def acquisition_values(
    now: str,
    job_id: str,
    authorization_digest: str,
    state: RelevanceHostProjectionLifecycleState,
    generation: int,
) -> tuple[str | int, ...]:
    return (
        now,
        now,
        _text("job_id", job_id),
        _digest("authorization_digest", authorization_digest),
        state.value,
        generation,
        RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    )


def is_target_replay(
    current: RelevanceHostProjectionCoordinationRecord,
    target_fence: int,
    target: int,
) -> bool:
    if target < current.checkpoint.target_corpus_revision:
        raise RelevanceHostProjectionValidationError(
            "host relevance projection target revision cannot move backwards."
        )
    if target == current.checkpoint.target_corpus_revision:
        if current.checkpoint.target_revision in {target_fence, target_fence + 1}:
            return True
        raise RelevanceHostProjectionValidationError(
            "host relevance projection target replay lost its exact fence."
        )
    if target_fence == MAX_RELEVANCE_HOST_PROJECTION_REVISION:
        raise RelevanceHostProjectionValidationError(
            "host relevance projection target revision is exhausted."
        )
    return False


def target_growth_state(
    current: RelevanceHostProjectionCoordinationRecord,
) -> tuple[RelevanceHostProjectionCoverageState, RelevanceHostProjectionReadinessState]:
    coverage = (
        RelevanceHostProjectionCoverageState.PARTIAL
        if current.checkpoint.coverage is RelevanceHostProjectionCoverageState.PARTIAL
        else RelevanceHostProjectionCoverageState.LAGGING
    )
    readiness = (
        RelevanceHostProjectionReadinessState.DEGRADED
        if coverage is RelevanceHostProjectionCoverageState.PARTIAL
        else RelevanceHostProjectionReadinessState.INDEXING
    )
    return coverage, readiness


def settled_finalization(
    current: RelevanceHostProjectionCoordinationRecord,
) -> RelevanceHostProjectionCheckpoint:
    checkpoint = current.checkpoint
    if (
        checkpoint.coverage is not RelevanceHostProjectionCoverageState.COMPLETE
        or checkpoint.settled_operation_kind is not RelevanceHostProjectionOperationKind.FINALIZE
        or checkpoint.provider_receipt_digest is None
        or (current.inflight_operation is not None)
    ):
        raise RelevanceHostProjectionValidationError(
            "host relevance projection promotion requires a settled finalization."
        )
    return checkpoint


def promotion_fences_match(
    record: RelevanceHostProjectionCoordinationRecord,
    *,
    acquisition: int,
    checkpoint: int,
    target: int,
) -> bool:
    promotion = record.promotion
    return (
        record.acquisition_generation == acquisition
        and record.checkpoint.revision == checkpoint
        and (record.checkpoint.target_revision == target)
        and (promotion is not None)
        and (
            promotion
            == RelevanceHostProjectionPromotionMetadata(
                target_generation_digest=record.target_generation_digest,
                ranking_descriptor_digest=record.ranking_descriptor.digest,
                checkpoint_digest=record.checkpoint.digest,
                corpus_revision=record.checkpoint.target_corpus_revision,
                reserved_at=promotion.reserved_at,
                promoted_at=promotion.promoted_at,
            )
        )
    )


def is_invalidation_replay(
    current: RelevanceHostProjectionCoordinationRecord,
    acquisition: int,
    checkpoint: int,
    target: int,
) -> bool:
    if current.lifecycle_state is RelevanceHostProjectionLifecycleState.INVALIDATED:
        if (
            current.acquisition_generation == acquisition
            and current.checkpoint.revision == checkpoint
            and (current.checkpoint.target_revision == target)
        ):
            return True
        raise RelevanceHostProjectionValidationError(
            "invalidated relevance projection does not match the expected fence."
        )
    if current.inflight_operation is not None:
        raise RelevanceHostProjectionValidationError(
            "in-flight relevance projection requires an exact recovery outcome."
        )
    return False


def is_reservation_replay(
    current: RelevanceHostProjectionCoordinationRecord,
    acquisition: int,
    checkpoint: int,
    target: int,
) -> bool:
    if current.lifecycle_state is RelevanceHostProjectionLifecycleState.PROMOTION_RESERVED:
        if promotion_fences_match(
            current,
            acquisition=acquisition,
            checkpoint=checkpoint,
            target=target,
        ):
            return True
        raise RelevanceHostProjectionValidationError(
            "reserved relevance projection does not match the expected fence."
        )
    return False


def is_promotion_replay(
    current: RelevanceHostProjectionCoordinationRecord,
    acquisition: int,
    checkpoint: int,
    target: int,
) -> bool:
    if current.lifecycle_state is RelevanceHostProjectionLifecycleState.PROMOTED:
        if promotion_fences_match(
            current,
            acquisition=acquisition,
            checkpoint=checkpoint,
            target=target,
        ):
            return True
        raise RelevanceHostProjectionValidationError(
            "promoted relevance projection does not match the expected fence."
        )
    if current.lifecycle_state is not RelevanceHostProjectionLifecycleState.PROMOTION_RESERVED:
        raise RelevanceHostProjectionValidationError(
            "host relevance projection must reserve promotion first."
        )
    return False


def abandonment_from_rows(row, event, record, automatic_claim=None, promotion_proof=None):
    if row is None:
        if event is not None:
            raise ValueError("index retirement projection is unavailable")
        return None
    if (
        event is None
        or event.event_type != ABANDONED
        or event.source != SOURCE
        or (record.inflight_operation is None)
        or (event.payload["job_id"] != record.job_id)
        or (event.payload["authorization_digest"] != record.authorization_digest)
        or (event.payload["operation_digest"] != record.inflight_operation.digest)
        or (event.payload["target_generation_digest"] != record.target_generation_digest)
        or (
            tuple(
                event.payload[key]
                for key in (
                    "request_digest",
                    "provider_receipt_digest",
                    "provider_runtime_artifact_digest",
                )
            )
            != tuple(
                row[key]
                for key in (
                    "request_digest",
                    "provider_receipt_digest",
                    "provider_runtime_artifact_digest",
                )
            )
        )
    ):
        raise ValueError("index retirement proof is unavailable")
    from branespace.data_layer.common.relevance.commands.automatic_recovery import (
        validate_abandonment_claim,
    )

    validate_abandonment_claim(event, record, automatic_claim, promotion_proof)
    return event
