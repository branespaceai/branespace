"""Production lifecycle composition for host-local relevance maintenance."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.data_layer.sqlite.database.manager import DatabaseConnection, DatabaseSessionFactory
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.sqlite.transactions.admission import SQLiteWriteAdmissionBusy
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.relevance.host_projection_jobs import (
    MAX_RELEVANCE_HOST_PROJECTION_REVISION,
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionLifecycleState,
)
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)
from branespace.kernel.ports.substrate.secrets import SecretVault

from ..sources.canonical import canonical_source_corpus_revision
from ..sources.coordinates import RelevanceHostLocalSourceCoordinate
from ..sources.routes import SealedRelevanceRoute
from .contracts import (
    RelevanceHostProjectionEmbeddingPreplanResolver,
    RelevanceHostProjectionMaintenanceAttempt,
    RelevanceHostProjectionMaintenanceState,
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceHostProjectionPermissionUnavailable,
    RelevanceHostProjectionProviderPlanCompleter,
    RelevanceHostProjectionRouteDrifted,
    _attempt,
)
from .custody import database_admission_wait
from .diagnostics import report_maintenance_failure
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

    def stop(self, *, timeout_seconds: float = 5.0) -> None:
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
            with self.service._database_sessions.readonly() as connection:
                latest = SQLiteRelevanceHostProjectionCoordinationStore(
                    connection
                ).get_latest_for_source(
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
    database_sessions: DatabaseSessionFactory,
    resolve_embedding_preplan: RelevanceHostProjectionEmbeddingPreplanResolver,
    complete_provider_plan: RelevanceHostProjectionProviderPlanCompleter,
    vault: SecretVault | None = None,
    poll_interval_seconds: float = 5.0,
    max_attempts_per_cycle: int = 4,
) -> RelevanceHostProjectionMaintenanceRuntime:
    """Compose the stable server-owned maintenance service and worker shell."""

    service = RelevanceHostProjectionMaintenanceService(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        database_sessions=database_sessions,
        resolve_embedding_preplan=resolve_embedding_preplan,
        complete_provider_plan=complete_provider_plan,
        vault=vault,
    )

    def reconcile() -> None:
        service.reconcile()

    worker = RelevanceHostProjectionMaintenanceWorker(
        reconcile=reconcile,
        run_once=service.run_once_more_work,
        poll_interval_seconds=poll_interval_seconds,
        max_attempts_per_cycle=max_attempts_per_cycle,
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


def read_abandonment_proof(connection, record):
    """Expose the owner's exact abandonment proof on a caller-owned snapshot."""
    from branespace.data_layer.sqlite.relevance.projections.abandonments import read_abandonment

    return read_abandonment(connection, record)


def read_promoted_recovery_record(connection, maintenance_route_digest):
    """Read the currently promoted record without acquiring or replaying work."""
    return SQLiteRelevanceHostProjectionCoordinationStore(connection).get_promoted_for_route(
        maintenance_route_digest
    )


def read_recovery_record(
    connection: DatabaseConnection, job_id: str
) -> RelevanceHostProjectionCoordinationRecord | None:
    """Read exact maintenance evidence using the caller's transaction custody."""
    return SQLiteRelevanceHostProjectionCoordinationStore(connection).get(job_id)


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
    with owner._database_sessions.readonly() as connection:
        store = SQLiteRelevanceHostProjectionCoordinationStore(connection)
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
    connection: DatabaseConnection, record: RelevanceHostProjectionCoordinationRecord
) -> bool:
    """Fence source and promotion facts inside the caller's resolution transaction."""
    store = SQLiteRelevanceHostProjectionCoordinationStore(connection)
    payload = record.authorization.payload
    return (
        record.lifecycle_state is RelevanceHostProjectionLifecycleState.PROMOTED
        and record.inflight_operation is None
        and record.checkpoint.coverage is RelevanceHostProjectionCoverageState.COMPLETE
        and canonical_source_corpus_revision(connection, record)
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
    from branespace.app.services.governance.notifications.completions import (
        publish_index_completion,
    )
    from branespace.app.services.operational_failures.relevance import (
        capture_active_failure,
        report_maintenance_attempt,
    )

    record = None
    try:
        with owner._database_sessions.existing() as connection:
            store = SQLiteRelevanceHostProjectionCoordinationStore(connection)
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
    captured = capture_active_failure(owner, record)
    attempt = _drive_maintenance_attempt(owner, record, exact=target is not None)
    if attempt.state is RelevanceHostProjectionMaintenanceState.PROMOTED:
        publish_index_completion(owner.app_home, record.job_id)
    report_maintenance_attempt(owner, attempt, captured=captured)
    return attempt


def _drive_maintenance_attempt(owner, record, *, exact: bool):
    stage = "read_job"
    try:
        if record.lifecycle_state is RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN:
            return _attempt(
                RelevanceHostProjectionMaintenanceState.OUTCOME_UNKNOWN,
                "relevance.maintenance.embedding_effect_outcome_unknown",
                record,
                more_work=False,
            )
        with owner._database_sessions.existing() as connection:
            runtime = SQLiteRuntimeStore(connection)
            job = runtime.get_job(record.job_id)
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
        authority_scope = None
        if record.inflight_operation is None:
            try:
                authority_scope = owner._authority_scope_for_record(record)
            except RelevanceHostProjectionPermissionUnavailable:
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
        except SQLiteWriteAdmissionBusy:
            return database_admission_wait(record)
        record = acquired
        stage = "drive"
        with owner._database_sessions.existing() as connection:
            store = SQLiteRelevanceHostProjectionCoordinationStore(connection)
            return owner._drive_acquired(store=store, record=acquired)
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
