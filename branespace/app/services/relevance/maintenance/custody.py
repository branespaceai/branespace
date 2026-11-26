"""Atomic generic-Job and projection-coordination custody."""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING

from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)

if TYPE_CHECKING:
    from .runtime import RelevanceExactRecoveryTarget

from pathlib import Path

from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionGeneration,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionJobMetadata,
    RelevanceHostProjectionOperationKind,
)
from branespace.kernel.domain.relevance.host_projection_maintenance_authority import (
    RelevanceHostProjectionMaintenanceAuthorityScope,
    relevance_host_projection_maintenance_grant,
)

from ..persistence.projections import projection_storage_owner, uses_original_projection_writer
from .authorization import (
    relevance_host_projection_maintenance_scope_from_record,
    require_relevance_host_projection_maintenance_grant_record,
    require_relevance_host_projection_maintenance_scope_record,
)
from .contracts import (
    RELEVANCE_HOST_PROJECTION_ACTOR_ID,
    PreparedRelevanceHostProjection,
    RelevanceHostProjectionMaintenanceState,
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceHostProjectionPermissionUnavailable,
    RelevanceReindexConflict,
    _attempt,
    embedding_plan_reuses_promoted_generation,
)


class _ProjectionAdmissionBusy(RuntimeError):
    """The host projection transaction could not enter its body."""


def database_admission_wait(record):
    """Leave queued work and any already observed failure in their current state."""
    return _attempt(
        RelevanceHostProjectionMaintenanceState.RETRY,
        "relevance.maintenance.database_busy",
        record,
        more_work=False,
    )


def execute_after_operation_admission(
    owner,
    *,
    record,
    prepared,
    batch,
    operation_kind: RelevanceHostProjectionOperationKind,
    from_revision: int,
    through_revision: int,
):
    """Wait only on proven host admission contention, before provider dispatch."""
    try:
        with owner._write_projection(prepared.maintenance_authority_scope) as storage:
            store = storage.projections
            opened = store.begin_operation(
                job_id=record.job_id,
                authorization_digest=record.authorization_digest,
                expected_acquisition_generation=record.acquisition_generation,
                expected_checkpoint_revision=record.checkpoint.revision,
                expected_target_revision=record.checkpoint.target_revision,
                operation_id=owner._operation_id(),
                operation_kind=operation_kind,
                from_revision=from_revision,
                through_revision=through_revision,
                batch_digest=None if batch is None else batch.batch_digest,
                now=owner._now(),
            )
    except _ProjectionAdmissionBusy:
        return database_admission_wait(record)
    return owner._execute_operation(record=opened, prepared=prepared, batch=batch)


def advance_projection_checkpoint_fixed(
    owner, *, record, prepared, operation, receipt, recovered, effective_coverage
):
    """Settle one validated provider receipt through the fixed native owner."""
    from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError
    from branespace.kernel.ports.relevance.projection_commands import (
        ProjectionCommandPermissionDenied,
        ProjectionReceiptSettlement,
    )
    from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy

    command = ProjectionReceiptSettlement(
        owner._storage.history,
        owner._storage._principal,
        record,
        None if recovered else prepared.maintenance_authority_scope,
        operation,
        receipt.indexed_through_revision,
        effective_coverage,
        receipt.digest,
        recovered,
        owner._now(),
    )
    try:
        return owner._storage.execute_command(command)
    except TransactionAdmissionBusy as error:
        # The fixed adapter only classifies contention before body entry.
        raise _ProjectionAdmissionBusy from error
    except (ProjectionCommandPermissionDenied, ScopedPermissionGrantReadError) as error:
        raise RelevanceHostProjectionPermissionUnavailable(
            "relevance maintenance permission is unavailable"
        ) from error


