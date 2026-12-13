import heapq
from contextlib import closing

from pyodbc import Connection, IntegrityError

from branespace.data_layer.common.relevance.commands import automatic_recovery as recovery
from branespace.data_layer.common.relevance.current.projection_checks import (
    _authorization,
    _digest,
    _positive_revision,
    _recovery_limit,
    _revision,
    _text,
    _timestamp,
)
from branespace.data_layer.common.relevance.current.projection_checks import (
    promotion_fences_match as _promotion_fences_match,
)
from branespace.data_layer.sqlserver.database.mutations import mutate_returning
from branespace.data_layer.sqlserver.database.statements import execute as native_execute
from branespace.data_layer.sqlserver.database.statements import iter_rows
from branespace.data_layer.sqlserver.database.statements import numbered_bindings as native_bindings
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.relevance import projection_bases as _bases
from branespace.data_layer.sqlserver.relevance import projection_operations as _operations
from branespace.data_layer.sqlserver.relevance.projection_records import (
    COLUMNS,
    QUALIFIED_COLUMNS,
    JsonCodecError,
    decode_json,
    encode_canonical_json,
    list_unresolved_operational_records,
    record_from_row,
)
from branespace.data_layer.sqlserver.relevance.projection_writes import (
    insert_projection,
    projection_write,
)
from branespace.data_layer.sqlserver.relevance.source_settings import read_source_settings_at_job
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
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
    RelevanceHostProjectionRankingDescriptor,
    RelevanceHostProjectionReadinessState,
    RelevanceHostProjectionValidationError,
    validate_relevance_host_projection_lifecycle_state,
)
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope


