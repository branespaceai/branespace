import json
import re
from collections.abc import Mapping
from typing import Any

from pyodbc import Connection

from branespace.data_layer.sqlserver.database.statements import numbered_bindings as native_bindings
from branespace.data_layer.sqlserver.database.statements import rows as native_rows
from branespace.kernel.domain.relevance.host_projection_jobs import (
    MAX_RELEVANCE_HOST_PROJECTION_REVISION,
    RelevanceHostProjectionCheckpoint,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionOperation,
    RelevanceHostProjectionPromotionMetadata,
    RelevanceHostProjectionValidationError,
)
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
    to_json_compatible,
)
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)


class JsonCodecError(ValueError):
    pass


def decode_json(value):
    try:
        return to_json_compatible(
            json.loads(value, object_pairs_hook=json_object_without_duplicate_keys)
        )
    except (TypeError, ValueError, RecursionError) as exc:
        raise JsonCodecError("Projection JSON is invalid.") from exc


def encode_canonical_json(value):
    return json.dumps(
        to_json_compatible(value), sort_keys=True, separators=(",", ":"), allow_nan=False
    )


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


def record_from_row(row: Mapping[str, Any]) -> RelevanceHostProjectionCoordinationRecord:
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
        JsonCodecError,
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


def _operation_from_row(row: Mapping[str, Any]) -> RelevanceHostProjectionOperation | None:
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
    row: Mapping[str, Any], authorization: RelevanceHostProjectionJobAuthorization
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
    record: RelevanceHostProjectionCoordinationRecord, row: Mapping[str, Any]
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


def list_unresolved_operational_records(
    connection: Connection, *, after_job_id: str = "", limit: int = 100
) -> tuple[RelevanceHostProjectionCoordinationRecord, ...]:
    """Only exact unresolved operation facts; never infer failures from queued work."""
    if type(after_job_id) is not str or type(limit) is not int or (not 1 <= limit <= 100):
        raise RelevanceHostProjectionValidationError("operational reconciliation page is invalid")
    rows = native_rows(
        connection,
        (
            f"SELECT "
            f"{COLUMNS}"
            f" FROM relevance_host_projection_coordination WHERE (%(1)s IS NULL OR job_id > "
            f"%(1)s) AND NOT EXISTS ( SELECT 1 FROM relevance_host_projection_abandonments "
            f"abandoned WHERE abandoned.job_id = relevance_host_projection_coordination.job_id "
            f") AND (lifecycle_state = 'outcome_unknown' OR (lifecycle_state = 'active' AND "
            f"inflight_operation_id IS NOT NULL)) ORDER BY job_id OFFSET 0 ROWS FETCH NEXT "
            f"%(2)s ROWS ONLY"
        ),
        native_bindings((after_job_id, limit)),
    )
    return tuple(record_from_row(row) for row in rows)


MAX_RELEVANCE_HOST_PROJECTION_RECOVERY_ITEMS = 256
_DIGEST_PATTERN = re.compile("^sha256:[0-9a-f]{64}$")


def _authorization(value: object) -> RelevanceHostProjectionJobAuthorization:
    if type(value) is not RelevanceHostProjectionJobAuthorization:
        raise RelevanceHostProjectionValidationError(
            "authorization must be a RelevanceHostProjectionJobAuthorization."
        )
    return value


def _text(field_name: str, value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise RelevanceHostProjectionValidationError(
            f"{field_name} must be a non-empty unpadded string."
        )
    return value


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
