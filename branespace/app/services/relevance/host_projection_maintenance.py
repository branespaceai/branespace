"""Restart-safe ADR-161 reconciliation; provider-private indexes stay behind workers."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from branespace.app.services.plugin_runtime.mount import MountedPluginRuntime
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DatabaseSessionFactory,
)
from branespace.data_layer.sqlite.relevance_projections.domain_record_changes import (
    MAX_RELEVANCE_DOMAIN_RECORD_CHANGES,
)
from branespace.data_layer.sqlite.relevance_projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperation,
    RelevanceHostProjectionOperationKind,
)
from branespace.kernel.domain.relevance.host_projection_maintenance_authority import (
    RelevanceHostProjectionMaintenanceAuthorityScope,
)
from branespace.kernel.ports.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
    RelevanceHostProjectionCoordinationStore,
)
from branespace.kernel.ports.secrets import SecretVault

from .canonical_sources import canonical_source_changes
from .host_projection_authorization import (
    active_relevance_host_projection_maintenance_scope_for_digest,
    list_active_relevance_host_projection_maintenance_scopes,
    relevance_host_projection_maintenance_scope_matches_route,
    require_relevance_host_projection_maintenance_authorization,
)
from .host_projection_contracts import (
    MAX_RELEVANCE_HOST_PROJECTION_BATCH_ITEMS,
    MAX_RELEVANCE_HOST_PROJECTION_BATCH_TOMBSTONES,
    MAX_RELEVANCE_HOST_PROJECTION_BATCH_UTF8_BYTES,
    MAX_RELEVANCE_HOST_PROJECTION_LINEAGE_LINKS,
    RELEVANCE_HOST_PROJECTION_BATCH_DIGEST_PROTOCOL,
    RELEVANCE_HOST_PROJECTION_PROVIDER_RECEIPT_SCHEMA_ID,
    RELEVANCE_HOST_PROJECTION_WORKER_REQUEST_SCHEMA_ID,
    PreparedRelevanceHostProjection,
    PreparedRelevanceHostProjectionOperation,
    PreparedRelevanceHostProjectionRecovery,
    RelevanceHostProjectionBatch,
    RelevanceHostProjectionEmbeddingPreplanResolver,
    RelevanceHostProjectionMaintenanceAttempt,
    RelevanceHostProjectionMaintenanceState,
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceHostProjectionPermissionUnavailable,
    RelevanceHostProjectionProviderPlan,
    RelevanceHostProjectionProviderPlanCompleter,
    RelevanceHostProjectionReconciliation,
    RelevanceHostProjectionRouteDrifted,
    _attempt,
)
from .host_projection_custody import RelevanceHostProjectionJobCustody
from .host_projection_materialization import (
    materialize_relevance_host_projection_batch,
)
from .host_projection_planning import (
    RelevanceHostProjectionPlanner,
)
from .host_projection_planning import (
    record_matches_prepared as _record_matches_prepared,
)
from .host_projection_planning import (
    same_relevance_host_projection_ranking_recipe as _same_ranking_recipe,
)
from .host_projection_worker_protocol import (
    RelevanceHostProjectionWorkerInvoker,
    RelevanceHostProjectionWorkerProofInvalid,
    RelevanceHostProjectionWorkerRequest,
)
from .host_projection_worker_protocol import (
    ValidatedRelevanceHostProjectionReceipt as _ValidatedReceipt,
)
from .host_projection_worker_protocol import (
    ValidatedRelevanceHostProjectionRecoveryOutcome as _ValidatedRecoveryOutcome,
)
from .host_projection_worker_protocol import (
    build_relevance_host_projection_worker_request as _worker_request,
)
from .host_projection_worker_protocol import (
    core_effect_unresolved_digest as _core_effect_unresolved_digest,
)


class RelevanceHostProjectionMaintenanceService:
    """Production Core-local Job reconciler and one-attempt executor."""

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
        mounted_runtime: MountedPluginRuntime,
        database_sessions: DatabaseSessionFactory,
        resolve_embedding_preplan: RelevanceHostProjectionEmbeddingPreplanResolver,
        complete_provider_plan: RelevanceHostProjectionProviderPlanCompleter,
        vault: SecretVault | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        new_operation_id: Callable[[], str] = lambda: str(uuid.uuid4()),
    ) -> None:
        self._app_home = resolve_home(app_home)
        self._plugin_source_roots = tuple(
            Path(root).expanduser().resolve() for root in plugin_source_roots
        )
        if (
            type(mounted_runtime) is not MountedPluginRuntime
            or mounted_runtime.loading_result_for_host(
                app_home=self._app_home,
                source_roots=self._plugin_source_roots,
            )
            is None
            or not callable(resolve_embedding_preplan)
            or not callable(complete_provider_plan)
            or not callable(clock)
            or not callable(new_operation_id)
        ):
            raise ValueError("relevance maintenance composition is unavailable")
        self._mounted_runtime = mounted_runtime
        self._database_sessions = database_sessions
        self._planner = RelevanceHostProjectionPlanner(
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=mounted_runtime,
            database_sessions=database_sessions,
            resolve_embedding_preplan=resolve_embedding_preplan,
            complete_provider_plan=complete_provider_plan,
        )
        self._worker_invoker = RelevanceHostProjectionWorkerInvoker(
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=mounted_runtime,
            database_sessions=database_sessions,
            planner=self._planner,
            vault=vault,
        )
        self._job_custody = RelevanceHostProjectionJobCustody(
            self._app_home,
            database_sessions=database_sessions,
        )
        self._vault = vault
        self._clock = clock
        self._new_operation_id = new_operation_id

    def _require_authorization(
        self,
        authority_scope: RelevanceHostProjectionMaintenanceAuthorityScope,
    ) -> None:
        require_relevance_host_projection_maintenance_authorization(
            app_home=self._app_home,
            authority_scope=authority_scope,
        )

    def _authority_scope_for_record(
        self,
        record: RelevanceHostProjectionCoordinationRecord,
    ) -> RelevanceHostProjectionMaintenanceAuthorityScope | None:
        return active_relevance_host_projection_maintenance_scope_for_digest(
            app_home=self._app_home,
            authority_scope_digest=record.authorization.payload[
                "maintenance_authority_scope_digest"
            ],
        )

    def _acquire_job(self, *, record, authority_scope, now):
        return self._job_custody.acquire_job(
            record=record,
            authority_scope=authority_scope,
            now=now,
        )

    def _active_authority_scopes(self):
        return list_active_relevance_host_projection_maintenance_scopes(app_home=self._app_home)

    def reconcile(self) -> RelevanceHostProjectionReconciliation:
        """Create or coalesce exact current Jobs; never execute projection work."""
        created = 0
        coalesced = 0
        unavailable = 0
        try:
            active_scopes = self._active_authority_scopes()
            if not active_scopes:
                return RelevanceHostProjectionReconciliation(0, 0, 0)
            sources, records_by_plugin = self._planner.source_catalogs()
        except RelevanceHostProjectionMaintenanceUnavailable:
            return RelevanceHostProjectionReconciliation(0, 0, 1)

        def admit_route(sealed_route, source_coordinate) -> None:
            if not any(
                relevance_host_projection_maintenance_scope_matches_route(
                    authority_scope=scope,
                    sealed_route=sealed_route,
                    source_coordinate=source_coordinate,
                )
                for scope in active_scopes
            ):
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "relevance maintenance permission is needed"
                )

        for source in sources:
            if not source.semantic_facets:
                continue
            try:
                authorization = self._planner.prepare_authorization_route(
                    source=source,
                    records=records_by_plugin.get(source.source_plugin_id, ()),
                    generation=None,
                    admit_route=admit_route,
                )
                self._require_authorization(authorization.maintenance_authority_scope)
                maintenance_route_digest = authorization.source_coordinate.maintenance_route_digest(
                    authorization.sealed_route
                )
                with self._database_sessions.existing() as connection:
                    store = SQLiteRelevanceHostProjectionCoordinationStore(connection)
                    coordinate = authorization.source_coordinate
                    build = store.get_build_for_source(
                        source_authority_id=coordinate.source_authority_id,
                        source_corpus_id=coordinate.source_corpus_id,
                        source_plugin_id=source.source_plugin_id,
                    )
                    if build is not None and build.lifecycle_state is (
                        RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN
                    ):
                        unavailable += 1
                        continue
                    if build is not None:
                        build_authorization = self._planner.prepare_authorization_route(
                            source=source,
                            records=records_by_plugin.get(source.source_plugin_id, ()),
                            generation=(build.authorization.target_generation.generation),
                            admit_route=admit_route,
                        )
                        build_route = self._planner.complete_authorization_route(
                            authorization=build_authorization,
                            require_maintenance_authorization=self._require_authorization,
                        )
                        if not _record_matches_prepared(build, build_route):
                            raise RelevanceHostProjectionRouteDrifted(
                                "live relevance projection no longer matches its route"
                            )
                        if (
                            build.lifecycle_state is RelevanceHostProjectionLifecycleState.ACTIVE
                            and build_route.source_coordinate.corpus_revision
                            > build.checkpoint.target_corpus_revision
                        ):
                            self._require_authorization(build_route.maintenance_authority_scope)
                            store.coalesce_target(
                                job_id=build.job_id,
                                authorization_digest=build.authorization_digest,
                                expected_target_revision=(build.checkpoint.target_revision),
                                target_corpus_revision=(
                                    build_route.source_coordinate.corpus_revision
                                ),
                                now=self._now(),
                            )
                            coalesced += 1
                        continue
                    next_route = self._planner.complete_authorization_route(
                        authorization=authorization,
                        require_maintenance_authorization=self._require_authorization,
                    )
                    promoted = store.get_promoted_for_route(maintenance_route_digest)
                    if promoted is not None and (
                        promoted.checkpoint.indexed_through_revision
                        == next_route.source_coordinate.corpus_revision
                        and _same_ranking_recipe(
                            promoted.ranking_descriptor,
                            next_route.provider_plan.ranking_descriptor,
                        )
                        and promoted.authorization.payload["embedding_target_digest"]
                        == next_route.provider_plan.embedding_target_digest
                        and promoted.authorization.payload["embedding_binding_digest"]
                        == next_route.provider_plan.embedding_binding_digest
                    ):
                        continue
                self._job_custody.create_job(
                    route=next_route,
                    promoted=promoted,
                    now=self._now(),
                )
                created += 1
            except RelevanceHostProjectionMaintenanceUnavailable:
                unavailable += 1
            except Exception:
                unavailable += 1
        return RelevanceHostProjectionReconciliation(created, coalesced, unavailable)

    def run_once(self) -> RelevanceHostProjectionMaintenanceAttempt:
        """Perform at most one fenced durable maintenance transition."""
        record: RelevanceHostProjectionCoordinationRecord | None = None
        try:
            with self._database_sessions.existing() as connection:
                store = SQLiteRelevanceHostProjectionCoordinationStore(connection)
                records = store.list_recoverable(limit=1)
                if not records:
                    return _attempt(
                        RelevanceHostProjectionMaintenanceState.IDLE,
                        "relevance.maintenance.idle",
                    )
                record = records[0]
                runtime = SQLiteRuntimeStore(connection)
                job = runtime.get_job(record.job_id)
                if job is None:
                    raise RelevanceHostProjectionMaintenanceUnavailable(
                        "relevance projection Job disappeared"
                    )
                if record.lifecycle_state is RelevanceHostProjectionLifecycleState.PROMOTED:
                    self._job_custody.terminalize_job(record.job_id, JobState.COMPLETED)
                    return _attempt(
                        RelevanceHostProjectionMaintenanceState.PROMOTED,
                        "relevance.maintenance.job_completed",
                        record,
                    )
                if record.lifecycle_state is RelevanceHostProjectionLifecycleState.INVALIDATED:
                    terminal = (
                        JobState.COMPLETED
                        if record.promotion is not None and record.promotion.promoted_at is not None
                        else JobState.FAILED
                    )
                    self._job_custody.terminalize_job(record.job_id, terminal)
                    return _attempt(
                        RelevanceHostProjectionMaintenanceState.INVALIDATED,
                        "relevance.maintenance.job_terminalized",
                        record,
                    )
            authority_scope = None
            if record.inflight_operation is None:
                try:
                    authority_scope = self._authority_scope_for_record(record)
                except RelevanceHostProjectionPermissionUnavailable:
                    return _attempt(
                        RelevanceHostProjectionMaintenanceState.RETRY,
                        "relevance.maintenance.permission_registry_unavailable",
                        record,
                        more_work=False,
                    )
                if authority_scope is None:
                    invalidated = self._job_custody.invalidate_if_maintenance_unauthorized(
                        record=record,
                        now=self._now(),
                    )
                    if invalidated is None:
                        return _attempt(
                            RelevanceHostProjectionMaintenanceState.RETRY,
                            "relevance.maintenance.permission_changed",
                            record,
                            more_work=True,
                        )
                    return _attempt(
                        RelevanceHostProjectionMaintenanceState.INVALIDATED,
                        "relevance.maintenance.permission_revoked",
                        invalidated,
                        more_work=True,
                    )
            acquired = self._acquire_job(
                record=record,
                authority_scope=authority_scope,
                now=self._now(),
            )
            record = acquired
            with self._database_sessions.existing() as connection:
                store = SQLiteRelevanceHostProjectionCoordinationStore(connection)
                return self._drive_acquired(store=store, record=acquired)
        except RelevanceHostProjectionPermissionUnavailable:
            return _attempt(
                RelevanceHostProjectionMaintenanceState.RETRY,
                "relevance.maintenance.permission_registry_unavailable",
                record,
                more_work=False,
            )
        except RelevanceHostProjectionRouteDrifted:
            if record is None:
                return _attempt(
                    RelevanceHostProjectionMaintenanceState.RETRY,
                    "relevance.maintenance.route_drift_retry",
                    more_work=True,
                )
            return self._invalidate_record(
                record=record, reason_code="relevance.maintenance.route_drifted"
            )
        except Exception:
            if record is not None and record.inflight_operation is not None:
                return self._invalidate_record(
                    record=record,
                    reason_code="relevance.maintenance.embedding_effect_outcome_unknown",
                )
            return _attempt(
                RelevanceHostProjectionMaintenanceState.RETRY,
                "relevance.maintenance.retry",
                more_work=True,
            )

    def run_once_more_work(self) -> bool:
        """Boolean adapter for :class:`RelevanceHostProjectionMaintenanceWorker`."""
        return self.run_once().more_work

    def _drive_acquired(
        self,
        *,
        store: RelevanceHostProjectionCoordinationStore,
        record: RelevanceHostProjectionCoordinationRecord,
    ) -> RelevanceHostProjectionMaintenanceAttempt:
        if record.inflight_operation is not None:
            return self._recover_operation(
                store=store,
                record=record,
                prepared=self._planner.prepare_recovery_for_record(record),
            )
        prepared = self._planner.prepare_for_record(
            record,
            require_maintenance_authorization=self._require_authorization,
        )
        if record.lifecycle_state is RelevanceHostProjectionLifecycleState.PROMOTION_RESERVED:
            if (
                prepared.source_coordinate.corpus_revision
                != record.checkpoint.target_corpus_revision
            ):
                self._require_authorization(prepared.maintenance_authority_scope)
                invalidated = store.invalidate(
                    job_id=record.job_id,
                    authorization_digest=record.authorization_digest,
                    expected_lifecycle_state=record.lifecycle_state,
                    expected_acquisition_generation=record.acquisition_generation,
                    expected_checkpoint_revision=record.checkpoint.revision,
                    expected_target_revision=record.checkpoint.target_revision,
                    now=self._now(),
                )
                self._job_custody.terminalize_job(invalidated.job_id, JobState.FAILED)
                return _attempt(
                    RelevanceHostProjectionMaintenanceState.INVALIDATED,
                    "relevance.maintenance.target_advanced_before_promotion",
                    invalidated,
                )
            self._require_authorization(prepared.maintenance_authority_scope)
            promoted = store.promote(
                job_id=record.job_id,
                authorization_digest=record.authorization_digest,
                expected_acquisition_generation=record.acquisition_generation,
                expected_checkpoint_revision=record.checkpoint.revision,
                expected_target_revision=record.checkpoint.target_revision,
                now=self._now(),
            )
            self._job_custody.terminalize_job(promoted.job_id, JobState.COMPLETED)
            return _attempt(
                RelevanceHostProjectionMaintenanceState.PROMOTED,
                "relevance.maintenance.promoted",
                promoted,
            )

        if prepared.source_coordinate.corpus_revision > record.checkpoint.target_corpus_revision:
            self._require_authorization(prepared.maintenance_authority_scope)
            coalesced = store.coalesce_target(
                job_id=record.job_id,
                authorization_digest=record.authorization_digest,
                expected_target_revision=record.checkpoint.target_revision,
                target_corpus_revision=prepared.source_coordinate.corpus_revision,
                now=self._now(),
            )
            return _attempt(
                RelevanceHostProjectionMaintenanceState.COALESCED,
                "relevance.maintenance.target_coalesced",
                coalesced,
            )
        self._planner.require_supported_facets(prepared)
        if record.base_generation is not None and record.checkpoint.revision == 0:
            base = record.base_generation
            self._require_authorization(prepared.maintenance_authority_scope)
            opened = store.begin_operation(
                job_id=record.job_id,
                authorization_digest=record.authorization_digest,
                expected_acquisition_generation=record.acquisition_generation,
                expected_checkpoint_revision=record.checkpoint.revision,
                expected_target_revision=record.checkpoint.target_revision,
                operation_id=self._operation_id(),
                operation_kind=RelevanceHostProjectionOperationKind.SEED,
                from_revision=0,
                through_revision=base.indexed_through_revision,
                batch_digest=None,
                now=self._now(),
            )
            return self._execute_operation(
                store=store,
                record=opened,
                prepared=prepared,
                batch=None,
            )
        if record.checkpoint.indexed_through_revision < record.checkpoint.target_corpus_revision:
            batch = self._build_batch(record=record, prepared=prepared)
            if (
                self._planner.revalidate_prepared(
                    record=record,
                    prepared=prepared,
                    require_maintenance_authorization=self._require_authorization,
                ).source_coordinate.corpus_revision
                != record.checkpoint.target_corpus_revision
            ):
                return _attempt(
                    RelevanceHostProjectionMaintenanceState.RETRY,
                    "relevance.maintenance.source_advanced_before_batch",
                    record,
                )
            self._require_authorization(prepared.maintenance_authority_scope)
            opened = store.begin_operation(
                job_id=record.job_id,
                authorization_digest=record.authorization_digest,
                expected_acquisition_generation=record.acquisition_generation,
                expected_checkpoint_revision=record.checkpoint.revision,
                expected_target_revision=record.checkpoint.target_revision,
                operation_id=self._operation_id(),
                operation_kind=RelevanceHostProjectionOperationKind.APPLY,
                from_revision=batch.from_revision,
                through_revision=batch.through_revision,
                batch_digest=batch.batch_digest,
                now=self._now(),
            )
            return self._execute_operation(
                store=store,
                record=opened,
                prepared=prepared,
                batch=batch,
            )
        if (
            record.checkpoint.settled_operation_kind
            is RelevanceHostProjectionOperationKind.FINALIZE
        ):
            if record.checkpoint.coverage is not RelevanceHostProjectionCoverageState.COMPLETE:
                return self._invalidate_record(
                    record=record,
                    reason_code="relevance.maintenance.provider_finalization_unavailable",
                )
            self._require_authorization(prepared.maintenance_authority_scope)
            reserved = store.reserve_promotion(
                job_id=record.job_id,
                authorization_digest=record.authorization_digest,
                expected_acquisition_generation=record.acquisition_generation,
                expected_checkpoint_revision=record.checkpoint.revision,
                expected_target_revision=record.checkpoint.target_revision,
                now=self._now(),
            )
            return _attempt(
                RelevanceHostProjectionMaintenanceState.PROMOTION_RESERVED,
                "relevance.maintenance.promotion_reserved",
                reserved,
            )
        self._require_authorization(prepared.maintenance_authority_scope)
        opened = store.begin_operation(
            job_id=record.job_id,
            authorization_digest=record.authorization_digest,
            expected_acquisition_generation=record.acquisition_generation,
            expected_checkpoint_revision=record.checkpoint.revision,
            expected_target_revision=record.checkpoint.target_revision,
            operation_id=self._operation_id(),
            operation_kind=RelevanceHostProjectionOperationKind.FINALIZE,
            from_revision=record.checkpoint.target_corpus_revision,
            through_revision=record.checkpoint.target_corpus_revision,
            batch_digest=None,
            now=self._now(),
        )
        return self._execute_operation(
            store=store,
            record=opened,
            prepared=prepared,
            batch=None,
        )

    def _execute_operation(
        self,
        *,
        store: RelevanceHostProjectionCoordinationStore,
        record: RelevanceHostProjectionCoordinationRecord,
        prepared: PreparedRelevanceHostProjectionOperation,
        batch: RelevanceHostProjectionBatch | None,
    ) -> RelevanceHostProjectionMaintenanceAttempt:
        operation = record.inflight_operation
        assert operation is not None
        request = _worker_request(
            record=record,
            prepared=prepared,
            operation=operation,
            phase="execute",
            batch=batch,
        )
        try:
            receipt = self._invoke_worker(
                record=record,
                prepared=prepared,
                operation=operation,
                request=request,
                require_exact_target=True,
            )
        except Exception:
            # The provider may have committed. The durable in-flight operation
            # is intentionally retained and the next attempt asks only for its
            # exact receipt; it never reconstructs source payload under this id.
            return _attempt(
                RelevanceHostProjectionMaintenanceState.RETRY,
                "relevance.maintenance.provider_outcome_unresolved",
                record,
            )
        return self._settle_known_receipt(
            store=store,
            record=record,
            prepared=prepared,
            operation=operation,
            receipt=receipt,
            recovered=False,
        )

    def _recover_operation(
        self,
        *,
        store: RelevanceHostProjectionCoordinationStore,
        record: RelevanceHostProjectionCoordinationRecord,
        prepared: PreparedRelevanceHostProjectionRecovery,
    ) -> RelevanceHostProjectionMaintenanceAttempt:
        operation = record.inflight_operation
        assert operation is not None
        request = _worker_request(
            record=record,
            prepared=prepared,
            operation=operation,
            phase="recover_receipt",
            batch=None,
        )
        try:
            result = self._invoke_worker(
                record=record,
                prepared=prepared,
                operation=operation,
                request=request,
                require_exact_target=False,
            )
        except RelevanceHostProjectionWorkerProofInvalid:
            return self._invalidate_record(
                record=record,
                reason_code="relevance.maintenance.provider_recovery_proof_invalid",
                unresolved_reason="provider_recovery_proof_invalid",
            )
        except RelevanceHostProjectionRouteDrifted:
            return self._invalidate_record(
                record=record,
                reason_code="relevance.maintenance.provider_recovery_authority_unavailable",
            )
        except Exception:
            # Receipt lookup can be transiently unavailable. Preserve the exact
            # durable operation and retry only the content-free lookup; never
            # rebuild or redispatch its source payload under this operation id.
            return _attempt(
                RelevanceHostProjectionMaintenanceState.RETRY,
                "relevance.maintenance.receipt_recovery_unavailable",
                record,
            )
        if type(result) is _ValidatedRecoveryOutcome:
            if result.outcome == "outcome_unknown":
                frozen = store.freeze_after_unknown_provider_effect(
                    job_id=record.job_id,
                    authorization_digest=record.authorization_digest,
                    expected_lifecycle_state=record.lifecycle_state,
                    expected_acquisition_generation=record.acquisition_generation,
                    expected_checkpoint_revision=record.checkpoint.revision,
                    expected_target_revision=record.checkpoint.target_revision,
                    expected_inflight_operation=operation,
                    terminal_provider_outcome_digest=result.digest,
                    now=self._now(),
                )
                return _attempt(
                    RelevanceHostProjectionMaintenanceState.OUTCOME_UNKNOWN,
                    "relevance.maintenance.embedding_effect_outcome_unknown",
                    frozen,
                    more_work=False,
                )
            invalidated = store.invalidate_after_terminal_provider_outcome(
                job_id=record.job_id,
                authorization_digest=record.authorization_digest,
                expected_lifecycle_state=record.lifecycle_state,
                expected_acquisition_generation=record.acquisition_generation,
                expected_checkpoint_revision=record.checkpoint.revision,
                expected_target_revision=record.checkpoint.target_revision,
                expected_inflight_operation=operation,
                terminal_provider_outcome="not_committed",
                terminal_provider_outcome_digest=result.digest,
                now=self._now(),
            )
            self._job_custody.terminalize_job(invalidated.job_id, JobState.FAILED)
            return _attempt(
                RelevanceHostProjectionMaintenanceState.INVALIDATED,
                "relevance.maintenance.provider_operation_not_committed",
                invalidated,
            )
        receipt = result
        return self._settle_known_receipt(
            store=store,
            record=record,
            prepared=prepared,
            operation=operation,
            receipt=receipt,
            recovered=True,
        )

    def _settle_known_receipt(self, **values: Any) -> RelevanceHostProjectionMaintenanceAttempt:
        try:
            return self._settle_receipt(**values)
        except Exception:
            return _attempt(
                RelevanceHostProjectionMaintenanceState.RETRY,
                "relevance.maintenance.provider_receipt_settlement_retry",
                values["record"],
            )

    def _settle_receipt(
        self,
        *,
        store: RelevanceHostProjectionCoordinationStore,
        record: RelevanceHostProjectionCoordinationRecord,
        prepared: PreparedRelevanceHostProjectionOperation,
        operation: RelevanceHostProjectionOperation,
        receipt: _ValidatedReceipt,
        recovered: bool,
    ) -> RelevanceHostProjectionMaintenanceAttempt:
        if not recovered:
            if type(prepared) is PreparedRelevanceHostProjectionRecovery:
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "ordinary relevance receipt lost its maintenance authority"
                )
            self._require_authorization(prepared.maintenance_authority_scope)
        effective_coverage = (
            RelevanceHostProjectionCoverageState.PARTIAL
            if receipt.provider_coverage is RelevanceHostProjectionCoverageState.PARTIAL
            else (
                RelevanceHostProjectionCoverageState.COMPLETE
                if receipt.indexed_through_revision == record.checkpoint.target_corpus_revision
                else RelevanceHostProjectionCoverageState.LAGGING
            )
        )
        settled = store.advance_checkpoint(
            job_id=record.job_id,
            authorization_digest=record.authorization_digest,
            expected_acquisition_generation=record.acquisition_generation,
            expected_checkpoint_revision=record.checkpoint.revision,
            expected_target_revision=record.checkpoint.target_revision,
            operation_id=operation.operation_id,
            operation_kind=operation.operation_kind,
            batch_digest=operation.batch_digest,
            indexed_through_revision=receipt.indexed_through_revision,
            coverage=effective_coverage,
            ranking_descriptor=record.ranking_descriptor,
            provider_receipt_digest=receipt.digest,
            now=self._now(),
        )
        if operation.operation_kind is RelevanceHostProjectionOperationKind.FINALIZE and (
            receipt.provider_coverage is not RelevanceHostProjectionCoverageState.COMPLETE
            or receipt.readiness != "ready"
        ):
            invalidated = store.invalidate(
                job_id=settled.job_id,
                authorization_digest=settled.authorization_digest,
                expected_lifecycle_state=settled.lifecycle_state,
                expected_acquisition_generation=settled.acquisition_generation,
                expected_checkpoint_revision=settled.checkpoint.revision,
                expected_target_revision=settled.checkpoint.target_revision,
                now=self._now(),
            )
            self._job_custody.terminalize_job(invalidated.job_id, JobState.FAILED)
            return _attempt(
                RelevanceHostProjectionMaintenanceState.INVALIDATED,
                "relevance.maintenance.provider_finalization_unavailable",
                invalidated,
            )
        if recovered:
            return _attempt(
                RelevanceHostProjectionMaintenanceState.RECOVERED,
                "relevance.maintenance.recovered",
                settled,
                more_work=False,
            )
        try:
            current = self._planner.revalidate_prepared(
                record=settled,
                prepared=prepared,
                require_maintenance_authorization=self._require_authorization,
            )
        except RelevanceHostProjectionRouteDrifted:
            invalidated = store.invalidate(
                job_id=settled.job_id,
                authorization_digest=settled.authorization_digest,
                expected_lifecycle_state=settled.lifecycle_state,
                expected_acquisition_generation=settled.acquisition_generation,
                expected_checkpoint_revision=settled.checkpoint.revision,
                expected_target_revision=settled.checkpoint.target_revision,
                now=self._now(),
            )
            self._job_custody.terminalize_job(invalidated.job_id, JobState.FAILED)
            return _attempt(
                RelevanceHostProjectionMaintenanceState.INVALIDATED,
                "relevance.maintenance.route_drifted_after_receipt",
                invalidated,
            )
        if current.source_coordinate.corpus_revision > settled.checkpoint.target_corpus_revision:
            self._require_authorization(current.maintenance_authority_scope)
            settled = store.coalesce_target(
                job_id=settled.job_id,
                authorization_digest=settled.authorization_digest,
                expected_target_revision=settled.checkpoint.target_revision,
                target_corpus_revision=current.source_coordinate.corpus_revision,
                now=self._now(),
            )
        if operation.operation_kind is RelevanceHostProjectionOperationKind.SEED:
            state = RelevanceHostProjectionMaintenanceState.SEEDED
        elif operation.operation_kind is RelevanceHostProjectionOperationKind.APPLY:
            state = RelevanceHostProjectionMaintenanceState.APPLIED
        else:
            state = RelevanceHostProjectionMaintenanceState.FINALIZED
        return _attempt(
            state,
            f"relevance.maintenance.{state.value}",
            settled,
        )

    def _invoke_worker(
        self,
        *,
        record: RelevanceHostProjectionCoordinationRecord,
        prepared: PreparedRelevanceHostProjectionOperation,
        operation: RelevanceHostProjectionOperation,
        request: RelevanceHostProjectionWorkerRequest,
        require_exact_target: bool,
    ) -> _ValidatedReceipt | _ValidatedRecoveryOutcome:
        return self._worker_invoker.invoke(
            record=record,
            prepared=prepared,
            operation=operation,
            request=request,
            require_exact_target=require_exact_target,
        )

    def _build_batch(
        self,
        *,
        record: RelevanceHostProjectionCoordinationRecord,
        prepared: PreparedRelevanceHostProjection,
    ) -> RelevanceHostProjectionBatch:
        def require_current() -> None:
            self._require_authorization(prepared.maintenance_authority_scope)

        require_current()
        with self._database_sessions.readonly() as connection:
            changes = canonical_source_changes(connection, prepared.source).list_changes(
                after_revision=record.checkpoint.indexed_through_revision,
                through_revision=record.checkpoint.target_corpus_revision,
                limit=MAX_RELEVANCE_DOMAIN_RECORD_CHANGES,
            )
        require_current()
        return materialize_relevance_host_projection_batch(
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            prepared=prepared,
            changes=changes,
            target_generation_digest=record.target_generation_digest,
            require_current=require_current,
        )

    def _invalidate_record(
        self,
        *,
        record: RelevanceHostProjectionCoordinationRecord,
        reason_code: str,
        unresolved_reason: str = "provider_recovery_authority_unavailable",
    ) -> RelevanceHostProjectionMaintenanceAttempt:
        try:
            with self._database_sessions.existing() as connection:
                store = SQLiteRelevanceHostProjectionCoordinationStore(connection)
                if record.lifecycle_state not in {
                    RelevanceHostProjectionLifecycleState.ACTIVE,
                    RelevanceHostProjectionLifecycleState.PROMOTION_RESERVED,
                }:
                    return _attempt(
                        RelevanceHostProjectionMaintenanceState.RETRY,
                        reason_code,
                        record,
                    )
                operation = record.inflight_operation
                if operation is not None:
                    frozen = store.freeze_after_unknown_provider_effect(
                        job_id=record.job_id,
                        authorization_digest=record.authorization_digest,
                        expected_lifecycle_state=record.lifecycle_state,
                        expected_acquisition_generation=record.acquisition_generation,
                        expected_checkpoint_revision=record.checkpoint.revision,
                        expected_target_revision=record.checkpoint.target_revision,
                        expected_inflight_operation=operation,
                        terminal_provider_outcome_digest=_core_effect_unresolved_digest(
                            record=record,
                            operation=operation,
                            reason=unresolved_reason,
                        ),
                        now=self._now(),
                    )
                    return _attempt(
                        RelevanceHostProjectionMaintenanceState.OUTCOME_UNKNOWN,
                        "relevance.maintenance.embedding_effect_outcome_unknown",
                        frozen,
                        more_work=False,
                    )
                invalidated = store.invalidate(
                    job_id=record.job_id,
                    authorization_digest=record.authorization_digest,
                    expected_lifecycle_state=record.lifecycle_state,
                    expected_acquisition_generation=record.acquisition_generation,
                    expected_checkpoint_revision=record.checkpoint.revision,
                    expected_target_revision=record.checkpoint.target_revision,
                    now=self._now(),
                )
            self._job_custody.terminalize_job(invalidated.job_id, JobState.FAILED)
            return _attempt(
                RelevanceHostProjectionMaintenanceState.INVALIDATED,
                reason_code,
                invalidated,
            )
        except Exception:
            return _attempt(
                RelevanceHostProjectionMaintenanceState.RETRY,
                "relevance.maintenance.invalidation_retry",
                more_work=True,
            )

    def _now(self) -> str:
        value = self._clock()
        if type(value) is not datetime:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance maintenance clock is unavailable"
            )
        if value.tzinfo is None:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance maintenance clock is unavailable"
            )
        return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    def _operation_id(self) -> str:
        value = self._new_operation_id()
        try:
            if type(value) is not str or str(uuid.UUID(value)) != value:
                raise ValueError
        except AttributeError, ValueError:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance maintenance operation id is unavailable"
            ) from None
        return value


__all__ = (
    "MAX_RELEVANCE_HOST_PROJECTION_BATCH_ITEMS",
    "MAX_RELEVANCE_HOST_PROJECTION_BATCH_TOMBSTONES",
    "MAX_RELEVANCE_HOST_PROJECTION_BATCH_UTF8_BYTES",
    "MAX_RELEVANCE_HOST_PROJECTION_LINEAGE_LINKS",
    "RELEVANCE_HOST_PROJECTION_BATCH_DIGEST_PROTOCOL",
    "RELEVANCE_HOST_PROJECTION_PROVIDER_RECEIPT_SCHEMA_ID",
    "RELEVANCE_HOST_PROJECTION_WORKER_REQUEST_SCHEMA_ID",
    "PreparedRelevanceHostProjection",
    "RelevanceHostProjectionBatch",
    "RelevanceHostProjectionMaintenanceAttempt",
    "RelevanceHostProjectionMaintenanceService",
    "RelevanceHostProjectionMaintenanceState",
    "RelevanceHostProjectionMaintenanceUnavailable",
    "RelevanceHostProjectionEmbeddingPreplanResolver",
    "RelevanceHostProjectionProviderPlan",
    "RelevanceHostProjectionProviderPlanCompleter",
    "RelevanceHostProjectionReconciliation",
    "RelevanceHostProjectionRouteDrifted",
    "RelevanceHostProjectionWorkerRequest",
    "materialize_relevance_host_projection_batch",
)
