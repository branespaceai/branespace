"""Production lifecycle composition for host-local relevance maintenance."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.relevance.host_projection_jobs import (
    MAX_RELEVANCE_HOST_PROJECTION_REVISION,
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionLifecycleState,
)
from branespace.kernel.ports.relevance.native_vector_layouts import (
    NativeVectorLayoutOutcomeUnknown,
    NativeVectorLayoutPreconditionUnavailable,
    NativeVectorLayoutProvisioner,
)
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy

from ..sources.canonical import canonical_source_corpus_revision
from ..sources.coordinates import RelevanceHostLocalSourceCoordinate
from ..sources.routes import SealedRelevanceRoute
from .authorization import relevance_host_projection_maintenance_scope_matches_route
from .contracts import (
    RelevanceFrozenProjectionObserved,
    RelevanceHostProjectionEmbeddingPreplanResolver,
    RelevanceHostProjectionMaintenanceAttempt,
    RelevanceHostProjectionMaintenanceState,
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceHostProjectionPermissionUnavailable,
    RelevanceHostProjectionPlanRevalidator,
    RelevanceHostProjectionProviderPlanCompleter,
    RelevanceHostProjectionRouteDrifted,
    RelevanceHostProjectionSourceAdvanced,
    _attempt,
)
from .contracts import (
    record_matches_prepared as _record_matches_prepared,
)
from .contracts import (
    same_relevance_host_projection_ranking_recipe as _same_ranking_recipe,
)
from .custody import _ProjectionAdmissionBusy, database_admission_wait
from .diagnostics import report_maintenance_failure
from .planning import (
    promoted_source_generation,
)
from .service import (
    RelevanceHostProjectionMaintenanceService,
    RelevanceHostProjectionReconciliation,
)
from .worker import (
    RelevanceHostProjectionMaintenanceWorker,
    RelevanceMaintenanceWorkerSnapshot,
)


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionMaintenanceRuntime:
    """One process-local shell around durable reconciliation and attempts."""

    service: RelevanceHostProjectionMaintenanceService = field(repr=False)
    worker: RelevanceHostProjectionMaintenanceWorker = field(repr=False)

    def __post_init__(self) -> None:
        if (
            type(self.service) is not RelevanceHostProjectionMaintenanceService
            or type(self.worker) is not RelevanceHostProjectionMaintenanceWorker
        ):
            raise ValueError("relevance maintenance runtime is unavailable")

    def start(self) -> None:
        """Start startup reconciliation and bounded background polling."""

        from branespace.app.services.operational_failures.relevance import (
            reconcile_existing_indexing_failures,
        )

        reconcile_existing_indexing_failures(self.service)
        self.worker.start()

    def begin_shutdown(self) -> None:
        self.worker.begin_shutdown()

    def stop(self, *, timeout_seconds: float | None = 5.0) -> None:
        self.worker.stop(timeout_seconds=timeout_seconds)

    def wake(self) -> None:
        """Wake the worker after an authorized source/configuration change."""

        self.worker.wake()

    def incremental_maintenance_pending(
        self,
        *,
        sealed_route: SealedRelevanceRoute,
        source_coordinate: RelevanceHostLocalSourceCoordinate,
        promoted_record: RelevanceHostProjectionCoordinationRecord,
    ) -> bool:
        """Observe scheduled incremental admission; never plan, wake or acquire work.

        Query preparation separately proves the promoted target/recipe and current
        model authority. Only an unchanged target with a successful predecessor,
        its exact active grant and a running owner admits this narrow wait state.
        """
        if not self.snapshot.running or (
            promoted_record.authorization.target_generation.generation
            >= MAX_RELEVANCE_HOST_PROJECTION_REVISION
        ):
            return False
        try:
            # Share reconciliation's bounded registry/read-health admission
            # gate; one readable grant alone does not prove that polling can
            # enumerate and admit work for this source.
            scope = next(
                (
                    item
                    for item in self.service._active_authority_scopes()
                    if item.digest
                    == promoted_record.authorization.payload["maintenance_authority_scope_digest"]
                ),
                None,
            )
            if scope is None:
                return False
            self.service._require_authorization(scope)
            self.service._planner._worker_for_route(sealed_route)
            with self.service._read_storage() as storage:
                latest = storage.projections.get_latest_for_source(
                    source_plugin_id=sealed_route.dataset.source_plugin_id,
                    source_authority_id=source_coordinate.source_authority_id,
                    source_corpus_id=source_coordinate.source_corpus_id,
                )
            # The worker can admit or promote the successor while the query
            # validates its older snapshot. That is still a deferrable read,
            # provided the exact target/authority did not change or fail.
            return (
                latest is not None
                and latest.lifecycle_state
                in {
                    RelevanceHostProjectionLifecycleState.ACTIVE,
                    RelevanceHostProjectionLifecycleState.PROMOTION_RESERVED,
                    RelevanceHostProjectionLifecycleState.PROMOTED,
                }
                and latest.maintenance_route_digest == promoted_record.maintenance_route_digest
                and all(
                    latest.authorization.payload[key] == promoted_record.authorization.payload[key]
                    for key in (
                        "embedding_target_digest",
                        "embedding_binding_digest",
                        "maintenance_authority_scope_digest",
                    )
                )
                and self.snapshot.running
            )
        except RelevanceHostProjectionMaintenanceUnavailable:
            return False

    def reconcile(self) -> RelevanceHostProjectionReconciliation:
        """Manually discover/coalesce Jobs without doing projection work."""

        return self.service.reconcile()

    def run_once(self) -> RelevanceHostProjectionMaintenanceAttempt:
        """Manually execute at most one durable transition."""

        return self.service.run_once()

    @property
    def snapshot(self) -> RelevanceMaintenanceWorkerSnapshot:
        return self.worker.snapshot


def create_relevance_host_projection_maintenance_runtime(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    resolve_embedding_preplan: RelevanceHostProjectionEmbeddingPreplanResolver,
    complete_provider_plan: RelevanceHostProjectionProviderPlanCompleter,
    revalidate_provider_plan: RelevanceHostProjectionPlanRevalidator | None = None,
    vault: SecretVault | None = None,
    native_vector_layouts: NativeVectorLayoutProvisioner | None = None,
    poll_interval_seconds: float = 5.0,
    max_attempts_per_cycle: int = 4,
    provider_planning_scope: Callable[[], AbstractContextManager] | None = None,
    projection_storage=None,
    inspection_configuration=None,
) -> RelevanceHostProjectionMaintenanceRuntime:
    """Compose the stable server-owned maintenance service and worker shell."""

    service = RelevanceHostProjectionMaintenanceService(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        resolve_embedding_preplan=resolve_embedding_preplan,
        complete_provider_plan=complete_provider_plan,
        revalidate_provider_plan=revalidate_provider_plan,
        projection_storage=projection_storage,
        inspection_configuration=inspection_configuration,
        vault=vault,
        native_vector_layouts=native_vector_layouts,
        provider_planning_scope=provider_planning_scope,
    )

    def reconcile() -> None:
        service.reconcile()

    worker = RelevanceHostProjectionMaintenanceWorker(
        reconcile=reconcile,
        run_once=service.run_once_more_work,
        poll_interval_seconds=poll_interval_seconds,
        max_attempts_per_cycle=max_attempts_per_cycle,
        local_changes=(
            service._storage.provider.local_changes
            if hasattr(type(service._storage.provider), "local_changes")
            else None
        ),
    )
    return RelevanceHostProjectionMaintenanceRuntime(service=service, worker=worker)


__all__ = (
    "RelevanceHostProjectionMaintenanceRuntime",
    "create_relevance_host_projection_maintenance_runtime",
)


class RelevanceExactRecoveryUnavailable(RelevanceHostProjectionMaintenanceUnavailable):
    """The observed exact recovery target no longer authorizes an attempt."""


@dataclass(frozen=True, slots=True)
class RelevanceExactRecoveryTarget:
    job_id: str
    authorization_digest: str
    acquisition_generation: int

    def require_record(self, store) -> RelevanceHostProjectionCoordinationRecord:
        record = store.get(self.job_id)
        if (
            record is None
            or record.authorization_digest != self.authorization_digest
            or type(self.acquisition_generation) is not int
            or record.acquisition_generation != self.acquisition_generation
            or record.lifecycle_state
            not in {
                RelevanceHostProjectionLifecycleState.ACTIVE,
                RelevanceHostProjectionLifecycleState.PROMOTION_RESERVED,
                RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN,
            }
        ):
            raise RelevanceExactRecoveryUnavailable("indexing recovery target changed")
        return record


def require_current_recovery_target(
    owner: RelevanceHostProjectionMaintenanceService,
    record: RelevanceHostProjectionCoordinationRecord,
) -> None:
    """Recheck mounted binding and live grants before acquiring this exact Job."""
    try:
        if record.inflight_operation is not None:
            owner._planner.prepare_recovery_for_record(record)
        else:
            owner._planner.prepare_for_record(
                record, require_maintenance_authorization=owner._require_authorization
            )
    except Exception as exc:
        raise RelevanceExactRecoveryUnavailable("indexing recovery is unavailable") from exc


def current_promotion_is_complete(
    owner: RelevanceHostProjectionMaintenanceService,
    record: RelevanceHostProjectionCoordinationRecord,
) -> bool:
    """Revalidate the exact completed promotion against live authority and source."""
    if (
        record.lifecycle_state is not RelevanceHostProjectionLifecycleState.PROMOTED
        or record.inflight_operation is not None
        or record.checkpoint.coverage is not RelevanceHostProjectionCoverageState.COMPLETE
    ):
        return False
    prepared = owner._planner.prepare_for_record(
        record, require_maintenance_authorization=owner._require_authorization
    )
    if prepared.source_coordinate.corpus_revision != record.checkpoint.target_corpus_revision:
        return False
    with owner._read_storage() as storage:
        store = storage.projections
        current = store.get(record.job_id)
        payload = record.authorization.payload
        blocked = store.get_build_for_source(
            source_authority_id=payload["source_authority_id"],
            source_corpus_id=payload["source_corpus_id"],
            source_plugin_id=payload["source_plugin_id"],
        )
        return (
            current == record
            and blocked is None
            and store.get_promoted_for_route(record.maintenance_route_digest) == record
        )


def promotion_metadata_is_current(
    record: RelevanceHostProjectionCoordinationRecord,
    *,
    storage,
) -> bool:
    """Fence source and promotion facts inside the caller's resolution transaction."""
    store = storage.projections
    payload = record.authorization.payload
    return (
        record.lifecycle_state is RelevanceHostProjectionLifecycleState.PROMOTED
        and record.inflight_operation is None
        and record.checkpoint.coverage is RelevanceHostProjectionCoverageState.COMPLETE
        and canonical_source_corpus_revision(record, storage=storage.source)
        == record.checkpoint.target_corpus_revision
        and store.get(record.job_id) == record
        and store.get_build_for_source(
            source_authority_id=payload["source_authority_id"],
            source_corpus_id=payload["source_corpus_id"],
            source_plugin_id=payload["source_plugin_id"],
        )
        is None
        and store.get_promoted_for_route(record.maintenance_route_digest) == record
    )