class RelevanceHostProjectionJobCustody:
    """Keep generic Job truth and coordination records in the Core database."""

    def __init__(
        self,
        app_home: Path,
        *,
        storage_provider=None,
        expected_history=None,
        mounted_runtime=None,
        projection_storage=None,
    ) -> None:
        self._app_home = app_home
        self._storage = projection_storage_owner(
            app_home,
            storage_provider=storage_provider,
            expected_history=expected_history,
            mounted_runtime=mounted_runtime,
            shared=projection_storage,
        )

    def create_job(
        self,
        *,
        route: PreparedRelevanceHostProjection,
        promoted: RelevanceHostProjectionCoordinationRecord | None,
        now: str,
        operator_requested: bool = False,
        expected_previous_job_id: str | None = None,
    ) -> RelevanceHostProjectionCoordinationRecord:
        generation = route.provider_plan.ranking_descriptor.index_generation
        maintenance_route_digest = route.source_coordinate.maintenance_route_digest(
            route.sealed_route
        )
        base = None
        if promoted is not None and (
            promoted.authorization.target_generation.projection_space_digest
            == route.provider_plan.ranking_descriptor.projection_space_digest
            and (
                embedding_plan_reuses_promoted_generation(
                    promoted,
                    route.provider_plan,
                    sealed_route=route.sealed_route,
                    source_coordinate=route.source_coordinate,
                )
                or (
                    promoted.maintenance_route_digest == maintenance_route_digest
                    and promoted.authorization.payload["embedding_target_digest"]
                    == route.provider_plan.embedding_target_digest
                    and promoted.authorization.payload["embedding_binding_digest"]
                    == route.provider_plan.embedding_binding_digest
                )
            )
        ):
            base = promoted.as_promoted_base_generation()
        target = RelevanceHostProjectionGeneration(
            generation=generation,
            maintenance_route_digest=maintenance_route_digest,
            projection_space_digest=(
                route.provider_plan.ranking_descriptor.projection_space_digest
            ),
            base_generation_digest=None if base is None else base.digest,
        )
        metadata = RelevanceHostProjectionJobMetadata.from_parts(
            operation_route_digest=route.sealed_route.operation_route_digest,
            source_authority_id=route.source_coordinate.source_authority_id,
            source_corpus_id=route.source_coordinate.source_corpus_id,
            privacy_scope_digest=route.source_coordinate.privacy_scope_digest,
            tenant_scope_digest=route.source_coordinate.tenant_scope_digest,
            source_plugin_id=route.source.source_plugin_id,
            facet_set=route.source_coordinate.facet_set,
            provider_id=route.sealed_route.provider.provider_id,
            provider_plugin_id=route.sealed_route.provider.provider_plugin_id,
            provider_runtime_artifact_digest=(
                route.sealed_route.provider.provider_runtime_artifact_digest
            ),
            embedding_target_digest=route.provider_plan.embedding_target_digest,
            embedding_binding_digest=route.provider_plan.embedding_binding_digest,
            target_generation=target,
            base_generation=base,
            ranking_descriptor=route.provider_plan.ranking_descriptor,
            maintenance_authority_scope_digest=(
                route.source_coordinate.maintenance_authority_scope_digest
            ),
        )
        with self._storage.write() as storage:
            store = storage.projections
            scope = storage.scope
            if operator_requested:
                previous = store.get_latest_for_source(
                    source_plugin_id=route.source.source_plugin_id,
                    source_authority_id=route.source_coordinate.source_authority_id,
                    source_corpus_id=route.source_coordinate.source_corpus_id,
                )
                if (None if previous is None else previous.job_id) != expected_previous_job_id:
                    raise RelevanceReindexConflict(
                        "relevance index changed before confirmed Job creation"
                    )
            latest = store.get_latest_for_source_provider(
                source_authority_id=route.source_coordinate.source_authority_id,
                source_corpus_id=route.source_coordinate.source_corpus_id,
                source_plugin_id=route.source.source_plugin_id,
                provider_id=route.sealed_route.provider.provider_id,
                provider_plugin_id=route.sealed_route.provider.provider_plugin_id,
            )
            expected_generation = (
                1 if latest is None else latest.authorization.target_generation.generation + 1
            )
            if generation != expected_generation:
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "relevance projection generation changed before Job creation"
                )
            grant = route.maintenance_authority_scope.grant
            grant_record = self._permission_record(
                storage,
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope_digest=grant.authority_scope_digest,
            )
            if grant_record is None:
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "relevance maintenance permission is needed"
                )
            require_relevance_host_projection_maintenance_grant_record(
                record=grant_record,
                authority_scope=route.maintenance_authority_scope,
            )
            job = storage.jobs.create_job_in_current_transaction(
                scope=scope,
                job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE,
                payload=metadata.payload,
                actor_id=(
                    "ai.branespace.core.relevance.operator"
                    if operator_requested
                    else RELEVANCE_HOST_PROJECTION_ACTOR_ID
                ),
            )
            authorization = RelevanceHostProjectionJobAuthorization.from_metadata(
                job_id=job.id,
                metadata=metadata,
            )
            return store.create(
                scope=scope,
                authorization=authorization,
                target_corpus_revision=route.source_coordinate.corpus_revision,
                now=now,
            )

    def transition_job(self, job_id: str, state: JobState) -> None:
        with self._storage.write() as storage:
            scope = storage.scope
            storage.jobs.transition_job_in_current_transaction(
                scope=scope,
                job_id=job_id,
                state=state,
                actor_id=RELEVANCE_HOST_PROJECTION_ACTOR_ID,
            )

    def _acquire_job_fixed(self, *, record, authority_scope, now):
        from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError
        from branespace.kernel.ports.relevance.projection_commands import (
            ProjectionCommandPermissionDenied,
            ProjectionJobAcquisition,
        )

        try:
            return self._storage.execute_command(
                ProjectionJobAcquisition(
                    self._storage.history,
                    self._storage._principal,
                    record,
                    authority_scope,
                    now,
                )
            )
        except (ProjectionCommandPermissionDenied, ScopedPermissionGrantReadError) as error:
            raise RelevanceHostProjectionPermissionUnavailable(
                "relevance maintenance permission is unavailable"
            ) from error
        except ValueError as error:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance acquisition lost its exact coordination authority"
            ) from error

    def acquire_job(
        self,
        *,
        record: RelevanceHostProjectionCoordinationRecord,
        authority_scope: RelevanceHostProjectionMaintenanceAuthorityScope | None,
        now: str,
    ) -> RelevanceHostProjectionCoordinationRecord:
        """Atomically recheck authority, start the Job, and acquire coordination."""

        if (
            type(self) is RelevanceHostProjectionJobCustody
            and self._permission_record is _FIXED_PERMISSION_READER
            and uses_original_projection_writer(self._storage)
        ):
            return self._acquire_job_fixed(record=record, authority_scope=authority_scope, now=now)
        if authority_scope is None and record.inflight_operation is None:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "ordinary relevance acquisition requires maintenance authority"
            )
        if authority_scope is not None and (
            authority_scope.digest
            != record.authorization.payload["maintenance_authority_scope_digest"]
        ):
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance acquisition authority does not match its Job"
            )
        with self._storage.write(defer_unstarted=True) as storage:
            store = storage.projections
            transaction_scope = storage.scope
            current = store.get(record.job_id)
            if current != record:
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "relevance acquisition lost its exact coordination fence"
                )
            if authority_scope is not None:
                grant = authority_scope.grant
                grant_record = self._permission_record(
                    storage,
                    caller_plugin_id=grant.caller_plugin_id,
                    capability_name=grant.capability_name,
                    risk_class=grant.risk_class,
                    authority_scope_schema_id=grant.authority_scope_schema_id,
                    authority_scope_digest=grant.authority_scope_digest,
                )
                if grant_record is None:
                    raise RelevanceHostProjectionMaintenanceUnavailable(
                        "relevance maintenance permission is needed"
                    )
                require_relevance_host_projection_maintenance_grant_record(
                    record=grant_record,
                    authority_scope=authority_scope,
                )
            job = storage.runtime.get_job(record.job_id)
            if job is None:
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "relevance projection Job disappeared"
                )
            if job.state is JobState.QUEUED:
                storage.jobs.transition_job_in_current_transaction(
                    scope=transaction_scope,
                    job_id=record.job_id,
                    state=JobState.RUNNING,
                    actor_id=RELEVANCE_HOST_PROJECTION_ACTOR_ID,
                )
            elif job.state is not JobState.RUNNING:
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "relevance projection Job is already terminal"
                )
            return store.acquire(
                job_id=record.job_id,
                authorization_digest=record.authorization_digest,
                expected_lifecycle_state=record.lifecycle_state,
                expected_acquisition_generation=record.acquisition_generation,
                now=now,
            )

    def invalidate_if_maintenance_unauthorized(
        self,
        *,
        record: RelevanceHostProjectionCoordinationRecord,
        now: str,
    ) -> RelevanceHostProjectionCoordinationRecord | None:
        """Atomically prove absence/revocation and invalidate one ordinary Job."""

        if record.inflight_operation is not None:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "in-flight relevance work requires content-free recovery"
            )
        authority_scope_digest = record.authorization.payload["maintenance_authority_scope_digest"]
        grant = relevance_host_projection_maintenance_grant(
            authority_scope_digest=authority_scope_digest
        )
        with self._storage.write() as storage:
            store = storage.projections
            transaction_scope = storage.scope
            current = store.get(record.job_id)
            if current != record:
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "relevance invalidation lost its exact coordination fence"
                )
            grant_record = self._permission_record(
                storage,
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope_digest=grant.authority_scope_digest,
            )
            if grant_record is not None:
                relevance_host_projection_maintenance_scope_from_record(
                    record=grant_record,
                    authority_scope_digest=authority_scope_digest,
                )
                if grant_record.status is ScopedPermissionGrantStatus.ACTIVE:
                    require_relevance_host_projection_maintenance_scope_record(
                        record=grant_record,
                        authority_scope_digest=authority_scope_digest,
                    )
                    return None
            invalidated = store.invalidate(
                job_id=current.job_id,
                authorization_digest=current.authorization_digest,
                expected_lifecycle_state=current.lifecycle_state,
                expected_acquisition_generation=current.acquisition_generation,
                expected_checkpoint_revision=current.checkpoint.revision,
                expected_target_revision=current.checkpoint.target_revision,
                now=now,
            )
            job = storage.runtime.get_job(record.job_id)
            if job is None:
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "relevance projection Job disappeared"
                )
            if job.state is JobState.QUEUED:
                storage.jobs.transition_job_in_current_transaction(
                    scope=transaction_scope,
                    job_id=record.job_id,
                    state=JobState.RUNNING,
                    actor_id=RELEVANCE_HOST_PROJECTION_ACTOR_ID,
                )
                job = storage.runtime.get_job(record.job_id)
                assert job is not None
            if job.state is JobState.RUNNING:
                storage.jobs.transition_job_in_current_transaction(
                    scope=transaction_scope,
                    job_id=record.job_id,
                    state=JobState.FAILED,
                    actor_id=RELEVANCE_HOST_PROJECTION_ACTOR_ID,
                )
            else:
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "relevance projection Job is already terminal"
                )
            return invalidated

    @staticmethod
    def _permission_record(storage, **identity):
        try:
            return storage.permission_record(**identity)
        except Exception as exc:
            raise RelevanceHostProjectionPermissionUnavailable(
                "relevance maintenance permission registry is unavailable"
            ) from exc

    def terminalize_job(self, job_id: str, state: JobState, *, storage=None) -> None:
        if state not in {JobState.COMPLETED, JobState.FAILED}:
            raise ValueError("relevance terminal Job state is invalid")
        if storage is None:
            with self._storage.write() as selected:
                return self.terminalize_job(job_id, state, storage=selected)
        scope = storage.scope
        if scope is None:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance terminal Job transition requires its owned writer"
            )
        storage.source._require_current(scope)
        job = storage.runtime.get_job(job_id)
        if job is None:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance projection Job disappeared"
            )
        if job.state is state:
            return
        if job.state is JobState.QUEUED:
            job = storage.jobs.transition_job_in_current_transaction(
                scope=scope,
                job_id=job_id,
                state=JobState.RUNNING,
                actor_id=RELEVANCE_HOST_PROJECTION_ACTOR_ID,
            )
        if job.state is not JobState.RUNNING:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance projection Job is already terminal"
            )
        storage.jobs.transition_job_in_current_transaction(
            scope=scope,
            job_id=job_id,
            state=state,
            actor_id=RELEVANCE_HOST_PROJECTION_ACTOR_ID,
        )


__all__: tuple[str, ...] = ()

_FIXED_PERMISSION_READER = RelevanceHostProjectionJobCustody._permission_record


class _RelevanceProjectionRecoveryCustody:
    """Read retained projection jobs and settle recovery with their transaction owner."""

    __slots__ = ()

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
