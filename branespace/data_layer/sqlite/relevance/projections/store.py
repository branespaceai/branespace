from __future__ import annotations

import re
import sqlite3

from branespace.data_layer.sqlite.relevance.projections import _operations
from branespace.data_layer.sqlite.relevance.projections._records import (
    COLUMN_NAMES,
    COLUMNS,
    QUALIFIED_COLUMNS,
    record_from_row,
)
from branespace.data_layer.sqlite.serialization.json_codec import (
    JsonCodecError,
    decode_json,
    encode_canonical_json,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.relevance.host_projection_jobs import (
    MAX_RELEVANCE_HOST_PROJECTION_REVISION,
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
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
from branespace.kernel.ports.substrate.transactions import TransactionScope

MAX_RELEVANCE_HOST_PROJECTION_RECOVERY_ITEMS = 256

_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_INSERT_PLACEHOLDERS = ",\n".join(f":{name}" for name in COLUMN_NAMES)


class SQLiteRelevanceHostProjectionCoordinationStore:
    """SQLite coordination authority for host-local relevance projections."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        *,
        transactions: SQLiteUnitOfWork | None = None,
    ) -> None:
        self._connection = connection
        self._transactions = transactions

    def create(
        self,
        *,
        scope: TransactionScope,
        authorization: RelevanceHostProjectionJobAuthorization,
        target_corpus_revision: int,
        now: str,
    ) -> RelevanceHostProjectionCoordinationRecord:
        self._require_create_scope(scope)
        exact_authorization = _authorization(authorization)
        exact_target = _revision("target_corpus_revision", target_corpus_revision)
        exact_now = _timestamp("now", now)
        self._require_matching_job(exact_authorization)
        self._require_matching_base(exact_authorization, exact_target)
        payload = exact_authorization.payload
        target_generation = exact_authorization.target_generation
        coverage = (
            RelevanceHostProjectionCoverageState.COMPLETE
            if exact_target == 0
            else RelevanceHostProjectionCoverageState.LAGGING
        )
        values = {
            "job_id": exact_authorization.job_id,
            "authorization_json": encode_canonical_json(dict(payload)),
            "authorization_digest": exact_authorization.digest,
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
            "target_corpus_revision": exact_target,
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
            "created_at": exact_now,
            "updated_at": exact_now,
            "last_acquired_at": None,
            "promotion_reserved_at": None,
            "promoted_at": None,
            "invalidated_at": None,
        }
        try:
            row = self._connection.execute(
                f"""
                INSERT INTO relevance_host_projection_coordination ({COLUMNS})
                VALUES ({_INSERT_PLACEHOLDERS})
                RETURNING {COLUMNS}
                """,
                values,
            ).fetchone()
        except (JsonCodecError, sqlite3.IntegrityError) as exc:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection coordination could not be created."
            ) from exc
        if row is None:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection coordination was not persisted."
            )
        return record_from_row(row)

    def get(self, job_id: str) -> RelevanceHostProjectionCoordinationRecord | None:
        row = self._connection.execute(
            f"""
            SELECT {COLUMNS}
            FROM relevance_host_projection_coordination
            WHERE job_id = ?
            """,
            (_text("job_id", job_id),),
        ).fetchone()
        return None if row is None else record_from_row(row)

    def get_build_for_route(
        self,
        maintenance_route_digest: str,
    ) -> RelevanceHostProjectionCoordinationRecord | None:
        return self._one_route_record(
            maintenance_route_digest,
            states=("active", "promotion_reserved", "outcome_unknown"),
        )

    def get_build_for_source(
        self,
        *,
        source_authority_id: str,
        source_corpus_id: str,
        source_plugin_id: str,
    ) -> RelevanceHostProjectionCoordinationRecord | None:
        return _operations.get_source_build(
            self._connection,
            source_authority_id=source_authority_id,
            source_corpus_id=source_corpus_id,
            source_plugin_id=source_plugin_id,
            states=("active", "promotion_reserved", "outcome_unknown"),
        )

    def get_outcome_unknown_for_source(
        self,
        *,
        source_authority_id: str,
        source_corpus_id: str,
        source_plugin_id: str,
    ) -> RelevanceHostProjectionCoordinationRecord | None:
        return _operations.get_source_build(
            self._connection,
            source_authority_id=source_authority_id,
            source_corpus_id=source_corpus_id,
            source_plugin_id=source_plugin_id,
            states=("outcome_unknown",),
        )

    def get_latest_for_route(
        self,
        maintenance_route_digest: str,
    ) -> RelevanceHostProjectionCoordinationRecord | None:
        return _operations.get_latest_route_generation(
            self._connection,
            maintenance_route_digest=maintenance_route_digest,
        )

    def get_latest_for_source_provider(
        self,
        *,
        source_authority_id: str,
        source_corpus_id: str,
        source_plugin_id: str,
        provider_id: str,
        provider_plugin_id: str,
    ) -> RelevanceHostProjectionCoordinationRecord | None:
        return _operations.get_latest_source_provider_generation(
            self._connection,
            source_authority_id=source_authority_id,
            source_corpus_id=source_corpus_id,
            source_plugin_id=source_plugin_id,
            provider_id=provider_id,
            provider_plugin_id=provider_plugin_id,
        )

    def get_promoted_for_route(
        self,
        maintenance_route_digest: str,
    ) -> RelevanceHostProjectionCoordinationRecord | None:
        return self._one_route_record(
            maintenance_route_digest,
            states=("promoted",),
        )

    def list_recoverable(
        self,
        *,
        limit: int,
    ) -> tuple[RelevanceHostProjectionCoordinationRecord, ...]:
        rows = self._connection.execute(
            f"""
            SELECT jobs.id AS envelope_job_id, {QUALIFIED_COLUMNS}
            FROM jobs
            LEFT JOIN relevance_host_projection_coordination AS coordination
                ON coordination.job_id = jobs.id
            WHERE jobs.job_type = ?
                AND jobs.state IN (?, ?)
                AND NOT EXISTS (
                    SELECT 1
                    FROM relevance_host_projection_coordination AS frozen
                    WHERE frozen.lifecycle_state = 'outcome_unknown'
                        AND frozen.source_authority_id = coordination.source_authority_id
                        AND frozen.source_corpus_id = coordination.source_corpus_id
                        AND json_extract(frozen.authorization_json, '$.source_plugin_id')
                            = json_extract(coordination.authorization_json, '$.source_plugin_id')
                )
            ORDER BY
                coordination.last_acquired_at IS NOT NULL,
                coordination.last_acquired_at,
                jobs.created_at,
                jobs.id
            LIMIT ?
            """,
            (
                RELEVANCE_HOST_PROJECTION_JOB_TYPE,
                JobState.QUEUED.value,
                JobState.RUNNING.value,
                _recovery_limit(limit),
            ),
        ).fetchall()
        records: list[RelevanceHostProjectionCoordinationRecord] = []
        for row in rows:
            if row["job_id"] is None or row["job_id"] != row["envelope_job_id"]:
                raise RelevanceHostProjectionValidationError(
                    "a live host relevance projection Job lacks exact coordination."
                )
            records.append(record_from_row(row))
            self._require_matching_job(records[-1].authorization)
        return tuple(records)

    def acquire(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_lifecycle_state: RelevanceHostProjectionLifecycleState,
        expected_acquisition_generation: int,
        now: str,
    ) -> RelevanceHostProjectionCoordinationRecord:
        exact_state = validate_relevance_host_projection_lifecycle_state(expected_lifecycle_state)
        if exact_state not in {
            RelevanceHostProjectionLifecycleState.ACTIVE,
            RelevanceHostProjectionLifecycleState.PROMOTION_RESERVED,
        }:
            raise RelevanceHostProjectionValidationError(
                "only active or promotion-reserved coordination can be acquired."
            )
        exact_generation = _revision(
            "expected_acquisition_generation", expected_acquisition_generation
        )
        if exact_generation == MAX_RELEVANCE_HOST_PROJECTION_REVISION:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection acquisition generation is exhausted."
            )
        exact_now = _timestamp("now", now)
        row = self._connection.execute(
            f"""
            UPDATE relevance_host_projection_coordination
            SET acquisition_generation = acquisition_generation + 1,
                last_acquired_at = ?,
                updated_at = ?
            WHERE job_id = ?
                AND authorization_digest = ?
                AND lifecycle_state = ?
                AND acquisition_generation = ?
                AND EXISTS (
                    SELECT 1 FROM jobs
                    WHERE jobs.id = relevance_host_projection_coordination.job_id
                        AND jobs.job_type = ?
                        AND jobs.state IN ('queued', 'running')
                )
                AND NOT EXISTS (
                    SELECT 1
                    FROM relevance_host_projection_coordination AS frozen
                    WHERE frozen.lifecycle_state = 'outcome_unknown'
                        AND frozen.source_authority_id =
                            relevance_host_projection_coordination.source_authority_id
                        AND frozen.source_corpus_id =
                            relevance_host_projection_coordination.source_corpus_id
                        AND json_extract(frozen.authorization_json, '$.source_plugin_id')
                            = json_extract(
                                relevance_host_projection_coordination.authorization_json,
                                '$.source_plugin_id'
                            )
                )
            RETURNING {COLUMNS}
            """,
            (
                exact_now,
                exact_now,
                _text("job_id", job_id),
                _digest("authorization_digest", authorization_digest),
                exact_state.value,
                exact_generation,
                RELEVANCE_HOST_PROJECTION_JOB_TYPE,
            ),
        ).fetchone()
        if row is None:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection acquisition lost its lifecycle fence."
            )
        return record_from_row(row)

    def coalesce_target(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_target_revision: int,
        target_corpus_revision: int,
        now: str,
    ) -> RelevanceHostProjectionCoordinationRecord:
        current = self._exact_record(job_id, authorization_digest)
        exact_target_fence = _revision("expected_target_revision", expected_target_revision)
        exact_target = _revision("target_corpus_revision", target_corpus_revision)
        exact_now = _timestamp("now", now)
        if exact_target < current.checkpoint.target_corpus_revision:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection target revision cannot move backwards."
            )
        if exact_target == current.checkpoint.target_corpus_revision:
            if current.checkpoint.target_revision in {
                exact_target_fence,
                exact_target_fence + 1,
            }:
                return current
            raise RelevanceHostProjectionValidationError(
                "host relevance projection target replay lost its exact fence."
            )
        if exact_target_fence == MAX_RELEVANCE_HOST_PROJECTION_REVISION:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection target revision is exhausted."
            )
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
        row = self._connection.execute(
            f"""
            UPDATE relevance_host_projection_coordination
            SET target_revision = target_revision + 1,
                target_corpus_revision = ?,
                coverage_state = ?,
                readiness_state = ?,
                updated_at = ?
            WHERE job_id = ?
                AND authorization_digest = ?
                AND lifecycle_state = 'active'
                AND target_revision = ?
                AND EXISTS (
                    SELECT 1 FROM jobs
                    WHERE jobs.id = relevance_host_projection_coordination.job_id
                        AND jobs.job_type = ?
                        AND jobs.state IN ('queued', 'running')
                )
            RETURNING {COLUMNS}
            """,
            (
                exact_target,
                coverage.value,
                readiness.value,
                exact_now,
                current.job_id,
                current.authorization_digest,
                exact_target_fence,
                RELEVANCE_HOST_PROJECTION_JOB_TYPE,
            ),
        ).fetchone()
        if row is None:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection target coalescing lost its target fence."
            )
        return record_from_row(row)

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
        try:
            return _operations.begin_operation(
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
            )
        except sqlite3.IntegrityError as exc:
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
        try:
            return _operations.advance_checkpoint(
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
            )
        except sqlite3.IntegrityError as exc:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection settlement violated durable coordination."
            ) from exc

    def reserve_promotion(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_acquisition_generation: int,
        expected_checkpoint_revision: int,
        expected_target_revision: int,
        now: str,
    ) -> RelevanceHostProjectionCoordinationRecord:
        current = self._exact_record(job_id, authorization_digest)
        exact_acquisition = _positive_revision(
            "expected_acquisition_generation", expected_acquisition_generation
        )
        exact_checkpoint = _revision("expected_checkpoint_revision", expected_checkpoint_revision)
        exact_target = _revision("expected_target_revision", expected_target_revision)
        exact_now = _timestamp("now", now)
        if current.lifecycle_state is RelevanceHostProjectionLifecycleState.PROMOTION_RESERVED:
            if _promotion_fences_match(
                current,
                acquisition=exact_acquisition,
                checkpoint=exact_checkpoint,
                target=exact_target,
            ):
                return current
            raise RelevanceHostProjectionValidationError(
                "reserved relevance projection does not match the expected fence."
            )
        checkpoint = current.checkpoint
        if (
            checkpoint.coverage is not RelevanceHostProjectionCoverageState.COMPLETE
            or checkpoint.settled_operation_kind
            is not RelevanceHostProjectionOperationKind.FINALIZE
            or checkpoint.provider_receipt_digest is None
            or current.inflight_operation is not None
        ):
            raise RelevanceHostProjectionValidationError(
                "host relevance projection promotion requires a settled finalization."
            )
        row = self._connection.execute(
            f"""
            UPDATE relevance_host_projection_coordination
            SET lifecycle_state = 'promotion_reserved',
                promotion_checkpoint_digest = ?,
                promotion_ranking_descriptor_digest = ?,
                promotion_corpus_revision = target_corpus_revision,
                promotion_reserved_at = ?,
                updated_at = ?
            WHERE job_id = ?
                AND authorization_digest = ?
                AND lifecycle_state = 'active'
                AND acquisition_generation = ?
                AND checkpoint_revision = ?
                AND target_revision = ?
                AND inflight_operation_id IS NULL
                AND settled_operation_kind = 'finalize'
                AND provider_receipt_digest IS NOT NULL
                AND coverage_state = 'complete'
                AND indexed_through_revision = target_corpus_revision
                AND EXISTS (
                    SELECT 1 FROM jobs
                    WHERE jobs.id = relevance_host_projection_coordination.job_id
                        AND jobs.job_type = ?
                        AND jobs.state IN ('queued', 'running')
                )
            RETURNING {COLUMNS}
            """,
            (
                checkpoint.digest,
                current.ranking_descriptor.digest,
                exact_now,
                exact_now,
                current.job_id,
                current.authorization_digest,
                exact_acquisition,
                exact_checkpoint,
                exact_target,
                RELEVANCE_HOST_PROJECTION_JOB_TYPE,
            ),
        ).fetchone()
        if row is None:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection reservation lost its exact fence."
            )
        return record_from_row(row)

    def promote(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_acquisition_generation: int,
        expected_checkpoint_revision: int,
        expected_target_revision: int,
        now: str,
    ) -> RelevanceHostProjectionCoordinationRecord:
        current = self._exact_record(job_id, authorization_digest)
        exact_acquisition = _positive_revision(
            "expected_acquisition_generation", expected_acquisition_generation
        )
        exact_checkpoint = _revision("expected_checkpoint_revision", expected_checkpoint_revision)
        exact_target = _revision("expected_target_revision", expected_target_revision)
        exact_now = _timestamp("now", now)
        if current.lifecycle_state is RelevanceHostProjectionLifecycleState.PROMOTED:
            if _promotion_fences_match(
                current,
                acquisition=exact_acquisition,
                checkpoint=exact_checkpoint,
                target=exact_target,
            ):
                return current
            raise RelevanceHostProjectionValidationError(
                "promoted relevance projection does not match the expected fence."
            )
        if current.lifecycle_state is not RelevanceHostProjectionLifecycleState.PROMOTION_RESERVED:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection must reserve promotion first."
            )
        self._connection.execute("SAVEPOINT relevance_host_projection_promote")
        try:
            self._connection.execute(
                """
                UPDATE relevance_host_projection_coordination
                SET lifecycle_state = 'invalidated',
                    readiness_state = 'unavailable',
                    invalidated_at = ?,
                    updated_at = ?
                WHERE lifecycle_state = 'promoted'
                    AND source_authority_id = ?
                    AND source_corpus_id = ?
                    AND json_extract(authorization_json, '$.source_plugin_id') = ?
                    AND job_id != ?
                """,
                (
                    exact_now,
                    exact_now,
                    current.authorization.payload["source_authority_id"],
                    current.authorization.payload["source_corpus_id"],
                    current.authorization.payload["source_plugin_id"],
                    current.job_id,
                ),
            )
            row = self._connection.execute(
                f"""
                UPDATE relevance_host_projection_coordination
                SET lifecycle_state = 'promoted',
                    readiness_state = 'ready',
                    promoted_at = ?,
                    updated_at = ?
                WHERE job_id = ?
                    AND authorization_digest = ?
                    AND lifecycle_state = 'promotion_reserved'
                    AND acquisition_generation = ?
                    AND checkpoint_revision = ?
                    AND target_revision = ?
                    AND EXISTS (
                        SELECT 1 FROM jobs
                        WHERE jobs.id = relevance_host_projection_coordination.job_id
                            AND jobs.job_type = ?
                            AND jobs.state IN ('queued', 'running')
                    )
                RETURNING {COLUMNS}
                """,
                (
                    exact_now,
                    exact_now,
                    current.job_id,
                    current.authorization_digest,
                    exact_acquisition,
                    exact_checkpoint,
                    exact_target,
                    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
                ),
            ).fetchone()
            if row is None:
                raise RelevanceHostProjectionValidationError(
                    "host relevance projection promotion lost its exact fence."
                )
            record = record_from_row(row)
            self._connection.execute("RELEASE SAVEPOINT relevance_host_projection_promote")
            return record
        except Exception:
            self._connection.execute("ROLLBACK TO SAVEPOINT relevance_host_projection_promote")
            self._connection.execute("RELEASE SAVEPOINT relevance_host_projection_promote")
            raise

    def invalidate(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_lifecycle_state: RelevanceHostProjectionLifecycleState,
        expected_acquisition_generation: int,
        expected_checkpoint_revision: int,
        expected_target_revision: int,
        now: str,
    ) -> RelevanceHostProjectionCoordinationRecord:
        current = self._exact_record(job_id, authorization_digest)
        exact_state = validate_relevance_host_projection_lifecycle_state(expected_lifecycle_state)
        exact_acquisition = _revision(
            "expected_acquisition_generation", expected_acquisition_generation
        )
        exact_checkpoint = _revision("expected_checkpoint_revision", expected_checkpoint_revision)
        exact_target = _revision("expected_target_revision", expected_target_revision)
        exact_now = _timestamp("now", now)
        if current.lifecycle_state is RelevanceHostProjectionLifecycleState.INVALIDATED:
            if (
                current.acquisition_generation == exact_acquisition
                and current.checkpoint.revision == exact_checkpoint
                and current.checkpoint.target_revision == exact_target
            ):
                return current
            raise RelevanceHostProjectionValidationError(
                "invalidated relevance projection does not match the expected fence."
            )
        if current.inflight_operation is not None:
            raise RelevanceHostProjectionValidationError(
                "in-flight relevance projection requires an exact recovery outcome."
            )
        row = self._connection.execute(
            f"""
            UPDATE relevance_host_projection_coordination
            SET lifecycle_state = 'invalidated',
                readiness_state = 'unavailable',
                invalidated_at = ?,
                updated_at = ?
            WHERE job_id = ?
                AND authorization_digest = ?
                AND lifecycle_state = ?
                AND acquisition_generation = ?
                AND checkpoint_revision = ?
                AND target_revision = ?
                AND inflight_operation_id IS NULL
            RETURNING {COLUMNS}
            """,
            (
                exact_now,
                exact_now,
                current.job_id,
                current.authorization_digest,
                exact_state.value,
                exact_acquisition,
                exact_checkpoint,
                exact_target,
            ),
        ).fetchone()
        if row is None:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection invalidation lost its exact fence."
            )
        return record_from_row(row)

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
        return _operations.record_terminal_provider_recovery_outcome(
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
        return _operations.record_terminal_provider_recovery_outcome(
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
        )

    def _one_route_record(
        self,
        maintenance_route_digest: str,
        *,
        states: tuple[str, ...],
    ) -> RelevanceHostProjectionCoordinationRecord | None:
        exact_route = _digest("maintenance_route_digest", maintenance_route_digest)
        placeholders = ", ".join("?" for _ in states)
        rows = self._connection.execute(
            f"""
            SELECT {COLUMNS}
            FROM relevance_host_projection_coordination
            WHERE maintenance_route_digest = ?
                AND lifecycle_state IN ({placeholders})
            ORDER BY job_id
            LIMIT 2
            """,
            (exact_route, *states),
        ).fetchall()
        if len(rows) > 1:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection route has ambiguous durable coordination."
            )
        return None if not rows else record_from_row(rows[0])

    def _exact_record(
        self,
        job_id: str,
        authorization_digest: str,
    ) -> RelevanceHostProjectionCoordinationRecord:
        record = self.get(_text("job_id", job_id))
        if record is None or record.authorization_digest != _digest(
            "authorization_digest", authorization_digest
        ):
            raise RelevanceHostProjectionValidationError(
                "host relevance projection coordination does not match its authorization."
            )
        return record

    def _require_matching_job(
        self,
        authorization: RelevanceHostProjectionJobAuthorization,
    ) -> None:
        row = self._connection.execute(
            """
            SELECT job_type, state, payload_json
            FROM jobs
            WHERE id = ?
            """,
            (authorization.job_id,),
        ).fetchone()
        if (
            row is None
            or row["job_type"] != RELEVANCE_HOST_PROJECTION_JOB_TYPE
            or row["state"] not in {JobState.QUEUED.value, JobState.RUNNING.value}
        ):
            raise RelevanceHostProjectionValidationError(
                "host relevance projection authorization requires its exact nonterminal Job."
            )
        try:
            metadata = RelevanceHostProjectionJobMetadata.from_payload(
                decode_json(row["payload_json"])
            )
        except (JsonCodecError, RelevanceHostProjectionValidationError) as exc:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection Job metadata is invalid."
            ) from exc
        expected = RelevanceHostProjectionJobAuthorization.from_metadata(
            job_id=authorization.job_id,
            metadata=metadata,
        )
        if expected.payload != authorization.payload:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection Job metadata does not match authorization."
            )

    def _require_create_scope(self, scope: TransactionScope) -> None:
        if self._transactions is None:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection store is not configured for atomic creation."
            )
        self._transactions.require_active_for_connection(
            scope,
            connection=self._connection,
        )

    def _require_matching_base(
        self,
        authorization: RelevanceHostProjectionJobAuthorization,
        target_corpus_revision: int,
    ) -> None:
        base = authorization.base_generation
        if base is None:
            return
        row = self._connection.execute(
            f"""
            SELECT {COLUMNS}
            FROM relevance_host_projection_coordination
            WHERE job_id = ?
                AND lifecycle_state = 'promoted'
            """,
            (base.job_id,),
        ).fetchone()
        if row is None:
            raise RelevanceHostProjectionValidationError(
                "base relevance generation is not currently Core-promoted."
            )
        record = record_from_row(row)
        if (
            record.as_promoted_base_generation() != base
            or base.maintenance_route_digest != authorization.payload["maintenance_route_digest"]
            or base.projection_space_digest
            != authorization.target_generation.projection_space_digest
            or base.indexed_through_revision > target_corpus_revision
        ):
            raise RelevanceHostProjectionValidationError(
                "base relevance generation does not match the successor authorization."
            )


def _promotion_fences_match(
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
        and record.checkpoint.target_revision == target
        and promotion is not None
        and promotion
        == RelevanceHostProjectionPromotionMetadata(
            target_generation_digest=record.target_generation_digest,
            ranking_descriptor_digest=record.ranking_descriptor.digest,
            checkpoint_digest=record.checkpoint.digest,
            corpus_revision=record.checkpoint.target_corpus_revision,
            reserved_at=promotion.reserved_at,
            promoted_at=promotion.promoted_at,
        )
    )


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
