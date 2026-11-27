import json
import re
from collections.abc import Mapping
from typing import Any

from oracledb import Connection

from branespace.data_layer.common.relevance.current.abandonment import (
    decode_promotion_parts,
    promotion_query_parts,
)
from branespace.data_layer.oracle.database.statements import numbered_bindings as native_bindings
from branespace.data_layer.oracle.database.statements import rows as native_rows
from branespace.data_layer.oracle.extensions.runtime import _job as job_from_row
from branespace.data_layer.oracle.governance.permissions.scoped import (
    GRANT_KEY,
    current_grant_query_parts,
    decode_current_grant_records,
)
from branespace.data_layer.oracle.relevance.abandonments import (
    abandonment_from_rows,
)
from branespace.data_layer.oracle.substrate.events import _event as event_from_row
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantRecord,
)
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
        "SELECT "
        + COLUMNS
        + (
            " FROM relevance_host_projection_coordination WHERE (:1 IS NULL OR job_id > :1) AND "
            "NOT EXISTS ( SELECT 1 FROM relevance_host_projection_abandonments abandoned WHERE "
            "abandoned.job_id = relevance_host_projection_coordination.job_id ) AND "
            "(lifecycle_state = 'outcome_unknown' OR (lifecycle_state = 'active' AND "
            "inflight_operation_id IS NOT NULL)) ORDER BY job_id FETCH FIRST :2 ROWS ONLY"
        ),
        native_bindings((after_job_id, limit)),
        clob_parameters=(),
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


# Closed current-operation acquisition; existing pure record decoders remain authoritative.

JOB_COLUMNS = ("id", "job_type", "state", "payload_json", "created_at", "updated_at")
EVENT_COLUMNS = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
ABANDONMENT_COLUMNS = (
    "event_id",
    "request_digest",
    "provider_receipt_digest",
    "provider_runtime_artifact_digest",
)


def current_operation_query_parts(request, *, known_grant_head=None):
    record = request.record
    parameters = {
        "operation_job": record.job_id,
        **{
            "operation_" + name: record.authorization.payload[name]
            for name in ("source_authority_id", "source_corpus_id", "source_plugin_id")
        },
    }
    ctes = [
        "operation_selected_durable AS (SELECT * FROM relevance_host_projection_coordination "
        "WHERE job_id=:operation_job FETCH FIRST 1 ROW ONLY)",
        "operation_selected_job AS (SELECT * FROM jobs WHERE id=:operation_job "
        "FETCH FIRST 1 ROW ONLY)",
        "operation_frozen AS (SELECT /*+ INDEX(c relevance_projection_source_idx) */ * "
        "FROM relevance_host_projection_coordination c "
        "WHERE source_coordinate_key=projection_source_coordinate(:operation_source_authority_id,"
        ":operation_source_corpus_id,:operation_source_plugin_id) "
        "AND DBMS_LOB.COMPARE(source_authority_id,:operation_source_authority_id)=0 "
        "AND DBMS_LOB.COMPARE(source_corpus_id,:operation_source_corpus_id)=0 "
        "AND DBMS_LOB.COMPARE(JSON_VALUE(authorization_json,"
        "'$.source_plugin_id.stringOnly()' RETURNING CLOB),:operation_source_plugin_id)=0 "
        "AND lifecycle_state='outcome_unknown' AND NOT EXISTS (SELECT 1 "
        "FROM relevance_host_projection_abandonments a WHERE a.job_id=c.job_id) "
        "ORDER BY job_id FETCH FIRST 2 ROWS ONLY)",
    ]
    keys = [
        "SELECT 'operation_durable' AS record_role,:operation_job AS record_key,"
        "NULL AS record_position FROM dual",
        "SELECT 'operation_frozen',job_id,NULL FROM operation_frozen",
        "SELECT 'operation_job',:operation_job,NULL FROM dual",
    ]
    columns = [
        *("operation_durable." + name + " AS operation_durable_" + name for name in COLUMN_NAMES),
        *("operation_frozen." + name + " AS operation_frozen_" + name for name in COLUMN_NAMES),
        *("operation_job." + name + " AS operation_job_" + name for name in JOB_COLUMNS),
    ]
    joins = [
        "LEFT JOIN operation_selected_durable operation_durable "
        "ON k.record_role='operation_durable' AND operation_durable.job_id=k.record_key",
        "LEFT JOIN operation_frozen ON k.record_role='operation_frozen' "
        "AND operation_frozen.job_id=k.record_key",
        "LEFT JOIN operation_selected_job operation_job "
        "ON k.record_role='operation_job' AND operation_job.id=k.record_key",
    ]
    if request.grant is not None:
        grant_parts = current_grant_query_parts(request.grant, known_head=known_grant_head)
        for target, addition in zip((ctes, keys, columns, joins), grant_parts[:4], strict=True):
            target.extend(addition)
        parameters.update(grant_parts[4])
    elif known_grant_head is not None:
        raise ValueError("Recovery cannot retain a maintenance grant.")
    if request.mode == "abandon_generation":
        keys.append("SELECT 'operation_abandoned',:operation_job,NULL FROM dual")
        columns.extend(
            "operation_abandoned." + name + " AS operation_abandoned_" + name
            for name in ABANDONMENT_COLUMNS
        )
        columns.extend(
            "operation_abandonment_event." + name + " AS operation_abandonment_event_" + name
            for name in EVENT_COLUMNS
        )
        columns.extend(
            "operation_automatic_claim." + name + " AS operation_automatic_claim_" + name
            for name in EVENT_COLUMNS
        )
        joins.extend(
            (
                "LEFT JOIN relevance_host_projection_abandonments operation_abandoned "
                "ON k.record_role='operation_abandoned' AND operation_abandoned.job_id=k.record_key",
                "LEFT JOIN events operation_abandonment_event ON k.record_role='operation_abandoned' "
                "AND operation_abandonment_event.id=operation_abandoned.event_id",
                "LEFT JOIN events operation_automatic_claim ON k.record_role='operation_abandoned' "
                "AND operation_automatic_claim.id="
                "JSON_VALUE(operation_abandonment_event.payload_json,"
                "'$.automatic_recovery_claim_id.stringOnly()' RETURNING VARCHAR2(512))",
            )
        )
        promotion_columns, promotion_joins = promotion_query_parts(
            "oracle", COLUMN_NAMES, EVENT_COLUMNS
        )
        columns.extend(promotion_columns)
        joins.extend(promotion_joins)
    return ctes, keys, columns, joins, parameters


