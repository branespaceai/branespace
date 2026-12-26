"""Canonical host projection rows for native adapters."""

from collections.abc import Callable
from typing import Any, Protocol

from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionCheckpoint,
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperation,
    RelevanceHostProjectionPromotionMetadata,
    RelevanceHostProjectionReadinessState,
    RelevanceHostProjectionValidationError,
)
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)

COLUMN_NAMES = (
    "job_id",
    "authorization_json",
    "authorization_digest",
    "operation_route_digest",
    "maintenance_route_digest",
    "source_authority_id",
    "source_corpus_id",
    "provider_id",
    "provider_plugin_id",
    "provider_runtime_artifact_digest",
    "embedding_target_digest",
    "embedding_binding_digest",
    "target_generation",
    "target_generation_digest",
    "lifecycle_state",
    "readiness_state",
    "acquisition_generation",
    "checkpoint_revision",
    "target_revision",
    "target_corpus_revision",
    "indexed_through_revision",
    "coverage_state",
    "settled_operation_id",
    "settled_operation_kind",
    "settled_batch_digest",
    "provider_receipt_digest",
    "terminal_provider_outcome",
    "terminal_provider_outcome_digest",
    "inflight_operation_id",
    "inflight_operation_kind",
    "inflight_opening_acquisition_generation",
    "inflight_opening_checkpoint_revision",
    "inflight_opening_target_revision",
    "inflight_target_generation_digest",
    "inflight_base_generation_digest",
    "inflight_target_corpus_revision",
    "inflight_from_revision",
    "inflight_through_revision",
    "inflight_batch_digest",
    "inflight_opened_at",
    "promotion_checkpoint_digest",
    "promotion_ranking_descriptor_digest",
    "promotion_corpus_revision",
    "created_at",
    "updated_at",
    "last_acquired_at",
    "promotion_reserved_at",
    "promoted_at",
    "invalidated_at",
)
COLUMNS = ",\n".join(COLUMN_NAMES)
QUALIFIED_COLUMNS = ",\n".join(f"coordination.{name} AS {name}" for name in COLUMN_NAMES)
JOB_COLUMNS = ("id", "job_type", "state", "payload_json", "created_at", "updated_at")


def operation_parameters(record):
    return {
        "operation_job": record.job_id,
        **{
            "operation_" + name: record.authorization.payload[name]
            for name in ("source_authority_id", "source_corpus_id", "source_plugin_id")
        },
    }


def operation_columns() -> list[str]:
    return [
        *("operation_durable." + name + " AS operation_durable_" + name for name in COLUMN_NAMES),
        *("operation_frozen." + name + " AS operation_frozen_" + name for name in COLUMN_NAMES),
        *("operation_job." + name + " AS operation_job_" + name for name in JOB_COLUMNS),
    ]


def single_operation_row(groups, role, names):
    rows = groups[role]
    if len(rows) != 1:
        raise ValueError("Projection operation facts are missing or ambiguous.")
    return {name: rows[0]["operation_" + role + "_" + name] for name in names}


def group_current_operation_rows(records):
    groups = {name: [] for name in ("durable", "frozen", "job", "grant", "abandoned")}
    for row in records:
        role = row["record_role"].removeprefix("operation_")
        if role not in groups:
            raise ValueError("Projection operation facts have an unexpected role.")
        groups[role].append(row)

    durable = single_operation_row(groups, "durable", COLUMN_NAMES)
    job = single_operation_row(groups, "job", JOB_COLUMNS)
    if len(groups["frozen"]) > 1:
        raise ValueError("Source has ambiguous durable relevance projection coordination.")
    frozen = single_operation_row(groups, "frozen", COLUMN_NAMES) if groups["frozen"] else None
    return groups, durable, job, frozen


def initial_coordination_values(
    authorization: RelevanceHostProjectionJobAuthorization,
    target_corpus_revision: int,
    now: str,
    *,
    encode_json: Callable[[dict[str, Any]], str],
) -> dict[str, Any]:
    payload = authorization.payload
    target_generation = authorization.target_generation
    coverage = (
        RelevanceHostProjectionCoverageState.COMPLETE
        if target_corpus_revision == 0
        else RelevanceHostProjectionCoverageState.LAGGING
    )
    return {
        "job_id": authorization.job_id,
        "authorization_json": encode_json(dict(payload)),
        "authorization_digest": authorization.digest,
        "operation_route_digest": payload["operation_route_digest"],
        "maintenance_route_digest": payload["maintenance_route_digest"],
        "source_authority_id": payload["source_authority_id"],
        "source_corpus_id": payload["source_corpus_id"],
        "provider_id": payload["provider_id"],
        "provider_plugin_id": payload["provider_plugin_id"],
        "provider_runtime_artifact_digest": payload["provider_runtime_artifact_digest"],
        "embedding_target_digest": payload["embedding_target_digest"],
        "embedding_binding_digest": payload["embedding_binding_digest"],
        "target_generation": target_generation.generation,
        "target_generation_digest": target_generation.digest,
        "lifecycle_state": RelevanceHostProjectionLifecycleState.ACTIVE.value,
        "readiness_state": RelevanceHostProjectionReadinessState.INDEXING.value,
        "acquisition_generation": 0,
        "checkpoint_revision": 0,
        "target_revision": 0,
        "target_corpus_revision": target_corpus_revision,
        "indexed_through_revision": 0,
        "coverage_state": coverage.value,
        "settled_operation_id": None,
        "settled_operation_kind": None,
        "settled_batch_digest": None,
        "provider_receipt_digest": None,
        "terminal_provider_outcome": None,
        "terminal_provider_outcome_digest": None,
        "inflight_operation_id": None,
        "inflight_operation_kind": None,
        "inflight_opening_acquisition_generation": None,
        "inflight_opening_checkpoint_revision": None,
        "inflight_opening_target_revision": None,
        "inflight_target_generation_digest": None,
        "inflight_base_generation_digest": None,
        "inflight_target_corpus_revision": None,
        "inflight_from_revision": None,
        "inflight_through_revision": None,
        "inflight_batch_digest": None,
        "inflight_opened_at": None,
        "promotion_checkpoint_digest": None,
        "promotion_ranking_descriptor_digest": None,
        "promotion_corpus_revision": None,
        "created_at": now,
        "updated_at": now,
        "last_acquired_at": None,
        "promotion_reserved_at": None,
        "promoted_at": None,
        "invalidated_at": None,
    }


