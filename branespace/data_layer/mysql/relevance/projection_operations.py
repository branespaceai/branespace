from pymysql import Connection

from branespace.data_layer.common.relevance.current import operation_bindings
from branespace.data_layer.common.relevance.current.projection_checks import (
    _digest,
    _text,
    source_provider_values,
)
from branespace.data_layer.mysql.database.mutations import mutate_returning
from branespace.data_layer.mysql.database.statements import numbered_bindings as native_bindings
from branespace.data_layer.mysql.database.statements import row as native_row
from branespace.data_layer.mysql.database.statements import rows as native_rows
from branespace.data_layer.mysql.relevance.projection_records import (
    COLUMNS,
    encode_canonical_json,
    record_from_row,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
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


def get_route_record(
    connection: Connection, maintenance_route_digest: str, *, states: tuple[str, ...]
) -> RelevanceHostProjectionCoordinationRecord | None:
    rows = native_rows(
        connection,
        (
            f"SELECT "
            f"{COLUMNS}"
            f" FROM relevance_host_projection_coordination WHERE maintenance_route_digest = "
            f"%(1)s AND lifecycle_state IN (SELECT state FROM JSON_TABLE(%(states)s, '$[*]' "
            f"COLUMNS (state VARCHAR(32) PATH '$')) AS json_input_0) AND NOT EXISTS ( "
            f"SELECT 1 FROM relevance_host_projection_abandonments abandoned WHERE "
            f"abandoned.job_id = relevance_host_projection_coordination.job_id ) ORDER BY "
            f"job_id LIMIT 2"
        ),
        {
            "1": _digest("maintenance_route_digest", maintenance_route_digest),
            "states": encode_canonical_json(list(states)),
        },
    )
    if len(rows) > 1:
        raise RelevanceHostProjectionValidationError(
            "host relevance projection route has ambiguous durable coordination."
        )
    return None if not rows else record_from_row(rows[0])


def get_source_build(
    connection: Connection,
    *,
    source_authority_id: str,
    source_corpus_id: str,
    source_plugin_id: str,
    states: tuple[str, ...],
) -> RelevanceHostProjectionCoordinationRecord | None:
    rows = native_rows(
        connection,
        (
            f"SELECT "
            f"{COLUMNS}"
            f" FROM relevance_host_projection_coordination WHERE "
            f"STRCMP(source_authority_id,%(1)s)=0 AND STRCMP(source_corpus_id,%(2)s)=0 AND "
            f"STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(authorization_json, "
            f"'$.source_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
            f"(JSON_UNQUOTE(JSON_EXTRACT(authorization_json, '$.source_plugin_id')) COLLATE "
            f"utf8mb4_0900_bin) END),%(3)s)=0 AND lifecycle_state IN (SELECT state FROM "
            f"JSON_TABLE(%(states)s, '$[*]' COLUMNS (state VARCHAR(32) PATH '$')) AS "
            f"json_input_0) AND NOT EXISTS ( SELECT 1 FROM "
            f"relevance_host_projection_abandonments abandoned WHERE abandoned.job_id = "
            f"relevance_host_projection_coordination.job_id ) ORDER BY job_id LIMIT 2"
        ),
        {
            "1": _text("source_authority_id", source_authority_id),
            "2": _text("source_corpus_id", source_corpus_id),
            "3": _text("source_plugin_id", source_plugin_id),
            "states": encode_canonical_json(list(states)),
        },
    )
    if len(rows) > 1:
        raise RelevanceHostProjectionValidationError(
            "source has ambiguous durable relevance projection coordination."
        )
    return None if not rows else record_from_row(rows[0])


def get_latest_source_generation(
    connection: Connection,
    *,
    source_plugin_id: str,
    source_authority_id: str | None = None,
    source_corpus_id: str | None = None,
) -> RelevanceHostProjectionCoordinationRecord | None:
    """Inspect prior coordination across provider/route changes, never private vectors."""
    row = native_row(
        connection,
        (
            f"SELECT "
            f"{COLUMNS}"
            f" FROM relevance_host_projection_coordination "
            f"FORCE INDEX (relevance_projection_plugin_latest) WHERE "
            f"source_plugin_key=UNHEX(SHA2(CONVERT(%(1)s USING utf8mb4),256)) AND "
            f"STRCMP((CASE WHEN "
            f"(JSON_TYPE(JSON_EXTRACT(authorization_json, '$.source_plugin_id')) COLLATE "
            f"utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(authorization_json,"
            f" '$.source_plugin_id')) COLLATE utf8mb4_0900_bin) END),%(1)s)=0 AND (%(2)s IS "
            f"NULL OR STRCMP(source_authority_id,%(3)s)=0) AND (%(4)s IS NULL OR "
            f"STRCMP(source_corpus_id,%(5)s)=0) ORDER BY coordination_sequence DESC LIMIT 1"
        ),
        native_bindings(
            (
                _text("source_plugin_id", source_plugin_id),
                source_authority_id,
                source_authority_id,
                source_corpus_id,
                source_corpus_id,
            )
        ),
    )
    return None if row is None else record_from_row(row)


def get_latest_source_provider_generation(
    connection: Connection,
    *,
    source_authority_id: str,
    source_corpus_id: str,
    source_plugin_id: str,
    provider_id: str,
    provider_plugin_id: str,
) -> RelevanceHostProjectionCoordinationRecord | None:
    row = native_row(
        connection,
        (
            f"SELECT "
            f"{COLUMNS}"
            f" FROM relevance_host_projection_coordination WHERE "
            f"STRCMP(source_authority_id,%(1)s)=0 AND STRCMP(source_corpus_id,%(2)s)=0 AND "
            f"STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(authorization_json, "
            f"'$.source_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
            f"(JSON_UNQUOTE(JSON_EXTRACT(authorization_json, '$.source_plugin_id')) COLLATE "
            f"utf8mb4_0900_bin) END),%(3)s)=0 AND STRCMP(provider_id,%(4)s)=0 AND "
            f"STRCMP(provider_plugin_id,%(5)s)=0 ORDER BY target_generation DESC LIMIT 1"
        ),
        native_bindings(
            source_provider_values(
                source_authority_id,
                source_corpus_id,
                source_plugin_id,
                provider_id,
                provider_plugin_id,
            )
        ),
    )
    return None if row is None else record_from_row(row)


def get_latest_route_generation(
    connection: Connection, *, maintenance_route_digest: str
) -> RelevanceHostProjectionCoordinationRecord | None:
    row = native_row(
        connection,
        (
            f"SELECT "
            f"{COLUMNS}"
            f" FROM relevance_host_projection_coordination WHERE maintenance_route_digest = "
            f"%(1)s ORDER BY target_generation DESC LIMIT 1"
        ),
        native_bindings((_digest("maintenance_route_digest", maintenance_route_digest),)),
    )
    return None if row is None else record_from_row(row)


def begin_operation(
    connection: Connection,
    *,
    current: RelevanceHostProjectionCoordinationRecord,
    expected_acquisition_generation: int,
    expected_checkpoint_revision: int,
    expected_target_revision: int,
    operation_id: str,
    operation_kind: RelevanceHostProjectionOperationKind,
    from_revision: int,
    through_revision: int,
    batch_digest: str | None,
    now: str,
    transactions,
) -> RelevanceHostProjectionCoordinationRecord:
    values = operation_bindings.opening(
        connection,
        current,
        _require_live_active,
        expected_acquisition_generation=expected_acquisition_generation,
        expected_checkpoint_revision=expected_checkpoint_revision,
        expected_target_revision=expected_target_revision,
        operation_id=operation_id,
        operation_kind=operation_kind,
        from_revision=from_revision,
        through_revision=through_revision,
        batch_digest=batch_digest,
        now=now,
    )
    if values is None:
        return current
    row = mutate_returning(
        connection,
        transactions,
        (
            "UPDATE relevance_host_projection_coordination SET inflight_operation_id = "
            "%(1)s, inflight_operation_kind = %(2)s, inflight_opening_acquisition_generatio"
            "n = %(3)s, inflight_opening_checkpoint_revision = %(4)s, "
            "inflight_opening_target_revision = %(5)s, inflight_target_generation_digest = "
            "%(6)s, inflight_base_generation_digest = %(7)s, "
            "inflight_target_corpus_revision = %(8)s, inflight_from_revision = %(9)s, "
            "inflight_through_revision = %(10)s, inflight_batch_digest = %(11)s, "
            "inflight_opened_at = %(12)s, updated_at = %(13)s WHERE job_id = %(14)s AND "
            "authorization_digest = %(15)s AND lifecycle_state = 'active' AND "
            "acquisition_generation = %(16)s AND checkpoint_revision = %(17)s AND "
            "target_revision = %(18)s AND inflight_operation_id IS NULL AND EXISTS ( "
            "SELECT 1 FROM jobs WHERE jobs.id = relevance_host_projection_coordination.job_"
            "id AND STRCMP(jobs.job_type,%(19)s)=0 AND jobs.state IN ('queued', 'running') "
            ")"
        ),
        values,
        select=f"SELECT {COLUMNS} FROM relevance_host_projection_coordination WHERE job_id=%(14)s",
        select_bindings=("14",),
    )
    if row is None:
        raise RelevanceHostProjectionValidationError(
            "host relevance projection operation lost its acquisition or checkpoint fence."
        )
    return record_from_row(row)


def advance_checkpoint(
    connection: Connection,
    *,
    current: RelevanceHostProjectionCoordinationRecord,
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
    transactions,
    _observed_job=None,
) -> RelevanceHostProjectionCoordinationRecord:
    values = operation_bindings.checkpoint(
        connection,
        current,
        _require_live_active,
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
        observed_job=_observed_job,
    )
    if values is None:
        return current
    row = mutate_returning(
        connection,
        transactions,
        (
            "UPDATE relevance_host_projection_coordination SET checkpoint_revision = "
            "%(1)s, indexed_through_revision = %(2)s, coverage_state = %(3)s, "
            "settled_operation_id = %(4)s, settled_operation_kind = %(5)s, "
            "settled_batch_digest = %(6)s, provider_receipt_digest = %(7)s, "
            "readiness_state = %(8)s, inflight_operation_id = NULL, "
            "inflight_operation_kind = NULL, inflight_opening_acquisition_generation = "
            "NULL, inflight_opening_checkpoint_revision = NULL, "
            "inflight_opening_target_revision = NULL, inflight_target_generation_digest = "
            "NULL, inflight_base_generation_digest = NULL, inflight_target_corpus_revision "
            "= NULL, inflight_from_revision = NULL, inflight_through_revision = NULL, "
            "inflight_batch_digest = NULL, inflight_opened_at = NULL, updated_at = %(9)s "
            "WHERE job_id = %(10)s AND authorization_digest = %(11)s AND lifecycle_state = "
            "'active' AND acquisition_generation = %(12)s AND checkpoint_revision = %(13)s "
            "AND target_revision = %(14)s AND STRCMP(inflight_operation_id,%(15)s)=0 AND "
            "inflight_operation_kind = %(16)s AND inflight_target_generation_digest = "
            "%(17)s AND ((inflight_base_generation_digest IS NOT NULL AND %(18)s IS NOT "
            "NULL AND inflight_base_generation_digest=%(18)s) OR "
            "(inflight_base_generation_digest IS NULL AND %(18)s IS NULL)) AND "
            "((inflight_batch_digest IS NOT NULL AND %(19)s IS NOT NULL AND "
            "inflight_batch_digest=%(19)s) OR (inflight_batch_digest IS NULL AND %(19)s IS "
            "NULL)) AND EXISTS ( SELECT 1 FROM jobs WHERE jobs.id = "
            "relevance_host_projection_coordination.job_id AND "
            "STRCMP(jobs.job_type,%(20)s)=0 AND jobs.state IN ('queued', 'running') )"
        ),
        values,
        select=f"SELECT {COLUMNS} FROM relevance_host_projection_coordination WHERE job_id=%(10)s",
        select_bindings=("10",),
    )
    if row is not None:
        return record_from_row(row)
    raise RelevanceHostProjectionValidationError(
        "host relevance projection settlement lost its operation or checkpoint fence."
    )


def record_terminal_provider_recovery_outcome(
    connection: Connection,
    *,
    current: RelevanceHostProjectionCoordinationRecord,
    expected_lifecycle_state: RelevanceHostProjectionLifecycleState,
    expected_acquisition_generation: int,
    expected_checkpoint_revision: int,
    expected_target_revision: int,
    expected_inflight_operation: RelevanceHostProjectionOperation,
    terminal_provider_outcome: str,
    terminal_provider_outcome_digest: str,
    now: str,
    transactions,
) -> RelevanceHostProjectionCoordinationRecord:
    values = operation_bindings.provider_outcome(
        current,
        expected_lifecycle_state=expected_lifecycle_state,
        expected_acquisition_generation=expected_acquisition_generation,
        expected_checkpoint_revision=expected_checkpoint_revision,
        expected_target_revision=expected_target_revision,
        expected_inflight_operation=expected_inflight_operation,
        terminal_provider_outcome=terminal_provider_outcome,
        terminal_provider_outcome_digest=terminal_provider_outcome_digest,
        now=now,
    )
    if values is None:
        return current
    row = mutate_returning(
        connection,
        transactions,
        (
            "UPDATE relevance_host_projection_coordination SET lifecycle_state = %(1)s, "
            "readiness_state = 'unavailable', terminal_provider_outcome = %(2)s, "
            "terminal_provider_outcome_digest = %(3)s, invalidated_at = %(4)s, updated_at "
            "= %(5)s WHERE job_id = %(6)s AND authorization_digest = %(7)s AND "
            "lifecycle_state = 'active' AND acquisition_generation = %(8)s AND "
            "checkpoint_revision = %(9)s AND target_revision = %(10)s AND "
            "STRCMP(inflight_operation_id,%(11)s)=0 AND inflight_operation_kind = %(12)s "
            "AND inflight_opening_acquisition_generation = %(13)s AND "
            "inflight_opening_checkpoint_revision = %(14)s AND "
            "inflight_opening_target_revision = %(15)s AND "
            "inflight_target_generation_digest = %(16)s AND "
            "((inflight_base_generation_digest IS NOT NULL AND %(17)s IS NOT NULL AND "
            "inflight_base_generation_digest=%(17)s) OR (inflight_base_generation_digest "
            "IS NULL AND %(17)s IS NULL)) AND inflight_target_corpus_revision = %(18)s AND "
            "inflight_from_revision = %(19)s AND inflight_through_revision = %(20)s AND "
            "((inflight_batch_digest IS NOT NULL AND %(21)s IS NOT NULL AND "
            "inflight_batch_digest=%(21)s) OR (inflight_batch_digest IS NULL AND %(21)s IS "
            "NULL)) AND terminal_provider_outcome IS NULL AND "
            "terminal_provider_outcome_digest IS NULL"
        ),
        values,
        select=f"SELECT {COLUMNS} FROM relevance_host_projection_coordination WHERE job_id=%(6)s",
        select_bindings=("6",),
    )
    if row is None:
        raise RelevanceHostProjectionValidationError(
            "terminal provider outcome update lost its exact fence."
        )
    return record_from_row(row)


def _require_live_active(
    connection: Connection,
    current: RelevanceHostProjectionCoordinationRecord,
    *,
    observed_job=None,
) -> None:
    if operation_bindings.verify_live_observation(current, observed_job):
        return
    row = native_row(
        connection,
        (
            "SELECT 1 FROM jobs WHERE id = %(1)s AND STRCMP(job_type,%(2)s)=0 AND state IN ('queued', 'running')"
        ),
        native_bindings((current.job_id, RELEVANCE_HOST_PROJECTION_JOB_TYPE)),
    )
    if row is None:
        raise RelevanceHostProjectionValidationError(
            "host relevance projection Job is no longer live."
        )
