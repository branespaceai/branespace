"""Atomic generic-Job and projection-coordination custody."""

from __future__ import annotations

from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    DatabaseSessionFactory,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.admission import (
    SQLiteWriteAdmissionBusy,
    defer_unstarted_write,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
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
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService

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
    store,
    record,
    prepared,
    batch,
    operation_kind: RelevanceHostProjectionOperationKind,
    from_revision: int,
    through_revision: int,
):
    """Wait only on proven host admission contention, before provider dispatch."""
    try:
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
    except SQLiteWriteAdmissionBusy:
        return database_admission_wait(record)
    return owner._execute_operation(store=store, record=opened, prepared=prepared, batch=batch)


class RelevanceHostProjectionJobCustody:
    """Keep generic Job truth and coordination records in the Core database."""

    def __init__(
        self,
        app_home: Path,
        *,
        database_sessions: DatabaseSessionFactory,
    ) -> None:
        self._app_home = app_home
        self._database_sessions = database_sessions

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
        with self._database_sessions.existing() as connection:
            transactions = SQLiteUnitOfWork(connection)
            runtime = RuntimeService(
                runtime=SQLiteRuntimeStore(connection),
                events=SQLiteEventStore(connection),
                transactions=transactions,
            )
            store = SQLiteRelevanceHostProjectionCoordinationStore(
                connection,
                transactions=transactions,
            )
            with transactions.transaction() as scope:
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
                    connection,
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
                job = runtime.create_job_in_current_transaction(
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
        with self._database_sessions.existing() as connection:
            transactions = SQLiteUnitOfWork(connection)
            RuntimeService(
                runtime=SQLiteRuntimeStore(connection),
                events=SQLiteEventStore(connection),
                transactions=transactions,
            ).transition_job(
                job_id=job_id,
                state=state,
                actor_id=RELEVANCE_HOST_PROJECTION_ACTOR_ID,
            )

    def acquire_job(
        self,
        *,
        record: RelevanceHostProjectionCoordinationRecord,
        authority_scope: RelevanceHostProjectionMaintenanceAuthorityScope | None,
        now: str,
    ) -> RelevanceHostProjectionCoordinationRecord:
        """Atomically recheck authority, start the Job, and acquire coordination."""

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
        with self._database_sessions.existing() as connection:
            transactions = SQLiteUnitOfWork(connection)
            runtime_store = SQLiteRuntimeStore(connection)
            runtime = RuntimeService(
                runtime=runtime_store,
                events=SQLiteEventStore(connection),
                transactions=transactions,
            )
            store = SQLiteRelevanceHostProjectionCoordinationStore(
                connection,
                transactions=transactions,
            )
            with (
                defer_unstarted_write(connection),
                transactions.transaction() as transaction_scope,
            ):
                current = store.get(record.job_id)
                if current != record:
                    raise RelevanceHostProjectionMaintenanceUnavailable(
                        "relevance acquisition lost its exact coordination fence"
                    )
                if authority_scope is not None:
                    grant = authority_scope.grant
                    grant_record = self._permission_record(
                        connection,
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
                job = runtime_store.get_job(record.job_id)
                if job is None:
                    raise RelevanceHostProjectionMaintenanceUnavailable(
                        "relevance projection Job disappeared"
                    )
                if job.state is JobState.QUEUED:
                    runtime.transition_job_in_current_transaction(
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
        with self._database_sessions.existing() as connection:
            transactions = SQLiteUnitOfWork(connection)
            runtime_store = SQLiteRuntimeStore(connection)
            runtime = RuntimeService(
                runtime=runtime_store,
                events=SQLiteEventStore(connection),
                transactions=transactions,
            )
            store = SQLiteRelevanceHostProjectionCoordinationStore(
                connection,
                transactions=transactions,
            )
            with transactions.transaction() as transaction_scope:
                current = store.get(record.job_id)
                if current != record:
                    raise RelevanceHostProjectionMaintenanceUnavailable(
                        "relevance invalidation lost its exact coordination fence"
                    )
                grant_record = self._permission_record(
                    connection,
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
                job = runtime_store.get_job(record.job_id)
                if job is None:
                    raise RelevanceHostProjectionMaintenanceUnavailable(
                        "relevance projection Job disappeared"
                    )
                if job.state is JobState.QUEUED:
                    runtime.transition_job_in_current_transaction(
                        scope=transaction_scope,
                        job_id=record.job_id,
                        state=JobState.RUNNING,
                        actor_id=RELEVANCE_HOST_PROJECTION_ACTOR_ID,
                    )
                    job = runtime_store.get_job(record.job_id)
                    assert job is not None
                if job.state is JobState.RUNNING:
                    runtime.transition_job_in_current_transaction(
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
    def _permission_record(connection, **identity):
        try:
            return SQLiteScopedPermissionGrantStore(connection).get(**identity)
        except Exception as exc:
            raise RelevanceHostProjectionPermissionUnavailable(
                "relevance maintenance permission registry is unavailable"
            ) from exc

    def terminalize_job(self, job_id: str, state: JobState) -> None:
        if state not in {JobState.COMPLETED, JobState.FAILED}:
            raise ValueError("relevance terminal Job state is invalid")
        with self._database_sessions.existing() as connection:
            transactions = SQLiteUnitOfWork(connection)
            runtime_store = SQLiteRuntimeStore(connection)
            runtime = RuntimeService(
                runtime=runtime_store,
                events=SQLiteEventStore(connection),
                transactions=transactions,
            )
            job = runtime_store.get_job(job_id)
            if job is None:
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "relevance projection Job disappeared"
                )
            if job.state is state:
                return
            if job.state is JobState.QUEUED:
                job = runtime.transition_job(
                    job_id=job_id,
                    state=JobState.RUNNING,
                    actor_id=RELEVANCE_HOST_PROJECTION_ACTOR_ID,
                )
            if job.state is not JobState.RUNNING:
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "relevance projection Job is already terminal"
                )
            runtime.transition_job(
                job_id=job_id,
                state=state,
                actor_id=RELEVANCE_HOST_PROJECTION_ACTOR_ID,
            )


__all__: tuple[str, ...] = ()
