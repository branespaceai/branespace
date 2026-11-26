"""Restart-safe ADR-161 reconciliation; provider-private indexes stay behind workers."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from branespace.app.services.extensions.domain_records.authority import CoreLocalRecordStorage
from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.bootstrap.home.paths import resolve_home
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
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutProvisioner
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy

from ..persistence.current_operation import ProjectionChildNotEntered
from ..persistence.projections import uses_original_projection_writer
from ..runtime.native_indexes import prepare_native_projection
from .authorization import (
    active_relevance_host_projection_maintenance_scope_for_digest,
    list_active_relevance_host_projection_maintenance_scopes,
    observe_maintenance_authorization,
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
    ProjectionReadAdmissionBusy,
    RelevanceHostProjectionBatch,
    RelevanceHostProjectionEmbeddingPreplanResolver,
    RelevanceHostProjectionMaintenanceAttempt,
    RelevanceHostProjectionMaintenanceState,
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceHostProjectionPlanRevalidator,
    RelevanceHostProjectionProviderPlan,
    RelevanceHostProjectionProviderPlanCompleter,
    RelevanceHostProjectionReconciliation,
    RelevanceHostProjectionRouteDrifted,
    RelevanceHostProjectionSourceAdvanced,
    _attempt,
)
from .custody import (
    RelevanceHostProjectionJobCustody,
    _ProjectionAdmissionBusy,
    advance_projection_checkpoint_fixed,
    database_admission_wait,
    execute_after_operation_admission,
)
from .diagnostics import report_maintenance_failure, report_worker_failure
from .materialization import (
    build_relevance_host_projection_batch,
    build_revalidated_relevance_host_projection_batch,
    materialize_relevance_host_projection_batch,
    prepare_with_relevance_host_projection_batch,
)
from .planning import (
    RelevanceHostProjectionPlanner,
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
        resolve_embedding_preplan: RelevanceHostProjectionEmbeddingPreplanResolver,
        complete_provider_plan: RelevanceHostProjectionProviderPlanCompleter,
        revalidate_provider_plan: RelevanceHostProjectionPlanRevalidator | None = None,
        vault: SecretVault | None = None,
        native_vector_layouts: NativeVectorLayoutProvisioner | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        new_operation_id: Callable[[], str] = lambda: str(uuid.uuid4()),
        provider_planning_scope: Callable[[], AbstractContextManager] | None = None,
        projection_storage=None,
        inspection_configuration=None,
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
            or (provider_planning_scope is not None and not callable(provider_planning_scope))
        ):
            raise ValueError("relevance maintenance composition is unavailable")
        self._mounted_runtime = mounted_runtime
        self._planner = RelevanceHostProjectionPlanner(
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=mounted_runtime,
            resolve_embedding_preplan=resolve_embedding_preplan,
            complete_provider_plan=complete_provider_plan,
            revalidate_provider_plan=revalidate_provider_plan,
            projection_storage=projection_storage,
            inspection_configuration=inspection_configuration,
        )
        self._storage = self._planner._storage
        self._record_storage = (
            CoreLocalRecordStorage(
                self._app_home,
                provider=self._storage.provider,
                expected_history=self._storage.history,
            )
            if self._storage.provider is not None
            else None
        )
        if (
            self._record_storage is not None
            and self._record_storage.principal != self._storage._principal
        ):
            raise CoreStorageUnavailable("Record maintenance owner changed.")
        self._worker_invoker = RelevanceHostProjectionWorkerInvoker(
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=mounted_runtime,
            planner=self._planner,
            vault=vault,
        )
        self._job_custody = RelevanceHostProjectionJobCustody(
            self._app_home,
            mounted_runtime=mounted_runtime,
            projection_storage=self._storage,
        )
        self._vault = vault
        self._native_vector_layouts = native_vector_layouts
        self._clock = clock
        self._new_operation_id = new_operation_id
        self._provider_planning_scope = provider_planning_scope

    def _require_authorization(
        self,
        authority_scope: RelevanceHostProjectionMaintenanceAuthorityScope,
        *,
        storage=None,
    ):
        if storage is not None:
            return observe_maintenance_authorization(
                authority_scope=authority_scope,
                storage=storage,
            )
        with self._read_storage() as storage:
            return self._require_authorization(authority_scope, storage=storage)

    @contextmanager
    def _read_storage(self):
        try:
            with self._storage.read() as storage:
                yield storage
        except (CoreStorageUnavailable, ConversationStorageError) as exc:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance maintenance storage is unavailable"
            ) from exc

    @contextmanager
    def _write_projection(self, authority_scope=None):
        """Own coordination and Job transitions together before any provider callback."""
        entered = False
        try:
            with self._storage.write(defer_unstarted=True) as storage:
                entered = True
                if authority_scope is not None:
                    self._require_authorization(authority_scope, storage=storage)
                yield storage
        except TransactionAdmissionBusy as error:
            if entered:
                raise
            raise _ProjectionAdmissionBusy from error

    def _authority_scope_for_record(
        self,
        record: RelevanceHostProjectionCoordinationRecord,
        *,
        storage=None,
    ) -> RelevanceHostProjectionMaintenanceAuthorityScope | None:
        if storage is None:
            with self._read_storage() as selected:
                return self._authority_scope_for_record(record, storage=selected)
        return active_relevance_host_projection_maintenance_scope_for_digest(
            authority_scope_digest=record.authorization.payload[
                "maintenance_authority_scope_digest"
            ],
            storage=storage,
        )

    def _acquire_job(self, *, record, authority_scope, now):
        return self._job_custody.acquire_job(
            record=record,
            authority_scope=authority_scope,
            now=now,
        )

    def _active_authority_scopes(self, *, storage=None):
        if storage is not None:
            return list_active_relevance_host_projection_maintenance_scopes(storage=storage)
        with self._read_storage() as selected:
            return self._active_authority_scopes(storage=selected)

    def reconcile(self) -> RelevanceHostProjectionReconciliation:
        """Create or coalesce exact current Jobs; never execute projection work."""
        from .runtime import reconcile_maintenance

        return reconcile_maintenance(self)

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
        """Continue promptly only after a completed durable transition."""
        from .abandonment import recover_scheduled_frozen_index

        if recover_scheduled_frozen_index(self):
            # Retirement releases quarantine; ordinary reconciliation selects the
            # compatible promoted base and creates a separately authorized Job.
            self.reconcile()
            return True
        attempt = self.run_once()
        return attempt.more_work and attempt.state not in {
            RelevanceHostProjectionMaintenanceState.IDLE,
            RelevanceHostProjectionMaintenanceState.RETRY,
            RelevanceHostProjectionMaintenanceState.OUTCOME_UNKNOWN,
        }

    @property
    def app_home(self) -> Path:
        """The resolved home bound to this maintenance owner."""
        return self._app_home

    @contextmanager
    def recovery_snapshot(self):
        """Expose retained recovery evidence under this owner's current read custody."""
        with self._read_storage() as storage:
            yield storage

    @contextmanager
    def recovery_transaction(self):
        """Resolve an operational episode with its evidence in one owner-held writer."""
        with (
            self._storage.open() as storage,
            storage.operational_failure_transaction() as (service, scope),
        ):
            yield storage, service, scope

    def read_recovery_record(self, job_id: str) -> RelevanceHostProjectionCoordinationRecord:
        """Read one exact retained Job without acquiring maintenance work."""
        with self._read_storage() as storage:
            record = storage.projections.get(job_id)
        if record is None:
            raise ValueError("indexing recovery evidence unavailable")
        return record

    def list_unresolved_recovery_records(
        self, *, after_job_id: str = ""
    ) -> tuple[RelevanceHostProjectionCoordinationRecord, ...]:
        """Read the next bounded page for startup observation, without dispatch."""
        with self._read_storage() as storage:
            return storage.projections.list_unresolved_operational_records(
                after_job_id=after_job_id
            )

    def read_exact_recovery_target(
        self, target: RelevanceExactRecoveryTarget
    ) -> RelevanceHostProjectionCoordinationRecord:
        """Read only the target's exact authorization and acquisition generation."""
        with self._read_storage() as storage:
            return target.require_record(storage.projections)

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
        record: RelevanceHostProjectionCoordinationRecord,
    ) -> RelevanceHostProjectionMaintenanceAttempt:
        if record.inflight_operation is not None:
            return self._recover_operation(
                record=record,
                prepared=self._planner.prepare_recovery_for_record(record),
            )
        batch = None
        if (
            record.lifecycle_state is RelevanceHostProjectionLifecycleState.ACTIVE
            and record.checkpoint.indexed_through_revision
            < record.checkpoint.target_corpus_revision
            and (record.base_generation is None or record.checkpoint.revision > 0)
            and (self._native_vector_layouts is None or record.checkpoint.revision > 0)
        ):
            prepared, batch = prepare_with_relevance_host_projection_batch(self, record=record)
        else:
            prepared = self._planner.prepare_for_record(
                record,
                require_maintenance_authorization=self._require_authorization,
            )
        if record.lifecycle_state is RelevanceHostProjectionLifecycleState.PROMOTION_RESERVED:
            if (
                prepared.source_coordinate.corpus_revision
                != record.checkpoint.target_corpus_revision
            ):
                with self._write_projection(prepared.maintenance_authority_scope) as storage:
                    store = storage.projections
                    invalidated = store.invalidate(
                        job_id=record.job_id,
                        authorization_digest=record.authorization_digest,
                        expected_lifecycle_state=record.lifecycle_state,
                        expected_acquisition_generation=record.acquisition_generation,
                        expected_checkpoint_revision=record.checkpoint.revision,
                        expected_target_revision=record.checkpoint.target_revision,
                        now=self._now(),
                    )
                    self._job_custody.terminalize_job(
                        invalidated.job_id, JobState.FAILED, storage=storage
                    )
                return _attempt(
                    RelevanceHostProjectionMaintenanceState.INVALIDATED,
                    "relevance.maintenance.target_advanced_before_promotion",
                    invalidated,
                )
            with self._write_projection(prepared.maintenance_authority_scope) as storage:
                store = storage.projections
                promoted = store.promote(
                    job_id=record.job_id,
                    authorization_digest=record.authorization_digest,
                    expected_acquisition_generation=record.acquisition_generation,
                    expected_checkpoint_revision=record.checkpoint.revision,
                    expected_target_revision=record.checkpoint.target_revision,
                    now=self._now(),
                )
                self._job_custody.terminalize_job(
                    promoted.job_id, JobState.COMPLETED, storage=storage
                )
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
            with self._write_projection(prepared.maintenance_authority_scope) as storage:
                store = storage.projections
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
        if record.checkpoint.revision == 0:
            prepare_native_projection(self, record, prepared)
        if record.base_generation is not None and record.checkpoint.revision == 0:
            base = record.base_generation
            return execute_after_operation_admission(
                self,
                record=record,
                prepared=prepared,
                batch=None,
                operation_kind=RelevanceHostProjectionOperationKind.SEED,
                from_revision=0,
                through_revision=base.indexed_through_revision,
            )
        if record.checkpoint.indexed_through_revision < record.checkpoint.target_corpus_revision:
            if batch is None:
                current, batch = self._build_revalidated_batch(record=record, prepared=prepared)
            else:
                current = prepared
            if (
                current.source_coordinate.corpus_revision
                != record.checkpoint.target_corpus_revision
            ):
                return _attempt(
                    RelevanceHostProjectionMaintenanceState.RETRY,
                    "relevance.maintenance.source_advanced_before_batch",
                    record,
                )
            return execute_after_operation_admission(
                self,
                record=record,
                prepared=prepared,
                batch=batch,
                operation_kind=RelevanceHostProjectionOperationKind.APPLY,
                from_revision=batch.from_revision,
                through_revision=batch.through_revision,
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
            with self._write_projection(prepared.maintenance_authority_scope) as storage:
                store = storage.projections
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
        prepare_native_projection(self, record, prepared, build=True)
        return execute_after_operation_admission(
            self,
            record=record,
            prepared=prepared,
            batch=None,
            operation_kind=RelevanceHostProjectionOperationKind.FINALIZE,
            from_revision=record.checkpoint.target_corpus_revision,
            through_revision=record.checkpoint.target_corpus_revision,
        )

    def _execute_operation(
        self,
        *,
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
            storage=self._storage,
        )
        try:
            receipt = self._invoke_worker(
                record=record,
                prepared=prepared,
                operation=operation,
                request=request,
                require_exact_target=True,
            )
        except ProjectionChildNotEntered as error:
            return self._recover_operation(
                record=record,
                prepared=self._planner.prepare_recovery_for_record(record),
                _no_entry=error.proof,
            )
        except ProjectionReadAdmissionBusy:
            # Preserve the exact in-flight operation. Only its durable receipt
            # can establish whether the worker had already performed an effect.
            return database_admission_wait(record)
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
        if receipt is None:
            return database_admission_wait(record)
        return self._settle_known_receipt(
            record=record,
            prepared=prepared,
            operation=operation,
            receipt=receipt,
            recovered=False,
        )

    def _recover_operation(
        self,
        *,
        record: RelevanceHostProjectionCoordinationRecord,
        prepared: PreparedRelevanceHostProjectionRecovery,
        _no_entry=None,
    ) -> RelevanceHostProjectionMaintenanceAttempt:
        operation = record.inflight_operation
        assert operation is not None
        request = _worker_request(
            record=record,
            prepared=prepared,
            operation=operation,
            phase="recover_receipt",
            batch=None,
            storage=self._storage,
        )
        try:
            result = self._invoke_worker(
                record=record,
                prepared=prepared,
                operation=operation,
                request=request,
                require_exact_target=False,
                **({} if _no_entry is None else {"_no_entry": _no_entry}),
            )
        except RelevanceHostProjectionWorkerProofInvalid:
            return self._invalidate_record(
                record=record,
                reason_code="relevance.maintenance.provider_recovery_proof_invalid",
                unresolved_reason="provider_recovery_proof_invalid",
            )
        except ProjectionReadAdmissionBusy:
            return database_admission_wait(record)
        except RelevanceHostProjectionRouteDrifted:
            return self._invalidate_record(
                record=record,
                reason_code="relevance.maintenance.provider_recovery_authority_unavailable",
            )
        except Exception as error:
            # Receipt lookup can be transiently unavailable. Preserve the exact
            # durable operation and retry only the content-free lookup; never
            # rebuild or redispatch its source payload under this operation id.
            report_maintenance_failure(record, error, stage="recover_receipt")
            return _attempt(
                RelevanceHostProjectionMaintenanceState.RETRY,
                "relevance.maintenance.receipt_recovery_unavailable",
                record,
            )
        if result is None:
            return database_admission_wait(record)
        if type(result) is _ValidatedRecoveryOutcome:
            if result.outcome == "outcome_unknown":
                with self._write_projection() as storage:
                    store = storage.projections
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
            with self._write_projection() as storage:
                store = storage.projections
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
                self._job_custody.terminalize_job(
                    invalidated.job_id, JobState.FAILED, storage=storage
                )
            return _attempt(
                RelevanceHostProjectionMaintenanceState.INVALIDATED,
                "relevance.maintenance.provider_operation_not_committed",
                invalidated,
            )
        receipt = result
        return self._settle_known_receipt(
            record=record,
            prepared=prepared,
            operation=operation,
            receipt=receipt,
            recovered=True,
        )

    def _settle_known_receipt(self, **values: Any) -> RelevanceHostProjectionMaintenanceAttempt:
        try:
            return self._settle_receipt(**values)
        except _ProjectionAdmissionBusy:
            # A completed checkpoint remains durable if a later target update
            # must wait. The next poll reads it; no provider work is replayed.
            return database_admission_wait(values["record"])
        except Exception as error:
            report_maintenance_failure(values["record"], error, stage="settle_receipt")
            return _attempt(
                RelevanceHostProjectionMaintenanceState.RETRY,
                "relevance.maintenance.provider_receipt_settlement_retry",
                values["record"],
            )

    def _advance_checkpoint(
        self, *, record, prepared, operation, receipt, recovered, effective_coverage
    ):
        if (
            type(self) is RelevanceHostProjectionMaintenanceService
            and all(
                getattr(getattr(self, name), "__func__", None) is original
                for name, original in _FIXED_WRITER_METHODS
            )
            and uses_original_projection_writer(self._storage)
        ):
            return advance_projection_checkpoint_fixed(
                self,
                record=record,
                prepared=prepared,
                operation=operation,
                receipt=receipt,
                recovered=recovered,
                effective_coverage=effective_coverage,
            )
        with self._write_projection(
            None if recovered else prepared.maintenance_authority_scope
        ) as storage:
            store = storage.projections
            return store.advance_checkpoint(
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

    def _settle_receipt(
        self,
        *,
        record: RelevanceHostProjectionCoordinationRecord,
        prepared: PreparedRelevanceHostProjectionOperation,
        operation: RelevanceHostProjectionOperation,
        receipt: _ValidatedReceipt,
        recovered: bool,
    ) -> RelevanceHostProjectionMaintenanceAttempt:
        if not recovered and type(prepared) is PreparedRelevanceHostProjectionRecovery:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "ordinary relevance receipt lost its maintenance authority"
            )
        effective_coverage = (
            RelevanceHostProjectionCoverageState.PARTIAL
            if receipt.provider_coverage is RelevanceHostProjectionCoverageState.PARTIAL
            else (
                RelevanceHostProjectionCoverageState.COMPLETE
                if receipt.indexed_through_revision == record.checkpoint.target_corpus_revision
                else RelevanceHostProjectionCoverageState.LAGGING
            )
        )
        try:
            settled = self._advance_checkpoint(
                record=record,
                prepared=prepared,
                operation=operation,
                receipt=receipt,
                recovered=recovered,
                effective_coverage=effective_coverage,
            )
        except _ProjectionAdmissionBusy:
            # Keep the exact operation for receipt recovery; never redispatch.
            return database_admission_wait(record)
        if operation.operation_kind is RelevanceHostProjectionOperationKind.FINALIZE and (
            receipt.provider_coverage is not RelevanceHostProjectionCoverageState.COMPLETE
            or receipt.readiness != "ready"
        ):
            with self._write_projection() as storage:
                store = storage.projections
                invalidated = store.invalidate(
                    job_id=settled.job_id,
                    authorization_digest=settled.authorization_digest,
                    expected_lifecycle_state=settled.lifecycle_state,
                    expected_acquisition_generation=settled.acquisition_generation,
                    expected_checkpoint_revision=settled.checkpoint.revision,
                    expected_target_revision=settled.checkpoint.target_revision,
                    now=self._now(),
                )
                self._job_custody.terminalize_job(
                    invalidated.job_id, JobState.FAILED, storage=storage
                )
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
            from ..runtime.planner_facts import try_revalidate_settled_text

            current = try_revalidate_settled_text(
                self._planner,
                record=settled,
                prepared=prepared,
                require_maintenance_authorization=self._require_authorization,
            )
            if current is None:
                current = self._planner.revalidate_prepared(
                    record=settled,
                    prepared=prepared,
                    require_maintenance_authorization=self._require_authorization,
                )
        except RelevanceHostProjectionSourceAdvanced:
            # The exact receipt is already durable. Defer only the new source
            # plan; the next poll observes growth without replaying this effect.
            current = None
        except RelevanceHostProjectionRouteDrifted:
            with self._write_projection() as storage:
                store = storage.projections
                invalidated = store.invalidate(
                    job_id=settled.job_id,
                    authorization_digest=settled.authorization_digest,
                    expected_lifecycle_state=settled.lifecycle_state,
                    expected_acquisition_generation=settled.acquisition_generation,
                    expected_checkpoint_revision=settled.checkpoint.revision,
                    expected_target_revision=settled.checkpoint.target_revision,
                    now=self._now(),
                )
                self._job_custody.terminalize_job(
                    invalidated.job_id, JobState.FAILED, storage=storage
                )
            return _attempt(
                RelevanceHostProjectionMaintenanceState.INVALIDATED,
                "relevance.maintenance.route_drifted_after_receipt",
                invalidated,
            )
        if current is not None and (
            current.source_coordinate.corpus_revision > settled.checkpoint.target_corpus_revision
        ):
            with self._write_projection(current.maintenance_authority_scope) as storage:
                store = storage.projections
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
        _no_entry=None,
    ) -> _ValidatedReceipt | _ValidatedRecoveryOutcome | None:
        return self._worker_invoker.invoke(
            record=record,
            prepared=prepared,
            operation=operation,
            request=request,
            require_exact_target=require_exact_target,
            **({} if _no_entry is None else {"_no_entry": _no_entry}),
        )

    def _build_revalidated_batch(self, *, record, prepared):
        return build_revalidated_relevance_host_projection_batch(
            self, record=record, prepared=prepared
        )

    def _build_batch(
        self,
        *,
        record: RelevanceHostProjectionCoordinationRecord,
        prepared: PreparedRelevanceHostProjection,
    ) -> RelevanceHostProjectionBatch:
        return build_relevance_host_projection_batch(self, record=record, prepared=prepared)

    def _invalidate_record(
        self,
        *,
        record: RelevanceHostProjectionCoordinationRecord,
        reason_code: str,
        unresolved_reason: str = "provider_recovery_authority_unavailable",
    ) -> RelevanceHostProjectionMaintenanceAttempt:
        try:
            with self._write_projection() as storage:
                store = storage.projections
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
                self._job_custody.terminalize_job(
                    invalidated.job_id, JobState.FAILED, storage=storage
                )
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

_FIXED_WRITER_METHODS = tuple(
    (name, getattr(RelevanceHostProjectionMaintenanceService, name))
    for name in ("_require_authorization", "_write_projection")
)