class SQLServerRelevanceHostProjectionCoordinationStore:
    """SQLServer coordination authority for host-local relevance projections."""

    def list_unresolved_operational_records(self, *, after_job_id="", limit=100):
        return list_unresolved_operational_records(
            self._connection, after_job_id=after_job_id, limit=limit
        )

    def automatic_recovery_available(self, record):
        return recovery.automatic_recovery_available(self, dialect="sqlserver", record=record)

    def claim_automatic_recovery(self, *, scope, record):
        return recovery.claim_automatic_recovery(
            self, dialect="sqlserver", scope=scope, record=record
        )

    def append_abandonment(
        self,
        *,
        scope,
        record,
        failure_id,
        failure_revision,
        request_digest,
        provider_receipt_digest,
        provider_runtime_artifact_digest,
        automatic_recovery_claim_id=None,
    ):
        from .abandonments import append_abandonment

        return append_abandonment(
            self._connection,
            transactions=self._transactions,
            scope=scope,
            record=record,
            failure_id=failure_id,
            failure_revision=failure_revision,
            request_digest=request_digest,
            provider_receipt_digest=provider_receipt_digest,
            provider_runtime_artifact_digest=provider_runtime_artifact_digest,
            automatic_recovery_claim_id=automatic_recovery_claim_id,
        )

    def read_abandonment(self, record):
        from .abandonments import read_abandonment

        return read_abandonment(self._connection, record, transactions=self._transactions)

    def source_settings_at_job(self, *, job, source_plugin_id):
        return read_source_settings_at_job(
            self._connection,
            transactions=self._transactions,
            job=job,
            source_plugin_id=source_plugin_id,
        )

    def __init__(self, connection: Connection, *, transactions: SQLServerUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    @projection_write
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
            row = insert_projection(self._connection, self._transactions, values)
        except (JsonCodecError, IntegrityError) as exc:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection coordination could not be created."
            ) from exc
        if row is None:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection coordination was not persisted."
            )
        return record_from_row(row)

    def get(self, job_id: str) -> RelevanceHostProjectionCoordinationRecord | None:
        row = native_row(
            self._connection,
            f"SELECT {COLUMNS} FROM relevance_host_projection_coordination WHERE job_id = %(1)s",
            native_bindings((_text("job_id", job_id),)),
        )
        return None if row is None else record_from_row(row)

    def get_build_for_route(
        self, maintenance_route_digest: str
    ) -> RelevanceHostProjectionCoordinationRecord | None:
        return _operations.get_route_record(
            self._connection,
            maintenance_route_digest,
            states=("active", "promotion_reserved", "outcome_unknown"),
        )

    def get_build_for_source(
        self, *, source_authority_id: str, source_corpus_id: str, source_plugin_id: str
    ) -> RelevanceHostProjectionCoordinationRecord | None:
        return _operations.get_source_build(
            self._connection,
            source_authority_id=source_authority_id,
            source_corpus_id=source_corpus_id,
            source_plugin_id=source_plugin_id,
            states=("active", "promotion_reserved", "outcome_unknown"),
        )

    def get_outcome_unknown_for_source(
        self, *, source_authority_id: str, source_corpus_id: str, source_plugin_id: str
    ) -> RelevanceHostProjectionCoordinationRecord | None:
        return _operations.get_source_build(
            self._connection,
            source_authority_id=source_authority_id,
            source_corpus_id=source_corpus_id,
            source_plugin_id=source_plugin_id,
            states=("outcome_unknown",),
        )

    def get_latest_for_route(
        self, maintenance_route_digest: str
    ) -> RelevanceHostProjectionCoordinationRecord | None:
        return _operations.get_latest_route_generation(
            self._connection, maintenance_route_digest=maintenance_route_digest
        )

    def get_latest_for_source(
        self,
        *,
        source_plugin_id: str,
        source_authority_id: str | None = None,
        source_corpus_id: str | None = None,
    ) -> RelevanceHostProjectionCoordinationRecord | None:
        return _operations.get_latest_source_generation(
            self._connection,
            source_plugin_id=source_plugin_id,
            source_authority_id=source_authority_id,
            source_corpus_id=source_corpus_id,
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
        self, maintenance_route_digest: str
    ) -> RelevanceHostProjectionCoordinationRecord | None:
        return _operations.get_route_record(
            self._connection, maintenance_route_digest, states=("promoted",)
        )

    def get_promoted_for_source(
        self,
        *,
        source_authority_id: str,
        source_corpus_id: str,
        source_plugin_id: str,
        provider_id: str,
        provider_plugin_id: str,
    ) -> RelevanceHostProjectionCoordinationRecord | None:
        return _bases.get_promoted_source_generation(
            self._connection,
            source_authority_id=source_authority_id,
            source_corpus_id=source_corpus_id,
            source_plugin_id=source_plugin_id,
            provider_id=provider_id,
            provider_plugin_id=provider_plugin_id,
        )

    def list_recoverable(
        self, *, limit: int
    ) -> tuple[RelevanceHostProjectionCoordinationRecord, ...]:
        exact_limit = _recovery_limit(limit)
        with closing(
            iter_rows(
                self._connection,
                (
                    f"SELECT jobs.id AS envelope_job_id, jobs.created_at AS "
                    f"envelope_created_at, "
                    f"{QUALIFIED_COLUMNS}"
                    f" FROM jobs LEFT JOIN relevance_host_projection_coordination coordination "
                    f"ON coordination.job_id = jobs.id WHERE (CASE WHEN "
                    f"CONVERT(varbinary(max),jobs.job_type)=CONVERT(varbinary(max),%(1)s) THEN "
                    f"0 WHEN jobs.job_type IS NULL OR %(1)s IS NULL THEN NULL ELSE 1 END)=0 AND "
                    f"jobs.state IN (%(2)s, %(3)s) AND NOT EXISTS ( SELECT 1 FROM "
                    f"relevance_host_projection_abandonments abandoned WHERE abandoned.job_id = "
                    f"jobs.id ) AND NOT EXISTS ( SELECT 1 FROM "
                    f"relevance_host_projection_coordination frozen WHERE "
                    f"frozen.source_coordinate_key=coordination.source_coordinate_key AND "
                    f"frozen.lifecycle_state = 'outcome_unknown' AND NOT EXISTS ( SELECT 1 FROM "
                    f"relevance_host_projection_abandonments abandoned WHERE abandoned.job_id = "
                    f"frozen.job_id ) AND (CASE WHEN CONVERT(varbinary(max),frozen.source_author"
                    f"ity_id)=CONVERT(varbinary(max),coordination.source_authority_id) THEN 0 "
                    f"WHEN frozen.source_authority_id IS NULL OR "
                    f"coordination.source_authority_id IS NULL THEN NULL ELSE 1 END)=0 AND "
                    f"(CASE WHEN CONVERT(varbinary(max),frozen.source_corpus_id)=CONVERT(varbina"
                    f"ry(max),coordination.source_corpus_id) THEN 0 WHEN "
                    f"frozen.source_corpus_id IS NULL OR coordination.source_corpus_id IS NULL "
                    f"THEN NULL ELSE 1 END)=0 AND (CASE WHEN "
                    f"CONVERT(varbinary(max),([__core__].core_json_scalar(frozen.authorization_j"
                    f"son,N'$',N'source_plugin_id',N'1') COLLATE "
                    f"Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),([__core__].core_jso"
                    f"n_scalar(coordination.authorization_json,N'$',N'source_plugin_id',N'1') "
                    f"COLLATE Latin1_General_100_BIN2_UTF8)) THEN 0 WHEN "
                    f"([__core__].core_json_scalar(frozen.authorization_json,N'$',N'source_plugi"
                    f"n_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8) IS NULL OR "
                    f"([__core__].core_json_scalar(coordination.authorization_json,N'$',N'source"
                    f"_plugin_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8) IS NULL THEN NULL "
                    f"ELSE 1 END)=0 )"
                ),
                {
                    "1": RELEVANCE_HOST_PROJECTION_JOB_TYPE,
                    "2": JobState.QUEUED.value,
                    "3": JobState.RUNNING.value,
                },
            )
        ) as candidates:
            rows = heapq.nsmallest(
                exact_limit,
                candidates,
                key=lambda record: (
                    record["last_acquired_at"] is not None,
                    record["last_acquired_at"] or "",
                    record["envelope_created_at"],
                    record["envelope_job_id"],
                ),
            )
        records: list[RelevanceHostProjectionCoordinationRecord] = []
        for row in rows:
            if row["job_id"] is None or row["job_id"] != row["envelope_job_id"]:
                raise RelevanceHostProjectionValidationError(
                    "a live host relevance projection Job lacks exact coordination."
                )
            records.append(record_from_row(row))
            self._require_matching_job(records[-1].authorization)
        return tuple(records)

    @projection_write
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
        row = mutate_returning(
            self._connection,
            self._transactions,
            (
                "UPDATE relevance_host_projection_coordination SET acquisition_generation "
                "= acquisition_generation + 1, last_acquired_at = %(1)s, updated_at = "
                "%(2)s WHERE job_id = %(3)s AND authorization_digest = %(4)s AND "
                "lifecycle_state = %(5)s AND acquisition_generation = %(6)s AND EXISTS ( "
                "SELECT 1 FROM jobs WHERE jobs.id = relevance_host_projection_coordination."
                "job_id AND (CASE WHEN CONVERT(varbinary(max),jobs.job_type)=CONVERT(varbin"
                "ary(max),%(7)s) THEN 0 WHEN jobs.job_type IS NULL OR %(7)s IS NULL THEN "
                "NULL ELSE 1 END)=0 AND jobs.state IN ('queued', 'running') ) AND NOT "
                "EXISTS ( SELECT 1 FROM relevance_host_projection_coordination frozen "
                "WHERE frozen.source_coordinate_key="
                "relevance_host_projection_coordination.source_coordinate_key AND "
                "frozen.lifecycle_state = 'outcome_unknown' AND NOT EXISTS ( SELECT "
                "1 FROM relevance_host_projection_abandonments abandoned WHERE "
                "abandoned.job_id = frozen.job_id ) AND (CASE WHEN "
                "CONVERT(varbinary(max),frozen.source_authority_id)=CONVERT(varbinary(max),"
                "relevance_host_projection_coordination.source_authority_id) THEN 0 WHEN "
                "frozen.source_authority_id IS NULL OR relevance_host_projection_coordinati"
                "on.source_authority_id IS NULL THEN NULL ELSE 1 END)=0 AND (CASE WHEN "
                "CONVERT(varbinary(max),frozen.source_corpus_id)=CONVERT(varbinary(max),rel"
                "evance_host_projection_coordination.source_corpus_id) THEN 0 WHEN "
                "frozen.source_corpus_id IS NULL OR relevance_host_projection_coordination."
                "source_corpus_id IS NULL THEN NULL ELSE 1 END)=0 AND (CASE WHEN "
                "CONVERT(varbinary(max),([__core__].core_json_scalar(frozen.authorization_j"
                "son,N'$',N'source_plugin_id',N'1') COLLATE "
                "Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),([__core__].core_jso"
                "n_scalar(relevance_host_projection_coordination.authorization_json,N'$',N'"
                "source_plugin_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8)) THEN 0 "
                "WHEN ([__core__].core_json_scalar(frozen.authorization_json,N'$',N'source_"
                "plugin_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8) IS NULL OR "
                "([__core__].core_json_scalar(relevance_host_projection_coordination.author"
                "ization_json,N'$',N'source_plugin_id',N'1') COLLATE "
                "Latin1_General_100_BIN2_UTF8) IS NULL THEN NULL ELSE 1 END)=0 )"
            ),
            (
                exact_now,
                exact_now,
                _text("job_id", job_id),
                _digest("authorization_digest", authorization_digest),
                exact_state.value,
                exact_generation,
                RELEVANCE_HOST_PROJECTION_JOB_TYPE,
            ),
            select=f"SELECT {COLUMNS} FROM relevance_host_projection_coordination WHERE job_id=%(3)s",
            select_bindings=("3",),
        )
        if row is None:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection acquisition lost its lifecycle fence."
            )
        return record_from_row(row)

    @projection_write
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
            if current.checkpoint.target_revision in {exact_target_fence, exact_target_fence + 1}:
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
        row = mutate_returning(
            self._connection,
            self._transactions,
            (
                "UPDATE relevance_host_projection_coordination SET target_revision = "
                "target_revision + 1, target_corpus_revision = %(1)s, coverage_state = "
                "%(2)s, readiness_state = %(3)s, updated_at = %(4)s WHERE job_id = %(5)s "
                "AND authorization_digest = %(6)s AND lifecycle_state = 'active' AND "
                "target_revision = %(7)s AND EXISTS ( SELECT 1 FROM jobs WHERE jobs.id = "
                "relevance_host_projection_coordination.job_id AND (CASE WHEN "
                "CONVERT(varbinary(max),jobs.job_type)=CONVERT(varbinary(max),%(8)s) THEN "
                "0 WHEN jobs.job_type IS NULL OR %(8)s IS NULL THEN NULL ELSE 1 END)=0 AND "
                "jobs.state IN ('queued', 'running') )"
            ),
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
            select=f"SELECT {COLUMNS} FROM relevance_host_projection_coordination WHERE job_id=%(5)s",
            select_bindings=("5",),
        )
        if row is None:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection target coalescing lost its target fence."
            )
        return record_from_row(row)

    @projection_write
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
                transactions=self._transactions,
            )
        except IntegrityError as exc:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection operation violated durable coordination."
            ) from exc

    @projection_write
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
                transactions=self._transactions,
            )
        except IntegrityError as exc:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection settlement violated durable coordination."
            ) from exc

    @projection_write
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
            or (current.inflight_operation is not None)
        ):
            raise RelevanceHostProjectionValidationError(
                "host relevance projection promotion requires a settled finalization."
            )
        row = mutate_returning(
            self._connection,
            self._transactions,
            (
                "UPDATE relevance_host_projection_coordination SET lifecycle_state = "
                "'promotion_reserved', promotion_checkpoint_digest = %(1)s, "
                "promotion_ranking_descriptor_digest = %(2)s, promotion_corpus_revision = "
                "target_corpus_revision, promotion_reserved_at = %(3)s, updated_at = %(4)s "
                "WHERE job_id = %(5)s AND authorization_digest = %(6)s AND lifecycle_state "
                "= 'active' AND acquisition_generation = %(7)s AND checkpoint_revision = "
                "%(8)s AND target_revision = %(9)s AND inflight_operation_id IS NULL AND "
                "settled_operation_kind = 'finalize' AND provider_receipt_digest IS NOT "
                "NULL AND coverage_state = 'complete' AND indexed_through_revision = "
                "target_corpus_revision AND EXISTS ( SELECT 1 FROM jobs WHERE jobs.id = "
                "relevance_host_projection_coordination.job_id AND (CASE WHEN "
                "CONVERT(varbinary(max),jobs.job_type)=CONVERT(varbinary(max),%(10)s) THEN "
                "0 WHEN jobs.job_type IS NULL OR %(10)s IS NULL THEN NULL ELSE 1 END)=0 "
                "AND jobs.state IN ('queued', 'running') )"
            ),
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
            select=f"SELECT {COLUMNS} FROM relevance_host_projection_coordination WHERE job_id=%(5)s",
            select_bindings=("5",),
        )
        if row is None:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection reservation lost its exact fence."
            )
        return record_from_row(row)

    @projection_write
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
        with self._transactions.savepoint():
            native_execute(
                self._connection,
                (
                    "UPDATE relevance_host_projection_coordination SET lifecycle_state = "
                    "'invalidated', readiness_state = 'unavailable', invalidated_at = "
                    "%(1)s, updated_at = %(2)s WHERE lifecycle_state = 'promoted' AND "
                    "source_coordinate_key=[__core__].core_scoped_grant_coordinate("
                    "%(3)s,%(4)s,%(5)s,N'relevance.projection.source',N'v1') AND "
                    "(CASE WHEN CONVERT(varbinary(max),source_authority_id)=CONVERT(varbina"
                    "ry(max),%(3)s) THEN 0 WHEN source_authority_id IS NULL OR %(3)s IS "
                    "NULL THEN NULL ELSE 1 END)=0 AND (CASE WHEN "
                    "CONVERT(varbinary(max),source_corpus_id)=CONVERT(varbinary(max),%(4)s)"
                    " THEN 0 WHEN source_corpus_id IS NULL OR %(4)s IS NULL THEN NULL ELSE "
                    "1 END)=0 AND (CASE WHEN CONVERT(varbinary(max),([__core__].core_json_s"
                    "calar(authorization_json,N'$',N'source_plugin_id',N'1') COLLATE "
                    "Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),%(5)s) THEN 0 "
                    "WHEN ([__core__].core_json_scalar(authorization_json,N'$',N'source_plu"
                    "gin_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8) IS NULL OR %(5)s "
                    "IS NULL THEN NULL ELSE 1 END)=0 AND job_id != %(6)s"
                ),
                native_bindings(
                    (
                        exact_now,
                        exact_now,
                        current.authorization.payload["source_authority_id"],
                        current.authorization.payload["source_corpus_id"],
                        current.authorization.payload["source_plugin_id"],
                        current.job_id,
                    )
                ),
            )
            row = mutate_returning(
                self._connection,
                self._transactions,
                (
                    "UPDATE relevance_host_projection_coordination SET lifecycle_state = "
                    "'promoted', readiness_state = 'ready', promoted_at = %(1)s, "
                    "updated_at = %(2)s WHERE job_id = %(3)s AND authorization_digest = "
                    "%(4)s AND lifecycle_state = 'promotion_reserved' AND "
                    "acquisition_generation = %(5)s AND checkpoint_revision = %(6)s AND "
                    "target_revision = %(7)s AND EXISTS ( SELECT 1 FROM jobs WHERE jobs.id "
                    "= relevance_host_projection_coordination.job_id AND (CASE WHEN "
                    "CONVERT(varbinary(max),jobs.job_type)=CONVERT(varbinary(max),%(8)s) "
                    "THEN 0 WHEN jobs.job_type IS NULL OR %(8)s IS NULL THEN NULL ELSE 1 "
                    "END)=0 AND jobs.state IN ('queued', 'running') )"
                ),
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
                select=f"SELECT {COLUMNS} FROM relevance_host_projection_coordination WHERE job_id=%(3)s",
                select_bindings=("3",),
            )
            if row is None:
                raise RelevanceHostProjectionValidationError(
                    "host relevance projection promotion lost its exact fence."
                )
            from branespace.data_layer.sqlserver.models.artifacts import SQLServerVectorArtifacts

            SQLServerVectorArtifacts(self._connection).promote(current.job_id)
            record = record_from_row(row)
            return record

    @projection_write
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
                and (current.checkpoint.target_revision == exact_target)
            ):
                return current
            raise RelevanceHostProjectionValidationError(
                "invalidated relevance projection does not match the expected fence."
            )
        if current.inflight_operation is not None:
            raise RelevanceHostProjectionValidationError(
                "in-flight relevance projection requires an exact recovery outcome."
            )
        row = mutate_returning(
            self._connection,
            self._transactions,
            (
                "UPDATE relevance_host_projection_coordination SET lifecycle_state = "
                "'invalidated', readiness_state = 'unavailable', invalidated_at = %(1)s, "
                "updated_at = %(2)s WHERE job_id = %(3)s AND authorization_digest = %(4)s "
                "AND lifecycle_state = %(5)s AND acquisition_generation = %(6)s AND "
                "checkpoint_revision = %(7)s AND target_revision = %(8)s AND "
                "inflight_operation_id IS NULL"
            ),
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
            select=f"SELECT {COLUMNS} FROM relevance_host_projection_coordination WHERE job_id=%(3)s",
            select_bindings=("3",),
        )
        if row is None:
            raise RelevanceHostProjectionValidationError(
                "host relevance projection invalidation lost its exact fence."
            )
        return record_from_row(row)

    @projection_write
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
            transactions=self._transactions,
        )

    @projection_write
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
            transactions=self._transactions,
        )

    def _exact_record(
        self, job_id: str, authorization_digest: str
    ) -> RelevanceHostProjectionCoordinationRecord:
        record = self.get(_text("job_id", job_id))
        if record is None or record.authorization_digest != _digest(
            "authorization_digest", authorization_digest
        ):
            raise RelevanceHostProjectionValidationError(
                "host relevance projection coordination does not match its authorization."
            )
        return record

    def _require_matching_job(self, authorization: RelevanceHostProjectionJobAuthorization) -> None:
        row = native_row(
            self._connection,
            "SELECT job_type, state, payload_json FROM jobs WHERE id = %(1)s",
            native_bindings((authorization.job_id,)),
        )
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
            job_id=authorization.job_id, metadata=metadata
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
        self._transactions.require_active_for_connection(scope, connection=self._connection)

    def _require_matching_base(
        self, authorization: RelevanceHostProjectionJobAuthorization, target_corpus_revision: int
    ) -> None:
        _bases.require_matching_base(self._connection, authorization, target_corpus_revision)