def _inflight_values(operation: RelevanceHostProjectionOperation) -> tuple[str | int | None, ...]:
    return (
        operation.operation_id,
        operation.operation_kind.value,
        operation.opening_acquisition_generation,
        operation.opening_checkpoint_revision,
        operation.opening_target_revision,
        operation.target_generation_digest,
        operation.base_generation_digest,
        operation.target_corpus_revision,
        operation.from_revision,
        operation.through_revision,
        operation.batch_digest,
    )


def opening_values(
    current: RelevanceHostProjectionCoordinationRecord,
    operation: RelevanceHostProjectionOperation,
    now: str,
    acquisition: int,
    checkpoint: int,
    target: int,
) -> tuple[str | int | None, ...]:
    return (
        *_inflight_values(operation),
        operation.opened_at,
        now,
        current.job_id,
        current.authorization_digest,
        acquisition,
        checkpoint,
        target,
        RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    )


def checkpoint_values(
    current: RelevanceHostProjectionCoordinationRecord,
    operation: RelevanceHostProjectionOperation,
    prospective: RelevanceHostProjectionCheckpoint,
    readiness: RelevanceHostProjectionReadinessState,
    now: str,
    acquisition: int,
    checkpoint: int,
    target: int,
) -> tuple[str | int | None, ...]:
    return (
        prospective.revision,
        prospective.indexed_through_revision,
        prospective.coverage.value,
        prospective.settled_operation_id,
        prospective.settled_operation_kind.value,
        prospective.settled_batch_digest,
        prospective.provider_receipt_digest,
        readiness.value,
        now,
        current.job_id,
        current.authorization_digest,
        acquisition,
        checkpoint,
        target,
        operation.operation_id,
        operation.operation_kind.value,
        current.target_generation_digest,
        operation.base_generation_digest,
        operation.batch_digest,
        RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    )


def provider_outcome_values(
    current: RelevanceHostProjectionCoordinationRecord,
    operation: RelevanceHostProjectionOperation,
    target_lifecycle: RelevanceHostProjectionLifecycleState,
    terminal_provider_outcome: str,
    outcome_digest: str,
    now: str,
    acquisition: int,
    checkpoint: int,
    target: int,
) -> tuple[str | int | None, ...]:
    return (
        target_lifecycle.value,
        terminal_provider_outcome,
        outcome_digest,
        now if target_lifecycle is RelevanceHostProjectionLifecycleState.INVALIDATED else None,
        now,
        current.job_id,
        current.authorization_digest,
        acquisition,
        checkpoint,
        target,
        *_inflight_values(operation),
    )


def promotion_values(
    current: RelevanceHostProjectionCoordinationRecord,
    now: str,
    acquisition: int,
    checkpoint: int,
    target: int,
) -> tuple[str | int, ...]:
    return (
        now,
        now,
        current.job_id,
        current.authorization_digest,
        acquisition,
        checkpoint,
        target,
        RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    )


def predecessor_retirement_values(
    current: RelevanceHostProjectionCoordinationRecord,
    now: str,
) -> tuple[str | int, ...]:
    return (
        now,
        now,
        current.authorization.payload["source_authority_id"],
        current.authorization.payload["source_corpus_id"],
        current.authorization.payload["source_plugin_id"],
        current.job_id,
    )


def target_growth_values(
    current: RelevanceHostProjectionCoordinationRecord,
    target: int,
    coverage: RelevanceHostProjectionCoverageState,
    readiness: RelevanceHostProjectionReadinessState,
    now: str,
    target_fence: int,
) -> tuple[str | int, ...]:
    return (
        target,
        coverage.value,
        readiness.value,
        now,
        current.job_id,
        current.authorization_digest,
        target_fence,
        RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    )