def run_maintenance_attempt(
    owner: RelevanceHostProjectionMaintenanceService,
    *,
    target: RelevanceExactRecoveryTarget | None = None,
) -> RelevanceHostProjectionMaintenanceAttempt:
    planning_scope = getattr(owner, "_provider_planning_scope", None)
    with nullcontext() if planning_scope is None else planning_scope():
        return _run_maintenance_attempt(owner, target=target)


class _FailureCaptureUnavailable(RuntimeError):
    """Optional reporting lookup failed; discard its shared read before proceeding."""


def _run_maintenance_attempt(
    owner: RelevanceHostProjectionMaintenanceService,
    *,
    target: RelevanceExactRecoveryTarget | None,
) -> RelevanceHostProjectionMaintenanceAttempt:
    from branespace.app.services.operational_failures.relevance import (
        capture_active_failure,
        report_maintenance_attempt,
    )

    record = None
    captured = None
    try:
        # Only the optional reporting read may fall back. Its whole snapshot
        # closes first, then required Job/grant inputs are acquired afresh.
        # No operation, writer or provider effect has started at this point.
        for capture_failure in (True, False):
            job, authority_scope, permission_unavailable = None, None, False
            try:
                with owner._read_storage() as storage:
                    store = storage.projections
                    if target is None:
                        records = store.list_recoverable(limit=1)
                        if not records:
                            return _attempt(
                                RelevanceHostProjectionMaintenanceState.IDLE,
                                "relevance.maintenance.idle",
                            )
                        record = records[0]
                    else:
                        record = target.require_record(store)
                    if (
                        record.lifecycle_state
                        is not RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN
                    ):
                        job = storage.runtime.get_job(record.job_id)
                    if record.inflight_operation is None and record.lifecycle_state in {
                        RelevanceHostProjectionLifecycleState.ACTIVE,
                        RelevanceHostProjectionLifecycleState.PROMOTION_RESERVED,
                    }:
                        try:
                            authority_scope = owner._authority_scope_for_record(
                                record, storage=storage
                            )
                        except RelevanceHostProjectionPermissionUnavailable:
                            permission_unavailable = True
                    if capture_failure:
                        try:
                            captured = capture_active_failure(owner, record, storage=storage)
                        except Exception as error:
                            raise _FailureCaptureUnavailable from error
            except _FailureCaptureUnavailable:
                continue
            break
    except RelevanceExactRecoveryUnavailable:
        raise
    except Exception as error:
        report_maintenance_failure(record, error, stage="select")
        attempt = _attempt(
            RelevanceHostProjectionMaintenanceState.RETRY,
            "relevance.maintenance.retry",
            more_work=True,
        )
        report_maintenance_attempt(owner, attempt)
        return attempt
    attempt = _drive_maintenance_attempt(
        owner,
        record,
        exact=target is not None,
        job=job,
        authority_scope=authority_scope,
        permission_unavailable=permission_unavailable,
    )
    # Routine index completion stays in owner facts; only actionable failures
    # and proved recovery belong in operational reporting.
    report_maintenance_attempt(owner, attempt, captured=captured)
    return attempt


