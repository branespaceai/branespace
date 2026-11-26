import re

from pyodbc import Connection

from branespace.data_layer.sqlserver.database.mutations import mutate_returning
from branespace.data_layer.sqlserver.database.statements import numbered_bindings as native_bindings
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.database.statements import rows as native_rows
from branespace.data_layer.sqlserver.relevance.projection_records import (
    COLUMNS,
    encode_canonical_json,
    record_from_row,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    MAX_RELEVANCE_HOST_PROJECTION_REVISION,
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionCheckpoint,
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperation,
    RelevanceHostProjectionOperationKind,
    RelevanceHostProjectionRankingDescriptor,
    RelevanceHostProjectionReadinessState,
    RelevanceHostProjectionValidationError,
    validate_relevance_host_projection_coverage_state,
    validate_relevance_host_projection_lifecycle_state,
    validate_relevance_host_projection_operation_kind,
)
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)

_DIGEST_PATTERN = re.compile("^sha256:[0-9a-f]{64}$")


def get_route_record(
    connection: Connection, maintenance_route_digest: str, *, states: tuple[str, ...]
) -> RelevanceHostProjectionCoordinationRecord | None:
    rows = native_rows(
        connection,
        (
            f"SELECT "
            f"{COLUMNS}"
            f" FROM relevance_host_projection_coordination WHERE maintenance_route_digest = "
            f"%(1)s AND lifecycle_state IN (SELECT state FROM (SELECT j.[value] AS state "
            f"FROM OPENJSON(%(states)s) j) AS derived_0) AND NOT EXISTS ( SELECT 1 FROM "
            f"relevance_host_projection_abandonments abandoned WHERE abandoned.job_id = "
            f"relevance_host_projection_coordination.job_id ) ORDER BY job_id OFFSET 0 ROWS "
            f"FETCH NEXT 2 ROWS ONLY"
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
            f"source_coordinate_key=[__core__].core_scoped_grant_coordinate("
            f"%(1)s,%(2)s,%(3)s,N'relevance.projection.source',N'v1') AND (CASE WHEN "
            f"CONVERT(varbinary(max),source_authority_id)=CONVERT(varbinary(max),%(1)s) "
            f"THEN 0 WHEN source_authority_id IS NULL OR %(1)s IS NULL THEN NULL ELSE 1 "
            f"END)=0 AND (CASE WHEN CONVERT(varbinary(max),source_corpus_id)=CONVERT(varbina"
            f"ry(max),%(2)s) THEN 0 WHEN source_corpus_id IS NULL OR %(2)s IS NULL THEN "
            f"NULL ELSE 1 END)=0 AND (CASE WHEN CONVERT(varbinary(max),([__core__].core_json"
            f"_scalar(authorization_json,N'$',N'source_plugin_id',N'1') COLLATE "
            f"Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),%(3)s) THEN 0 WHEN "
            f"([__core__].core_json_scalar(authorization_json,N'$',N'source_plugin_id',N'1')"
            f" COLLATE Latin1_General_100_BIN2_UTF8) IS NULL OR %(3)s IS NULL THEN NULL "
            f"ELSE 1 END)=0 AND lifecycle_state IN (SELECT state FROM (SELECT j.[value] AS "
            f"state FROM OPENJSON(%(states)s) j) AS derived_0) AND NOT EXISTS ( SELECT 1 "
            f"FROM relevance_host_projection_abandonments abandoned WHERE abandoned.job_id "
            f"= relevance_host_projection_coordination.job_id ) ORDER BY job_id OFFSET 0 "
            f"ROWS FETCH NEXT 2 ROWS ONLY"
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
    source_coordinate = (
        "source_coordinate_key=[__core__].core_scoped_grant_coordinate("
        "%(3)s,%(5)s,%(1)s,N'relevance.projection.source',N'v1') AND "
        if source_authority_id is not None and source_corpus_id is not None
        else "source_plugin_key=[__core__].core_scoped_grant_coordinate("
        "N'all',N'all',%(1)s,N'relevance.projection.plugin',N'v1') AND "
    )
    row = native_row(
        connection,
        (
            f"SELECT "
            f"{COLUMNS}"
            f" FROM relevance_host_projection_coordination WHERE {source_coordinate}(CASE WHEN "
            f"CONVERT(varbinary(max),([__core__].core_json_scalar(authorization_json,N'$',N'sour"
            f"ce_plugin_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),"
            f"%(1)s) THEN 0 WHEN ([__core__].core_json_scalar(authorization_json,N'$',N'source_p"
            f"lugin_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8) IS NULL OR %(1)s IS NULL "
            f"THEN NULL ELSE 1 END)=0 AND (%(2)s IS NULL OR (CASE WHEN "
            f"CONVERT(varbinary(max),source_authority_id)=CONVERT(varbinary(max),%(3)s) THEN 0 "
            f"WHEN source_authority_id IS NULL OR %(3)s IS NULL THEN NULL ELSE 1 END)=0) AND "
            f"(%(4)s IS NULL OR (CASE WHEN CONVERT(varbinary(max),source_corpus_id)=CONVERT(varb"
            f"inary(max),%(5)s) THEN 0 WHEN source_corpus_id IS NULL OR %(5)s IS NULL THEN NULL "
            f"ELSE 1 END)=0) ORDER BY coordination_sequence DESC OFFSET 0 ROWS FETCH NEXT 1 "
            f"ROWS ONLY"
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
            f"source_coordinate_key=[__core__].core_scoped_grant_coordinate("
            f"%(1)s,%(2)s,%(3)s,N'relevance.projection.source',N'v1') AND (CASE WHEN "
            f"CONVERT(varbinary(max),source_authority_id)=CONVERT(varbinary(max),%(1)s) THEN 0 "
            f"WHEN source_authority_id IS NULL OR %(1)s IS NULL THEN NULL ELSE 1 END)=0 AND "
            f"(CASE WHEN CONVERT(varbinary(max),source_corpus_id)=CONVERT(varbinary(max),%(2)s) "
            f"THEN 0 WHEN source_corpus_id IS NULL OR %(2)s IS NULL THEN NULL ELSE 1 END)=0 AND "
            f"(CASE WHEN CONVERT(varbinary(max),([__core__].core_json_scalar(authorization_json,"
            f"N'$',N'source_plugin_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varb"
            f"inary(max),%(3)s) THEN 0 WHEN ([__core__].core_json_scalar(authorization_json,N'$'"
            f",N'source_plugin_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8) IS NULL OR %(3)s "
            f"IS NULL THEN NULL ELSE 1 END)=0 AND (CASE WHEN "
            f"CONVERT(varbinary(max),provider_id)=CONVERT(varbinary(max),%(4)s) THEN 0 WHEN "
            f"provider_id IS NULL OR %(4)s IS NULL THEN NULL ELSE 1 END)=0 AND (CASE WHEN "
            f"CONVERT(varbinary(max),provider_plugin_id)=CONVERT(varbinary(max),%(5)s) THEN 0 "
            f"WHEN provider_plugin_id IS NULL OR %(5)s IS NULL THEN NULL ELSE 1 END)=0 ORDER BY "
            f"target_generation DESC OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY"
        ),
        native_bindings(
            tuple(
                (
                    _text(field, value)
                    for field, value in (
                        ("source_authority_id", source_authority_id),
                        ("source_corpus_id", source_corpus_id),
                        ("source_plugin_id", source_plugin_id),
                        ("provider_id", provider_id),
                        ("provider_plugin_id", provider_plugin_id),
                    )
                )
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
            f"%(1)s ORDER BY target_generation DESC OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY"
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
    _require_live_active(connection, current)
    if current.inflight_operation is not None:
        if current.acquisition_generation != exact_acquisition:
            raise RelevanceHostProjectionValidationError(
                "in-flight relevance operation belongs to a stale acquisition."
            )
        if _same_operation_request(
            current.inflight_operation,
            expected_checkpoint_revision=exact_checkpoint,
            expected_target_revision=exact_target,
            operation_id=operation_id,
            operation_kind=exact_kind,
            from_revision=exact_from,
            through_revision=exact_through,
            batch_digest=exact_batch,
        ):
            return current
        raise RelevanceHostProjectionValidationError(
            "another host relevance projection operation is already in flight."
        )
    base = current.base_generation
    if exact_kind is RelevanceHostProjectionOperationKind.SEED:
        if (
            base is None
            or current.checkpoint.revision != 0
            or current.checkpoint.indexed_through_revision != 0
            or (exact_from != 0)
            or (exact_through != base.indexed_through_revision)
            or (exact_batch is not None)
        ):
            raise RelevanceHostProjectionValidationError(
                "seed operation does not match the selected promoted base."
            )
    elif base is not None and current.checkpoint.revision == 0:
        raise RelevanceHostProjectionValidationError(
            "successor relevance projection must seed its promoted base first."
        )
    operation = RelevanceHostProjectionOperation(
        operation_id=operation_id,
        operation_kind=exact_kind,
        opening_acquisition_generation=exact_acquisition,
        opening_checkpoint_revision=exact_checkpoint,
        opening_target_revision=exact_target,
        target_generation_digest=current.target_generation_digest,
        base_generation_digest=None if base is None else base.digest,
        target_corpus_revision=current.checkpoint.target_corpus_revision,
        from_revision=exact_from,
        through_revision=exact_through,
        batch_digest=exact_batch,
        opened_at=exact_now,
    )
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
            "id AND (CASE WHEN CONVERT(varbinary(max),jobs.job_type)=CONVERT(varbinary(max)"
            ",%(19)s) THEN 0 WHEN jobs.job_type IS NULL OR %(19)s IS NULL THEN NULL ELSE 1 "
            "END)=0 AND jobs.state IN ('queued', 'running') )"
        ),
        (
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
            operation.opened_at,
            exact_now,
            current.job_id,
            current.authorization_digest,
            exact_acquisition,
            exact_checkpoint,
            exact_target,
            RELEVANCE_HOST_PROJECTION_JOB_TYPE,
        ),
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
    _require_live_active(connection, current, observed_job=_observed_job)
    if exact_descriptor != current.ranking_descriptor:
        raise RelevanceHostProjectionValidationError(
            "provider ranking descriptor does not match the target generation."
        )
    operation = current.inflight_operation
    if operation is None:
        if _same_settlement(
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
        ):
            return current
        raise RelevanceHostProjectionValidationError(
            "host relevance projection operation is not in flight."
        )
    if (
        operation.operation_id != exact_operation_id
        or operation.operation_kind is not exact_kind
        or operation.batch_digest != exact_batch
    ):
        raise RelevanceHostProjectionValidationError(
            "host relevance projection receipt does not match the in-flight operation."
        )
    if operation.operation_kind is RelevanceHostProjectionOperationKind.SEED:
        base = current.base_generation
        if (
            base is None
            or exact_indexed != base.indexed_through_revision
            or exact_indexed != operation.through_revision
        ):
            raise RelevanceHostProjectionValidationError(
                "seed receipt does not match the selected promoted base."
            )
    elif operation.operation_kind is RelevanceHostProjectionOperationKind.APPLY:
        if exact_indexed != operation.through_revision:
            raise RelevanceHostProjectionValidationError(
                "apply receipt must settle the entire sealed batch."
            )
    elif exact_indexed != current.checkpoint.indexed_through_revision:
        raise RelevanceHostProjectionValidationError(
            "finalize receipt must preserve its sealed indexed-through watermark."
        )
    expected_coverage = (
        RelevanceHostProjectionCoverageState.PARTIAL
        if exact_kind is RelevanceHostProjectionOperationKind.FINALIZE
        and exact_coverage is RelevanceHostProjectionCoverageState.PARTIAL
        else RelevanceHostProjectionCoverageState.COMPLETE
        if exact_indexed == current.checkpoint.target_corpus_revision
        else RelevanceHostProjectionCoverageState.LAGGING
    )
    if exact_coverage is not expected_coverage:
        raise RelevanceHostProjectionValidationError(
            "projection operation coverage does not match its settled watermark."
        )
    prospective = RelevanceHostProjectionCheckpoint(
        revision=exact_checkpoint + 1,
        target_revision=exact_target,
        target_corpus_revision=current.checkpoint.target_corpus_revision,
        indexed_through_revision=exact_indexed,
        coverage=exact_coverage,
        settled_operation_id=operation.operation_id,
        settled_operation_kind=operation.operation_kind,
        settled_batch_digest=operation.batch_digest,
        provider_receipt_digest=exact_receipt,
    )
    readiness = (
        RelevanceHostProjectionReadinessState.DEGRADED
        if exact_coverage is RelevanceHostProjectionCoverageState.PARTIAL
        else RelevanceHostProjectionReadinessState.INDEXING
    )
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
            "AND target_revision = %(14)s AND (CASE WHEN "
            "CONVERT(varbinary(max),inflight_operation_id)=CONVERT(varbinary(max),%(15)s) "
            "THEN 0 WHEN inflight_operation_id IS NULL OR %(15)s IS NULL THEN NULL ELSE 1 "
            "END)=0 AND inflight_operation_kind = %(16)s AND "
            "inflight_target_generation_digest = %(17)s AND "
            "((inflight_base_generation_digest IS NOT NULL AND %(18)s IS NOT NULL AND "
            "inflight_base_generation_digest=%(18)s) OR (inflight_base_generation_digest "
            "IS NULL AND %(18)s IS NULL)) AND ((inflight_batch_digest IS NOT NULL AND "
            "%(19)s IS NOT NULL AND inflight_batch_digest=%(19)s) OR "
            "(inflight_batch_digest IS NULL AND %(19)s IS NULL)) AND EXISTS ( SELECT 1 "
            "FROM jobs WHERE jobs.id = relevance_host_projection_coordination.job_id AND "
            "(CASE WHEN CONVERT(varbinary(max),jobs.job_type)=CONVERT(varbinary(max),%(20)s"
            ") THEN 0 WHEN jobs.job_type IS NULL OR %(20)s IS NULL THEN NULL ELSE 1 END)=0 "
            "AND jobs.state IN ('queued', 'running') )"
        ),
        (
            prospective.revision,
            prospective.indexed_through_revision,
            prospective.coverage.value,
            prospective.settled_operation_id,
            prospective.settled_operation_kind.value,
            prospective.settled_batch_digest,
            prospective.provider_receipt_digest,
            readiness.value,
            exact_now,
            current.job_id,
            current.authorization_digest,
            exact_acquisition,
            exact_checkpoint,
            exact_target,
            operation.operation_id,
            operation.operation_kind.value,
            current.target_generation_digest,
            operation.base_generation_digest,
            operation.batch_digest,
            RELEVANCE_HOST_PROJECTION_JOB_TYPE,
        ),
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
    exact_lifecycle = validate_relevance_host_projection_lifecycle_state(expected_lifecycle_state)
    exact_acquisition = _revision(
        "expected_acquisition_generation", expected_acquisition_generation
    )
    exact_checkpoint = _revision("expected_checkpoint_revision", expected_checkpoint_revision)
    exact_target = _revision("expected_target_revision", expected_target_revision)
    operation = expected_inflight_operation
    if (
        exact_lifecycle is not RelevanceHostProjectionLifecycleState.ACTIVE
        or type(operation) is not RelevanceHostProjectionOperation
        or current.inflight_operation != operation
        or (terminal_provider_outcome not in {"not_committed", "outcome_unknown"})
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
            current.acquisition_generation == exact_acquisition
            and current.checkpoint.revision == exact_checkpoint
            and (current.checkpoint.target_revision == exact_target)
            and (current.terminal_provider_outcome == terminal_provider_outcome)
            and (current.terminal_provider_outcome_digest == outcome_digest)
        ):
            return current
        raise RelevanceHostProjectionValidationError(
            "terminal provider outcome lost its exact fence."
        )
    exact_now = _timestamp("now", now)
    row = mutate_returning(
        connection,
        transactions,
        (
            "UPDATE relevance_host_projection_coordination SET lifecycle_state = %(1)s, "
            "readiness_state = 'unavailable', terminal_provider_outcome = %(2)s, "
            "terminal_provider_outcome_digest = %(3)s, invalidated_at = %(4)s, updated_at "
            "= %(5)s WHERE job_id = %(6)s AND authorization_digest = %(7)s AND "
            "lifecycle_state = 'active' AND acquisition_generation = %(8)s AND "
            "checkpoint_revision = %(9)s AND target_revision = %(10)s AND (CASE WHEN "
            "CONVERT(varbinary(max),inflight_operation_id)=CONVERT(varbinary(max),%(11)s) "
            "THEN 0 WHEN inflight_operation_id IS NULL OR %(11)s IS NULL THEN NULL ELSE 1 "
            "END)=0 AND inflight_operation_kind = %(12)s AND "
            "inflight_opening_acquisition_generation = %(13)s AND "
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
        (
            target_lifecycle.value,
            terminal_provider_outcome,
            outcome_digest,
            exact_now
            if target_lifecycle is RelevanceHostProjectionLifecycleState.INVALIDATED
            else None,
            exact_now,
            current.job_id,
            current.authorization_digest,
            exact_acquisition,
            exact_checkpoint,
            exact_target,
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
        ),
        select=f"SELECT {COLUMNS} FROM relevance_host_projection_coordination WHERE job_id=%(6)s",
        select_bindings=("6",),
    )
    if row is None:
        raise RelevanceHostProjectionValidationError(
            "terminal provider outcome update lost its exact fence."
        )
    return record_from_row(row)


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


def _require_live_active(
    connection: Connection,
    current: RelevanceHostProjectionCoordinationRecord,
    *,
    observed_job=None,
) -> None:
    if current.lifecycle_state is not RelevanceHostProjectionLifecycleState.ACTIVE:
        raise RelevanceHostProjectionValidationError(
            "only active relevance projection coordination can dispatch work."
        )
    if observed_job is not None:
        from branespace.kernel.domain.relevance.host_projection_jobs import (
            require_projection_job_authorization,
        )

        require_projection_job_authorization(current.authorization, observed_job)
        return
    row = native_row(
        connection,
        (
            "SELECT 1 FROM jobs WHERE id = %(1)s AND (CASE WHEN "
            "CONVERT(varbinary(max),job_type)=CONVERT(varbinary(max),%(2)s) THEN 0 WHEN "
            "job_type IS NULL OR %(2)s IS NULL THEN NULL ELSE 1 END)=0 AND state IN "
            "('queued', 'running')"
        ),
        native_bindings((current.job_id, RELEVANCE_HOST_PROJECTION_JOB_TYPE)),
    )
    if row is None:
        raise RelevanceHostProjectionValidationError(
            "host relevance projection Job is no longer live."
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


def _ranking_descriptor(value: object) -> RelevanceHostProjectionRankingDescriptor:
    if type(value) is not RelevanceHostProjectionRankingDescriptor:
        raise RelevanceHostProjectionValidationError(
            "ranking_descriptor must be a RelevanceHostProjectionRankingDescriptor."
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
