"""Restart-safe ADR-161 reconciliation; provider-private indexes stay behind workers."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DatabaseSessionFactory,
)
from branespace.data_layer.sqlite.relevance.projections.domain_record_changes import (
    MAX_RELEVANCE_DOMAIN_RECORD_CHANGES,
)
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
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
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
    RelevanceHostProjectionCoordinationStore,
)
from branespace.kernel.ports.substrate.secrets import SecretVault

from ..sources.canonical import canonical_source_changes
from .authorization import (
    active_relevance_host_projection_maintenance_scope_for_digest,
    list_active_relevance_host_projection_maintenance_scopes,
    relevance_host_projection_maintenance_scope_matches_route,
    require_relevance_host_projection_maintenance_authorization,
)
from .contracts import (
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
    RelevanceHostProjectionProviderPlan,
    RelevanceHostProjectionProviderPlanCompleter,
    RelevanceHostProjectionReconciliation,
    RelevanceHostProjectionRouteDrifted,
    _attempt,
)
from .custody import RelevanceHostProjectionJobCustody
from .diagnostics import report_worker_failure
from .materialization import (
    materialize_relevance_host_projection_batch,
)
from .planning import (
    RelevanceHostProjectionPlanner,
)
from .planning import (
    record_matches_prepared as _record_matches_prepared,
)
from .planning import (
    same_relevance_host_projection_ranking_recipe as _same_ranking_recipe,
)
from .worker_protocol import (
    RelevanceHostProjectionWorkerInvoker,
    RelevanceHostProjectionWorkerProofInvalid,
    RelevanceHostProjectionWorkerRequest,
)
from .worker_protocol import (
    ValidatedRelevanceHostProjectionReceipt as _ValidatedReceipt,
)
from .worker_protocol import (
    ValidatedRelevanceHostProjectionRecoveryOutcome as _ValidatedRecoveryOutcome,
)
from .worker_protocol import (
    build_relevance_host_projection_worker_request as _worker_request,
)
from .worker_protocol import (
    core_effect_unresolved_digest as _core_effect_unresolved_digest,
)

if TYPE_CHECKING:
    from .operator import RelevanceIndexInspection
    from .runtime import RelevanceExactRecoveryTarget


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
                    from .operator import changed_embedding_target

                    previous = store.get_latest_for_source(
                        source_plugin_id=source.source_plugin_id,
                        source_authority_id=coordinate.source_authority_id,
                        source_corpus_id=coordinate.source_corpus_id,
                    )
                    if previous is not None and changed_embedding_target(previous, authorization):
                        # A saved setting and an existing permission are not rebuild consent.
                        continue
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

    def inspect_indexes(self) -> tuple[RelevanceIndexInspection, ...]:
        from .operator import inspect_indexes

        return inspect_indexes(self)

    def start_reindex(
        self, *, source_plugin_id: str, confirmation_digest: str, confirmed: bool
    ) -> RelevanceIndexInspection:
        from .operator import start_reindex

        return start_reindex(
            self,
            source_plugin_id=source_plugin_id,
            confirmation_digest=confirmation_digest,
            confirmed=confirmed,
        )

    def run_once(self) -> RelevanceHostProjectionMaintenanceAttempt:
        """Perform at most one fenced durable maintenance transition."""
        from .runtime import run_maintenance_attempt

        return run_maintenance_attempt(self)

    def run_exact(
        self, *, job_id: str, authorization_digest: str, acquisition_generation: int
    ) -> RelevanceHostProjectionMaintenanceAttempt:
        """Recover only the observed Job through its existing owner fences."""
        from .runtime import (
            RelevanceExactRecoveryTarget,
            run_maintenance_attempt,
        )

        return run_maintenance_attempt(
            self,
            target=RelevanceExactRecoveryTarget(
                job_id, authorization_digest, acquisition_generation
            ),
        )

    def run_once_more_work(self) -> bool:
        """Boolean adapter for :class:`RelevanceHostProjectionMaintenanceWorker`."""
        return self.run_once().more_work

    @property
    def app_home(self) -> Path:
        """The resolved home bound to this maintenance owner."""
        return self._app_home

    def read_recovery_record(self, job_id: str) -> RelevanceHostProjectionCoordinationRecord:
        """Read one exact retained Job without acquiring maintenance work."""
        from .runtime import read_recovery_record

        with self._database_sessions.readonly() as connection:
            record = read_recovery_record(connection, job_id)
        if record is None:
            raise ValueError("indexing recovery evidence unavailable")
        return record

    def list_unresolved_recovery_records(
        self, *, after_job_id: str = ""
    ) -> tuple[RelevanceHostProjectionCoordinationRecord, ...]:
        """Read the next bounded page for startup observation, without dispatch."""
        from branespace.data_layer.sqlite.relevance.projections._records import (
            list_unresolved_operational_records,
        )

        with self._database_sessions.readonly() as connection:
            return list_unresolved_operational_records(connection, after_job_id=after_job_id)

    def read_exact_recovery_target(
        self, target: RelevanceExactRecoveryTarget
    ) -> RelevanceHostProjectionCoordinationRecord:
        """Read only the target's exact authorization and acquisition generation."""
        with self._database_sessions.readonly() as connection:
            return target.require_record(SQLiteRelevanceHostProjectionCoordinationStore(connection))

    def require_current_recovery_target(
        self, record: RelevanceHostProjectionCoordinationRecord
    ) -> None:
        """Require current route and authority for this retained recovery record."""
        from .runtime import require_current_recovery_target

        require_current_recovery_target(self, record)

    def current_promotion_is_complete(
        self, record: RelevanceHostProjectionCoordinationRecord
    ) -> bool:
        """Check live promotion proof before final transaction-affine validation."""
        from .runtime import current_promotion_is_complete

        return current_promotion_is_complete(self, record)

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

        if (
            record.checkpoint.settled_operation_kind
            is RelevanceHostProjectionOperationKind.FINALIZE
            and prepared.source_coordinate.corpus_revision
            > record.checkpoint.indexed_through_revision
        ):
            return self._invalidate_record(
                record=record,
                reason_code="relevance.maintenance.target_advanced_before_promotion",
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
        except Exception as error:
            # The provider may have committed. The durable in-flight operation
            # is intentionally retained and the next attempt asks only for its
            # exact receipt; it never reconstructs source payload under this id.
            report_worker_failure(record, error)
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