def _drive_maintenance_attempt(
    owner, record, *, exact: bool, job, authority_scope, permission_unavailable: bool
):
    stage = "read_job"
    try:
        if record.lifecycle_state is RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN:
            return _attempt(
                RelevanceHostProjectionMaintenanceState.OUTCOME_UNKNOWN,
                "relevance.maintenance.embedding_effect_outcome_unknown",
                record,
                more_work=False,
            )
        if job is None:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance projection Job disappeared"
            )
        if record.lifecycle_state is RelevanceHostProjectionLifecycleState.PROMOTED:
            owner._job_custody.terminalize_job(record.job_id, JobState.COMPLETED)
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
            owner._job_custody.terminalize_job(record.job_id, terminal)
            return _attempt(
                RelevanceHostProjectionMaintenanceState.INVALIDATED,
                "relevance.maintenance.job_terminalized",
                record,
            )
        if exact:
            stage = "recovery_check"
            require_current_recovery_target(owner, record)
        stage = "authority"
        if record.inflight_operation is None:
            if permission_unavailable:
                return _attempt(
                    RelevanceHostProjectionMaintenanceState.RETRY,
                    "relevance.maintenance.permission_registry_unavailable",
                    record,
                    more_work=False,
                )
            if authority_scope is None:
                invalidated = owner._job_custody.invalidate_if_maintenance_unauthorized(
                    record=record,
                    now=owner._now(),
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
        stage = "acquire"
        try:
            acquired = owner._acquire_job(
                record=record,
                authority_scope=authority_scope,
                now=owner._now(),
            )
        except TransactionAdmissionBusy:
            return database_admission_wait(record)
        record = acquired
        stage = "drive"
        try:
            return owner._drive_acquired(record=acquired)
        except _ProjectionAdmissionBusy:
            return database_admission_wait(acquired)
        except RelevanceHostProjectionSourceAdvanced:
            with owner._read_storage() as storage:
                current = storage.projections.get(acquired.job_id)
            if current != acquired or acquired.inflight_operation is not None:
                raise
            return _attempt(
                RelevanceHostProjectionMaintenanceState.RETRY,
                "relevance.maintenance.source_advanced_before_plan",
                acquired,
                more_work=False,
            )
    except RelevanceExactRecoveryUnavailable:
        raise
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
        return owner._invalidate_record(
            record=record, reason_code="relevance.maintenance.route_drifted"
        )
    except NativeVectorLayoutPreconditionUnavailable:
        # The adapter rejected this new step before entering its DDL intent.
        # Its durable observation is enough; polling adds no unexpected failure.
        return _attempt(
            RelevanceHostProjectionMaintenanceState.RETRY,
            "relevance.maintenance.native_layout_precondition_unavailable",
            record,
            more_work=False,
        )
    except NativeVectorLayoutOutcomeUnknown as error:
        # The native owner retains its own DDL intent, independently of an
        # embedding operation. Reinspection is not permission to repeat DDL.
        # A retained absence adds no diagnostic beyond the original failure.
        if error.__cause__ is not None:
            report_maintenance_failure(record, error, stage=stage)
        return _attempt(
            RelevanceHostProjectionMaintenanceState.OUTCOME_UNKNOWN,
            "relevance.maintenance.native_layout_outcome_unknown",
            record,
            more_work=False,
        )
    except Exception as error:
        report_maintenance_failure(record, error, stage=stage)
        if record is not None and record.inflight_operation is not None:
            return owner._invalidate_record(
                record=record,
                reason_code="relevance.maintenance.embedding_effect_outcome_unknown",
            )
        return _attempt(
            RelevanceHostProjectionMaintenanceState.RETRY,
            "relevance.maintenance.retry",
            record,
            more_work=True,
        )


def _reconcile_host_inputs(owner):
    """Acquire bounded host inputs once; no provider code runs in this snapshot."""
    pending, unavailable = [], 0
    frozen = []
    with owner._read_storage() as storage:
        active_scopes = owner._active_authority_scopes(storage=storage)
        if not active_scopes:
            return active_scopes, (), 0, ()
        sources, records_by_plugin = owner._planner.source_catalogs(storage=storage)
        for source in sources:
            if not source.semantic_facets:
                continue
            records = records_by_plugin.get(source.source_plugin_id, ())
            try:
                inputs = owner._planner.prepare_reconciliation_inputs(
                    source=source,
                    records=records,
                    active_scopes=active_scopes,
                    storage=storage,
                )
            except RelevanceFrozenProjectionObserved as error:
                frozen.append(error.job_id)
                unavailable += 1
                continue
            except Exception:
                unavailable += 1
                continue
            if inputs is not None:
                pending.append((source, records, inputs))
    return active_scopes, tuple(pending), unavailable, tuple(frozen)


def reconcile_maintenance(owner) -> RelevanceHostProjectionReconciliation:
    """Create or coalesce exact current Jobs; never execute projection work."""
    created = 0
    coalesced = 0
    unavailable = 0
    owner._automatic_recovery_jobs = ()
    try:
        active_scopes, pending, unavailable, frozen = _reconcile_host_inputs(owner)
        owner._automatic_recovery_jobs = frozen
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

    for source, records, inputs in pending:
        try:
            planning_scope = getattr(owner, "_provider_planning_scope", None)
            with nullcontext() if planning_scope is None else planning_scope():
                authorization = owner._planner._authorization_from_inputs(
                    source=source,
                    records=records,
                    inputs=inputs,
                )
                maintenance_route_digest = authorization.source_coordinate.maintenance_route_digest(
                    authorization.sealed_route
                )
                coordinate = authorization.source_coordinate
                with owner._read_storage() as storage:
                    owner._require_authorization(
                        authorization.maintenance_authority_scope, storage=storage
                    )
                    store = storage.projections
                    build = store.get_build_for_source(
                        source_authority_id=coordinate.source_authority_id,
                        source_corpus_id=coordinate.source_corpus_id,
                        source_plugin_id=source.source_plugin_id,
                    )
                    promoted = promoted_source_generation(
                        store, sealed_route=authorization.sealed_route, source_coordinate=coordinate
                    )
                    previous = store.get_latest_for_source(
                        source_plugin_id=source.source_plugin_id,
                        source_authority_id=coordinate.source_authority_id,
                        source_corpus_id=coordinate.source_corpus_id,
                    )
                if build is not None and build.lifecycle_state is (
                    RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN
                ):
                    unavailable += 1
                    continue
                if build is not None:
                    build_authorization = owner._planner.prepare_authorization_route(
                        source=source,
                        records=records,
                        generation=build.authorization.target_generation.generation,
                        admit_route=admit_route,
                    )
                    build_route = owner._planner.complete_authorization_route(
                        authorization=build_authorization,
                        require_maintenance_authorization=owner._require_authorization,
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
                        with owner._write_projection(
                            build_route.maintenance_authority_scope
                        ) as storage:
                            store = storage.projections
                            store.coalesce_target(
                                job_id=build.job_id,
                                authorization_digest=build.authorization_digest,
                                expected_target_revision=build.checkpoint.target_revision,
                                target_corpus_revision=build_route.source_coordinate.corpus_revision,
                                now=owner._now(),
                            )
                        coalesced += 1
                    continue
                next_route = owner._planner.complete_authorization_route(
                    authorization=authorization,
                    require_maintenance_authorization=owner._require_authorization,
                )
                from .operator import changed_embedding_target

                if previous is not None and changed_embedding_target(
                    promoted or previous, authorization
                ):
                    # A saved setting and an existing permission are not rebuild consent.
                    continue
                if promoted is not None and (
                    promoted.maintenance_route_digest == maintenance_route_digest
                    and promoted.checkpoint.indexed_through_revision
                    == next_route.source_coordinate.corpus_revision
                    and _same_ranking_recipe(
                        promoted.ranking_descriptor, next_route.provider_plan.ranking_descriptor
                    )
                    and not changed_embedding_target(promoted, authorization)
                ):
                    continue
                owner._job_custody.create_job(
                    route=next_route,
                    promoted=promoted,
                    now=owner._now(),
                )
                created += 1
        except RelevanceHostProjectionMaintenanceUnavailable:
            unavailable += 1
        except Exception:
            unavailable += 1
    return RelevanceHostProjectionReconciliation(created, coalesced, unavailable)
