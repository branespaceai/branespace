from oracledb import Connection

from branespace.data_layer.common.relevance.current import operation_bindings
from branespace.data_layer.common.relevance.current.projection_checks import (
    _digest,
    _text,
    source_provider_values,
)
from branespace.data_layer.oracle.database.mutations import mutate_returning
from branespace.data_layer.oracle.database.statements import numbered_bindings as native_bindings
from branespace.data_layer.oracle.database.statements import row as native_row
from branespace.data_layer.oracle.database.statements import rows as native_rows
from branespace.data_layer.oracle.relevance.projection_records import (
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

# Native plans compiled against an empty store otherwise choose the lifecycle
# index and later scan every unrelated frozen source. This exact owned index
# always narrows the complete three-field source before full CLOB comparisons.
_SOURCE_SELECT = (
    "SELECT /*+ INDEX(relevance_host_projection_coordination relevance_projection_source_idx) */ "
)
# Inspection may know only the plugin. Its selector also carries latest order,
# so an absent plugin or an old latest row cannot scan unrelated generations.
_PLUGIN_SELECT = (
    "SELECT /*+ INDEX(relevance_host_projection_coordination relevance_projection_plugin_idx) */ "
)
# Empty-store plans otherwise retain a full table scan as unrelated routes grow.
_ROUTE_SELECT = (
    "SELECT /*+ INDEX(relevance_host_projection_coordination relevance_projection_route_idx) */ "
)


def _long_clobs(*values):
    """Only native SELECT binds beyond VARCHAR2's byte bound need a locator."""
    return tuple(
        str(index)
        for index, value in enumerate(values, 1)
        if isinstance(value, str) and len(value.encode("utf-8")) > 4000
    )


def get_route_record(
    connection: Connection, maintenance_route_digest: str, *, states: tuple[str, ...]
) -> RelevanceHostProjectionCoordinationRecord | None:
    rows = native_rows(
        connection,
        _ROUTE_SELECT
        + COLUMNS
        + (
            " FROM relevance_host_projection_coordination WHERE maintenance_route_digest = :1 AND "
            "lifecycle_state IN (SELECT state FROM JSON_TABLE(:states, '$[*]' COLUMNS (state "
            "VARCHAR2(32) PATH '$'))) AND NOT EXISTS ( SELECT 1 FROM "
            "relevance_host_projection_abandonments abandoned WHERE abandoned.job_id = "
            "relevance_host_projection_coordination.job_id ) ORDER BY job_id FETCH FIRST 2 ROWS "
            "ONLY"
        ),
        {
            "1": _digest("maintenance_route_digest", maintenance_route_digest),
            "states": encode_canonical_json(list(states)),
        },
        clob_parameters=(),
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
        _SOURCE_SELECT
        + COLUMNS
        + (
            " FROM relevance_host_projection_coordination WHERE "
            "source_coordinate_key=projection_source_coordinate(:1,:2,:3) AND "
            "DBMS_LOB.COMPARE(source_authority_id,:1)=0 AND "
            "DBMS_LOB.COMPARE(source_corpus_id,:2)=0 AND "
            "DBMS_LOB.COMPARE(JSON_VALUE(authorization_json, '$.source_plugin_id.stringOnly()' "
            "RETURNING CLOB),:3)=0 AND lifecycle_state IN (SELECT state FROM JSON_TABLE(:states, "
            "'$[*]' COLUMNS (state VARCHAR2(32) PATH '$'))) AND NOT EXISTS ( SELECT 1 FROM "
            "relevance_host_projection_abandonments abandoned WHERE abandoned.job_id = "
            "relevance_host_projection_coordination.job_id ) ORDER BY job_id FETCH FIRST 2 ROWS "
            "ONLY"
        ),
        {
            "1": _text("source_authority_id", source_authority_id),
            "2": _text("source_corpus_id", source_corpus_id),
            "3": _text("source_plugin_id", source_plugin_id),
            "states": encode_canonical_json(list(states)),
        },
        clob_parameters=_long_clobs(source_authority_id, source_corpus_id, source_plugin_id),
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
    exact_source = (
        "source_coordinate_key=projection_source_coordinate(:3,:5,:1) AND "
        if source_authority_id is not None and source_corpus_id is not None
        else "source_plugin_key=projection_source_coordinate("
        "TO_CLOB('relevance.projection.plugin'),TO_CLOB('v1'),:1) AND "
    )
    row = native_row(
        connection,
        (
            _SOURCE_SELECT
            if source_authority_id is not None and source_corpus_id is not None
            else _PLUGIN_SELECT
        )
        + COLUMNS
        + (
            " FROM relevance_host_projection_coordination WHERE "
            + exact_source
            + "DBMS_LOB.COMPARE(JSON_VALUE(authorization_json, '$.source_plugin_id.stringOnly()' "
            "RETURNING CLOB),:1)=0 AND (:2 IS NULL OR DBMS_LOB.COMPARE(source_authority_id,:3)=0) "
            "AND (:4 IS NULL OR DBMS_LOB.COMPARE(source_corpus_id,:5)=0) ORDER BY "
            "coordination_sequence DESC FETCH FIRST 1 ROWS ONLY"
        ),
        native_bindings(
            (
                _text("source_plugin_id", source_plugin_id),
                None if source_authority_id is None else 1,
                source_authority_id,
                None if source_corpus_id is None else 1,
                source_corpus_id,
            )
        ),
        clob_parameters=_long_clobs(
            source_plugin_id, None, source_authority_id, None, source_corpus_id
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
        _SOURCE_SELECT
        + COLUMNS
        + (
            " FROM relevance_host_projection_coordination WHERE "
            "source_coordinate_key=projection_source_coordinate(:1,:2,:3) AND "
            "DBMS_LOB.COMPARE(source_authority_id,:1)=0 AND "
            "DBMS_LOB.COMPARE(source_corpus_id,:2)=0 AND "
            "DBMS_LOB.COMPARE(JSON_VALUE(authorization_json, '$.source_plugin_id.stringOnly()' "
            "RETURNING CLOB),:3)=0 AND DBMS_LOB.COMPARE(provider_id,:4)=0 AND "
            "DBMS_LOB.COMPARE(provider_plugin_id,:5)=0 ORDER BY target_generation DESC FETCH "
            "FIRST 1 ROWS ONLY"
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
        clob_parameters=_long_clobs(
            source_authority_id, source_corpus_id, source_plugin_id, provider_id, provider_plugin_id
        ),
    )
    return None if row is None else record_from_row(row)


def get_latest_route_generation(
    connection: Connection, *, maintenance_route_digest: str
) -> RelevanceHostProjectionCoordinationRecord | None:
    row = native_row(
        connection,
        _ROUTE_SELECT
        + COLUMNS
        + (
            " FROM relevance_host_projection_coordination WHERE maintenance_route_digest = :1 "
            "ORDER BY target_generation DESC FETCH FIRST 1 ROWS ONLY"
        ),
        native_bindings((_digest("maintenance_route_digest", maintenance_route_digest),)),
        clob_parameters=(),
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
            "UPDATE relevance_host_projection_coordination SET inflight_operation_id = :1, "
            "inflight_operation_kind = :2, inflight_opening_acquisition_generation = :3, "
            "inflight_opening_checkpoint_revision = :4, inflight_opening_target_revision = :5, "
            "inflight_target_generation_digest = :6, inflight_base_generation_digest = :7, "
            "inflight_target_corpus_revision = :8, inflight_from_revision = :9, "
            "inflight_through_revision = :10, inflight_batch_digest = :11, inflight_opened_at = "
            ":12, updated_at = :13 WHERE job_id = :14 AND authorization_digest = :15 AND "
            "lifecycle_state = 'active' AND acquisition_generation = :16 AND checkpoint_revision "
            "= :17 AND target_revision = :18 AND inflight_operation_id IS NULL AND EXISTS ( "
            "SELECT 1 FROM jobs WHERE jobs.id = relevance_host_projection_coordination.job_id AND "
            "DBMS_LOB.COMPARE(jobs.job_type,:19)=0 AND jobs.state IN ('queued', 'running') )"
        ),
        values,
        select="SELECT "
        + COLUMNS
        + " FROM relevance_host_projection_coordination WHERE job_id=:14",
        select_bindings=("14",),
        clob_parameters=("1", "12", "13", "19"),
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
            "UPDATE relevance_host_projection_coordination SET checkpoint_revision = :1, "
            "indexed_through_revision = :2, coverage_state = :3, settled_operation_id = :4, "
            "settled_operation_kind = :5, settled_batch_digest = :6, provider_receipt_digest = "
            ":7, readiness_state = :8, inflight_operation_id = NULL, inflight_operation_kind = "
            "NULL, inflight_opening_acquisition_generation = NULL, "
            "inflight_opening_checkpoint_revision = NULL, inflight_opening_target_revision = "
            "NULL, inflight_target_generation_digest = NULL, inflight_base_generation_digest = "
            "NULL, inflight_target_corpus_revision = NULL, inflight_from_revision = NULL, "
            "inflight_through_revision = NULL, inflight_batch_digest = NULL, inflight_opened_at = "
            "NULL, updated_at = :9 WHERE job_id = :10 AND authorization_digest = :11 AND "
            "lifecycle_state = 'active' AND acquisition_generation = :12 AND checkpoint_revision "
            "= :13 AND target_revision = :14 AND DBMS_LOB.COMPARE(inflight_operation_id,:15)=0 "
            "AND inflight_operation_kind = :16 AND inflight_target_generation_digest = :17 AND "
            "((inflight_base_generation_digest IS NOT NULL AND :18 IS NOT NULL AND "
            "inflight_base_generation_digest=:18) OR (inflight_base_generation_digest IS NULL AND "
            ":18 IS NULL)) AND ((inflight_batch_digest IS NOT NULL AND :19 IS NOT NULL AND "
            "inflight_batch_digest=:19) OR (inflight_batch_digest IS NULL AND :19 IS NULL)) AND "
            "EXISTS ( SELECT 1 FROM jobs WHERE jobs.id = "
            "relevance_host_projection_coordination.job_id AND "
            "DBMS_LOB.COMPARE(jobs.job_type,:20)=0 AND jobs.state IN ('queued', 'running') )"
        ),
        values,
        select="SELECT "
        + COLUMNS
        + " FROM relevance_host_projection_coordination WHERE job_id=:10",
        select_bindings=("10",),
        clob_parameters=("15", "20", "4", "9"),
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
            "UPDATE relevance_host_projection_coordination SET lifecycle_state = :1, "
            "readiness_state = 'unavailable', terminal_provider_outcome = :2, "
            "terminal_provider_outcome_digest = :3, invalidated_at = :4, updated_at = :5 WHERE "
            "job_id = :6 AND authorization_digest = :7 AND lifecycle_state = 'active' AND "
            "acquisition_generation = :8 AND checkpoint_revision = :9 AND target_revision = :10 "
            "AND DBMS_LOB.COMPARE(inflight_operation_id,:11)=0 AND inflight_operation_kind = :12 "
            "AND inflight_opening_acquisition_generation = :13 AND "
            "inflight_opening_checkpoint_revision = :14 AND inflight_opening_target_revision = "
            ":15 AND inflight_target_generation_digest = :16 AND "
            "((inflight_base_generation_digest IS NOT NULL AND :17 IS NOT NULL AND "
            "inflight_base_generation_digest=:17) OR (inflight_base_generation_digest IS NULL AND "
            ":17 IS NULL)) AND inflight_target_corpus_revision = :18 AND inflight_from_revision = "
            ":19 AND inflight_through_revision = :20 AND ((inflight_batch_digest IS NOT NULL AND "
            ":21 IS NOT NULL AND inflight_batch_digest=:21) OR (inflight_batch_digest IS NULL AND "
            ":21 IS NULL)) AND terminal_provider_outcome IS NULL AND "
            "terminal_provider_outcome_digest IS NULL"
        ),
        values,
        select="SELECT " + COLUMNS + " FROM relevance_host_projection_coordination WHERE job_id=:6",
        select_bindings=("6",),
        clob_parameters=("11", "4", "5"),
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
            "SELECT 1 FROM jobs WHERE id = :1 AND DBMS_LOB.COMPARE(job_type,:2)=0 AND state IN "
            "('queued', 'running')"
        ),
        native_bindings((current.job_id, RELEVANCE_HOST_PROJECTION_JOB_TYPE)),
        clob_parameters=("2",),
    )
    if row is None:
        raise RelevanceHostProjectionValidationError(
            "host relevance projection Job is no longer live."
        )
