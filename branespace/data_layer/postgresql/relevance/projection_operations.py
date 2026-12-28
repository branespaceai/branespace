from __future__ import annotations

from psycopg import Connection

from branespace.data_layer.common.relevance.current import operation_bindings
from branespace.data_layer.common.relevance.current.projection_checks import (
    _digest,
    _text,
    source_provider_values,
)
from branespace.data_layer.postgresql.relevance.projection_records import (
    COLUMNS,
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
    connection: Connection,
    maintenance_route_digest: str,
    *,
    states: tuple[str, ...],
) -> RelevanceHostProjectionCoordinationRecord | None:
    placeholders = ", ".join("%s" for _ in states)
    rows = connection.execute(
        f"""
        SELECT {COLUMNS} FROM relevance_host_projection_coordination
        WHERE maintenance_route_digest = %s AND lifecycle_state IN ({placeholders})
            AND NOT EXISTS (
                SELECT 1 FROM relevance_host_projection_abandonments AS abandoned
                WHERE abandoned.job_id = relevance_host_projection_coordination.job_id
            )
        ORDER BY job_id LIMIT 2
        """,
        (_digest("maintenance_route_digest", maintenance_route_digest), *states),
    ).fetchall()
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
    placeholders = ", ".join("%s" for _ in states)
    rows = connection.execute(
        f"""
        SELECT {COLUMNS}
        FROM relevance_host_projection_coordination
        WHERE source_authority_id = %s
            AND source_corpus_id = %s
            AND (authorization_json::jsonb #>> '{{source_plugin_id}}' COLLATE "C") = %s
            AND lifecycle_state IN ({placeholders})
            AND NOT EXISTS (
                SELECT 1 FROM relevance_host_projection_abandonments AS abandoned
                WHERE abandoned.job_id = relevance_host_projection_coordination.job_id
            )
        ORDER BY job_id
        LIMIT 2
        """,
        (
            _text("source_authority_id", source_authority_id),
            _text("source_corpus_id", source_corpus_id),
            _text("source_plugin_id", source_plugin_id),
            *states,
        ),
    ).fetchall()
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
    plugin = _text("source_plugin_id", source_plugin_id)
    row = connection.execute(
        f"""
        SELECT {COLUMNS} FROM relevance_host_projection_coordination
        WHERE (authorization_json::jsonb #>> '{{source_plugin_id}}' COLLATE "C") = %s
            AND (md5(authorization_json::jsonb #>> '{{source_plugin_id}}') COLLATE "C") = md5(%s)
            AND (%s::text IS NULL OR source_authority_id = %s)
            AND (%s::text IS NULL OR source_corpus_id = %s)
        ORDER BY coordination_sequence DESC LIMIT 1
        """,
        (
            plugin,
            plugin,
            source_authority_id,
            source_authority_id,
            source_corpus_id,
            source_corpus_id,
        ),
    ).fetchone()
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
    row = connection.execute(
        f"""
        SELECT {COLUMNS}
        FROM relevance_host_projection_coordination
        WHERE source_authority_id = %s
            AND source_corpus_id = %s
            AND (authorization_json::jsonb #>> '{{source_plugin_id}}' COLLATE "C") = %s
            AND provider_id = %s
            AND provider_plugin_id = %s
        ORDER BY target_generation DESC
        LIMIT 1
        """,
        source_provider_values(
            source_authority_id, source_corpus_id, source_plugin_id, provider_id, provider_plugin_id
        ),
    ).fetchone()
    return None if row is None else record_from_row(row)