def invalidation_values(
    current: RelevanceHostProjectionCoordinationRecord,
    now: str,
    state: RelevanceHostProjectionLifecycleState,
    acquisition: int,
    checkpoint: int,
    target: int,
) -> tuple[str | int, ...]:
    return (
        now,
        now,
        current.job_id,
        current.authorization_digest,
        state.value,
        acquisition,
        checkpoint,
        target,
    )


class _CoordinationRow(Protocol):
    """Native mappings and sqlite3.Row both support column lookup by name."""

    def __getitem__(self, key: str, /) -> Any: ...


def coordination_record_from_row(
    row: _CoordinationRow, *, decode_json: Callable[[Any], Any]
) -> RelevanceHostProjectionCoordinationRecord:
    try:
        authorization = RelevanceHostProjectionJobAuthorization.from_payload(
            decode_json(row["authorization_json"])
        )
        checkpoint = RelevanceHostProjectionCheckpoint(
            revision=row["checkpoint_revision"],
            target_revision=row["target_revision"],
            target_corpus_revision=row["target_corpus_revision"],
            indexed_through_revision=row["indexed_through_revision"],
            coverage=row["coverage_state"],
            settled_operation_id=row["settled_operation_id"],
            settled_operation_kind=row["settled_operation_kind"],
            settled_batch_digest=row["settled_batch_digest"],
            provider_receipt_digest=row["provider_receipt_digest"],
        )
        record = RelevanceHostProjectionCoordinationRecord(
            authorization=authorization,
            authorization_digest=row["authorization_digest"],
            lifecycle_state=row["lifecycle_state"],
            readiness_state=row["readiness_state"],
            acquisition_generation=row["acquisition_generation"],
            checkpoint=checkpoint,
            inflight_operation=_operation_from_row(row),
            promotion=_promotion_from_row(row, authorization),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            last_acquired_at=row["last_acquired_at"],
            invalidated_at=row["invalidated_at"],
            terminal_provider_outcome=row["terminal_provider_outcome"],
            terminal_provider_outcome_digest=row["terminal_provider_outcome_digest"],
        )
    except (
        IndexError,
        KeyError,
        TypeError,
        RelevanceHostProjectionValidationError,
        ValueError,
    ) as exc:
        raise RelevanceHostProjectionValidationError(
            "durable host relevance projection coordination is invalid."
        ) from exc
    _require_row_identity(record, row)
    return record


def _operation_from_row(row: _CoordinationRow) -> RelevanceHostProjectionOperation | None:
    if row["inflight_operation_id"] is None:
        return None
    return RelevanceHostProjectionOperation(
        operation_id=row["inflight_operation_id"],
        operation_kind=row["inflight_operation_kind"],
        opening_acquisition_generation=row["inflight_opening_acquisition_generation"],
        opening_checkpoint_revision=row["inflight_opening_checkpoint_revision"],
        opening_target_revision=row["inflight_opening_target_revision"],
        target_generation_digest=row["inflight_target_generation_digest"],
        base_generation_digest=row["inflight_base_generation_digest"],
        target_corpus_revision=row["inflight_target_corpus_revision"],
        from_revision=row["inflight_from_revision"],
        through_revision=row["inflight_through_revision"],
        batch_digest=row["inflight_batch_digest"],
        opened_at=row["inflight_opened_at"],
    )


def _promotion_from_row(
    row: _CoordinationRow, authorization: RelevanceHostProjectionJobAuthorization
) -> RelevanceHostProjectionPromotionMetadata | None:
    if row["promotion_reserved_at"] is None:
        return None
    return RelevanceHostProjectionPromotionMetadata(
        target_generation_digest=authorization.target_generation.digest,
        ranking_descriptor_digest=row["promotion_ranking_descriptor_digest"],
        checkpoint_digest=row["promotion_checkpoint_digest"],
        corpus_revision=row["promotion_corpus_revision"],
        reserved_at=row["promotion_reserved_at"],
        promoted_at=row["promoted_at"],
    )


def _require_row_identity(
    record: RelevanceHostProjectionCoordinationRecord, row: _CoordinationRow
) -> None:
    payload = record.authorization.payload
    expected = (
        record.job_id,
        record.authorization.digest,
        payload["operation_route_digest"],
        payload["maintenance_route_digest"],
        payload["source_authority_id"],
        payload["source_corpus_id"],
        payload["provider_id"],
        payload["provider_plugin_id"],
        payload["provider_runtime_artifact_digest"],
        payload["embedding_target_digest"],
        payload["embedding_binding_digest"],
        record.authorization.target_generation.generation,
        record.authorization.target_generation.digest,
    )
    actual = tuple(
        row[field]
        for field in (
            "job_id",
            "authorization_digest",
            "operation_route_digest",
            "maintenance_route_digest",
            "source_authority_id",
            "source_corpus_id",
            "provider_id",
            "provider_plugin_id",
            "provider_runtime_artifact_digest",
            "embedding_target_digest",
            "embedding_binding_digest",
            "target_generation",
            "target_generation_digest",
        )
    )
    if actual != expected:
        raise RelevanceHostProjectionValidationError(
            "durable host relevance projection identity columns do not match authorization."
        )