def decode_current_operation_records(records, request, *, retained_grant=None):
    groups = {name: [] for name in ("durable", "frozen", "job", "grant", "abandoned")}
    for row in records:
        role = row["record_role"].removeprefix("operation_")
        if role not in groups:
            raise ValueError("Projection operation facts have an unexpected role.")
        groups[role].append(row)

    def one(role, names):
        rows = groups[role]
        if len(rows) != 1:
            raise ValueError("Projection operation facts are missing or ambiguous.")
        return {name: rows[0]["operation_" + role + "_" + name] for name in names}

    durable = one("durable", COLUMN_NAMES)
    job = one("job", JOB_COLUMNS)
    if len(groups["frozen"]) > 1:
        raise ValueError("Source has ambiguous durable relevance projection coordination.")
    frozen = one("frozen", COLUMN_NAMES) if groups["frozen"] else None
    grant = grant_revision = abandoned = None
    if retained_grant is not None:
        if (
            request.grant is None
            or groups["grant"]
            or type(retained_grant) is not tuple
            or len(retained_grant) != 2
        ):
            raise ValueError("Retained scoped permission facts are invalid.")
        grant, grant_revision = retained_grant
        if (
            type(grant) is not ScopedPermissionGrantRecord
            or any(getattr(grant, name) != getattr(request.grant, name) for name in GRANT_KEY)
            or type(grant_revision) is not int
            or grant_revision <= 0
        ):
            raise ValueError("Retained scoped permission facts belong to another selector.")
    elif request.grant is not None:
        grant, grant_revision = decode_current_grant_records(groups["grant"], request.grant)
    elif groups["grant"]:
        raise ValueError("Recovery cannot acquire a maintenance grant.")
    if request.mode == "abandon_generation":
        row = one("abandoned", ABANDONMENT_COLUMNS)
        event_row = {
            name: groups["abandoned"][0]["operation_abandonment_event_" + name]
            for name in EVENT_COLUMNS
        }
        event = None if event_row["id"] is None else event_from_row(event_row)
        claim_row = {
            name: groups["abandoned"][0]["operation_automatic_claim_" + name]
            for name in EVENT_COLUMNS
        }
        claim = None if claim_row["id"] is None else event_from_row(claim_row)
        promotion = decode_promotion_parts(
            groups["abandoned"][0], COLUMN_NAMES, EVENT_COLUMNS, record_from_row, event_from_row
        )
        abandoned = abandonment_from_rows(
            row if row["event_id"] is not None else None, event, request.record, claim, promotion
        )
    elif groups["abandoned"]:
        raise ValueError("Ordinary operation cannot acquire retirement evidence.")
    return dict(
        durable=None if durable["job_id"] is None else record_from_row(durable),
        frozen=None if frozen is None else record_from_row(frozen),
        job=None if job["id"] is None else job_from_row(job),
        grant=grant,
        grant_revision=grant_revision,
        abandoned=abandoned,
    )