def get_latest_route_generation(
    connection: Connection,
    *,
    maintenance_route_digest: str,
) -> RelevanceHostProjectionCoordinationRecord | None:
    row = connection.execute(
        f"""
        SELECT {COLUMNS}
        FROM relevance_host_projection_coordination
        WHERE maintenance_route_digest = %s
        ORDER BY target_generation DESC
        LIMIT 1
        """,
        (_digest("maintenance_route_digest", maintenance_route_digest),),
    ).fetchone()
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
    row = connection.execute(
        f"""
        UPDATE relevance_host_projection_coordination
        SET inflight_operation_id = %s,
            inflight_operation_kind = %s,
            inflight_opening_acquisition_generation = %s,
            inflight_opening_checkpoint_revision = %s,
            inflight_opening_target_revision = %s,
            inflight_target_generation_digest = %s,
            inflight_base_generation_digest = %s,
            inflight_target_corpus_revision = %s,
            inflight_from_revision = %s,
            inflight_through_revision = %s,
            inflight_batch_digest = %s,
            inflight_opened_at = %s,
            updated_at = %s
        WHERE job_id = %s
            AND authorization_digest = %s
            AND lifecycle_state = 'active'
            AND acquisition_generation = %s
            AND checkpoint_revision = %s
            AND target_revision = %s
            AND inflight_operation_id IS NULL
            AND EXISTS (
                SELECT 1 FROM jobs
                WHERE jobs.id = relevance_host_projection_coordination.job_id
                    AND jobs.job_type = %s
                    AND jobs.state IN ('queued', 'running')
            )
        RETURNING {COLUMNS}
        """,
        values,
    ).fetchone()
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
    row = connection.execute(
        f"""
        UPDATE relevance_host_projection_coordination
        SET checkpoint_revision = %s,
            indexed_through_revision = %s,
            coverage_state = %s,
            settled_operation_id = %s,
            settled_operation_kind = %s,
            settled_batch_digest = %s,
            provider_receipt_digest = %s,
            readiness_state = %s,
            inflight_operation_id = NULL,
            inflight_operation_kind = NULL,
            inflight_opening_acquisition_generation = NULL,
            inflight_opening_checkpoint_revision = NULL,
            inflight_opening_target_revision = NULL,
            inflight_target_generation_digest = NULL,
            inflight_base_generation_digest = NULL,
            inflight_target_corpus_revision = NULL,
            inflight_from_revision = NULL,
            inflight_through_revision = NULL,
            inflight_batch_digest = NULL,
            inflight_opened_at = NULL,
            updated_at = %s
        WHERE job_id = %s
            AND authorization_digest = %s
            AND lifecycle_state = 'active'
            AND acquisition_generation = %s
            AND checkpoint_revision = %s
            AND target_revision = %s
            AND inflight_operation_id = %s
            AND inflight_operation_kind = %s
            AND inflight_target_generation_digest = %s
            AND inflight_base_generation_digest IS NOT DISTINCT FROM %s
            AND inflight_batch_digest IS NOT DISTINCT FROM %s
            AND EXISTS (
                SELECT 1 FROM jobs
                WHERE jobs.id = relevance_host_projection_coordination.job_id
                    AND jobs.job_type = %s
                    AND jobs.state IN ('queued', 'running')
            )
        RETURNING {COLUMNS}
        """,
        values,
    ).fetchone()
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
    row = connection.execute(
        f"""
        UPDATE relevance_host_projection_coordination
        SET lifecycle_state = %s,
            readiness_state = 'unavailable',
            terminal_provider_outcome = %s,
            terminal_provider_outcome_digest = %s,
            invalidated_at = %s,
            updated_at = %s
        WHERE job_id = %s
            AND authorization_digest = %s
            AND lifecycle_state = 'active'
            AND acquisition_generation = %s
            AND checkpoint_revision = %s
            AND target_revision = %s
            AND inflight_operation_id = %s
            AND inflight_operation_kind = %s
            AND inflight_opening_acquisition_generation = %s
            AND inflight_opening_checkpoint_revision = %s
            AND inflight_opening_target_revision = %s
            AND inflight_target_generation_digest = %s
            AND inflight_base_generation_digest IS NOT DISTINCT FROM %s
            AND inflight_target_corpus_revision = %s
            AND inflight_from_revision = %s
            AND inflight_through_revision = %s
            AND inflight_batch_digest IS NOT DISTINCT FROM %s
            AND terminal_provider_outcome IS NULL
            AND terminal_provider_outcome_digest IS NULL
        RETURNING {COLUMNS}
        """,
        values,
    ).fetchone()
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
    row = connection.execute(
        """
        SELECT 1
        FROM jobs
        WHERE id = %s
            AND job_type = %s
            AND state IN ('queued', 'running')
        """,
        (current.job_id, RELEVANCE_HOST_PROJECTION_JOB_TYPE),
    ).fetchone()
    if row is None:
        raise RelevanceHostProjectionValidationError(
            "host relevance projection Job is no longer live."
        )
