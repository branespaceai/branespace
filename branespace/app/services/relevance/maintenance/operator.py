"""Read-only index inspection and explicitly confirmed host-local rebuild admission.

The registered provider's pure planner selects the target. This module neither
interprets its settings nor calls its worker; ordinary durable maintenance owns
all execution, private-vector changes, checkpoints and cutover.
"""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState as Lifecycle,
)
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)

from .contracts import (
    PreparedRelevanceHostProjectionAuthorization,
    RelevanceEmbeddingPermissionNeeded,
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceReindexConflict,
    _canonical_digest,
    embedding_plan_reuses_promoted_generation,
    matches_promoted_vector_generation,
)

if TYPE_CHECKING:
    from .service import RelevanceHostProjectionMaintenanceService


@dataclass(frozen=True, slots=True)
class RelevanceIndexInspection:
    source_plugin_id: str
    owner_plugin_id: str | None = None
    embedding_provider_id: str | None = None
    embedding_model_id: str | None = None
    external_egress: bool = False
    state: str = "unavailable"
    needs_reindex: bool = False
    target_key: str | None = None
    confirmation_digest: str | None = None
    job_id: str | None = None
    completed_revisions: int | None = None
    total_revisions: int | None = None
    can_reindex: bool = False


def changed_embedding_target(
    previous: RelevanceHostProjectionCoordinationRecord,
    current: PreparedRelevanceHostProjectionAuthorization,
) -> bool:
    """Compare sealed facts, not provider-specific settings or equal dimensions."""
    exact = (
        previous.maintenance_route_digest
        == current.source_coordinate.maintenance_route_digest(current.sealed_route)
        and previous.authorization.payload["embedding_target_digest"]
        == current.embedding_preplan.embedding_target_digest
        and previous.authorization.payload["embedding_binding_digest"]
        == current.embedding_preplan.embedding_binding_digest
    )
    return not exact and not embedding_plan_reuses_promoted_generation(
        previous,
        current.embedding_preplan,
        sealed_route=current.sealed_route,
        source_coordinate=current.source_coordinate,
    )


def inspect_indexes(
    service: RelevanceHostProjectionMaintenanceService,
) -> tuple[RelevanceIndexInspection, ...]:
    configuration = getattr(service._planner, "_inspection_configuration", None)
    if configuration is not None:
        # Retained planning is host-only. A cold or changed recipe is prepared
        # below, after this shared snapshot has closed; no provider runs here.
        values, cold = [], []
        with service._read_storage() as storage, configuration(storage) as observed:
            sources, records = service._planner.source_catalogs(
                storage=storage, configuration_reader=observed.read_configuration
            )
            for source in sources:
                if not any(
                    route.kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION
                    for route in source.relevance_routes
                ):
                    continue
                selected_records = records.get(source.source_plugin_id, ())
                value, _ = _inspect_source(
                    service,
                    source,
                    selected_records,
                    selected_storage=storage,
                    configuration=observed,
                )
                if value is None:
                    cold.append((len(values), source, selected_records))
                values.append(value)
        for index, source, selected_records in cold:
            values[index], _ = _inspect_source(service, source, selected_records)
        return tuple(values)
    sources, records = service._planner.source_catalogs()
    values = []
    for source in sources:
        if not any(
            route.kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION
            for route in source.relevance_routes
        ):
            continue
        value, _ = _inspect_source(service, source, records.get(source.source_plugin_id, ()))
        values.append(value)
    return tuple(values)


def _inspect_source(service, source, records, *, selected_storage=None, configuration=None):
    def read():
        return (
            service._read_storage() if selected_storage is None else nullcontext(selected_storage)
        )

    value = RelevanceIndexInspection(source_plugin_id=source.source_plugin_id)
    # Even if the current route loses permission, retain the exact saved Job status.
    with read() as storage:
        latest = storage.projections.get_latest_for_source(
            source_plugin_id=source.source_plugin_id,
        )
    if latest is not None:
        value = replace(value, owner_plugin_id=latest.authorization.payload["provider_plugin_id"])
    try:
        if configuration is None:
            authorization = service._planner.prepare_authorization_route(
                source=source, records=records, generation=None
            )
        else:
            inputs = service._planner._authorization_inputs(
                source=source, records=records, generation=None, storage=selected_storage
            )
            authorization = service._planner._authorization_from_inputs(
                source=source, records=records, inputs=inputs, configuration=configuration
            )
            if authorization is None:
                return None, None
        coordinate = authorization.source_coordinate
        with read() as storage:
            store = storage.projections
            identity = dict(
                source_plugin_id=source.source_plugin_id,
                source_authority_id=coordinate.source_authority_id,
                source_corpus_id=coordinate.source_corpus_id,
            )
            latest = store.get_latest_for_source(**identity)
            build = store.get_build_for_source(**identity)
            promoted = store.get_promoted_for_source(
                **identity,
                provider_id=authorization.sealed_route.provider.provider_id,
                provider_plugin_id=authorization.sealed_route.provider.provider_plugin_id,
            )
        preplan = authorization.embedding_preplan
        target = preplan.selected_embedding_target
        binding = preplan.document_embedding_child.binding
        target_key = _canonical_digest(
            {
                "source": source.source_plugin_id,
                "route": coordinate.maintenance_route_digest(authorization.sealed_route),
                "target": preplan.embedding_target_digest,
                "binding": preplan.embedding_binding_digest,
            }
        )
        needs_reindex = latest is not None and changed_embedding_target(
            promoted or latest, authorization
        )
        value = replace(
            value,
            owner_plugin_id=authorization.sealed_route.provider.provider_plugin_id,
            embedding_provider_id=target.provider_id,
            embedding_model_id=target.model_id,
            external_egress=binding.data_egress_class not in {"none", "local_process"},
            target_key=target_key,
            needs_reindex=needs_reindex,
            confirmation_digest=_canonical_digest(
                {
                    "target": target_key,
                    "generation": authorization.generation,
                    "previous_job": None if latest is None else latest.job_id,
                    "authority": authorization.maintenance_authority_scope.digest,
                }
            ),
            state=(
                "needs_reindex"
                if needs_reindex
                else "ready"
                if promoted is not None
                and promoted.maintenance_route_digest
                == coordinate.maintenance_route_digest(authorization.sealed_route)
                else "not_indexed"
            ),
        )
        if build is not None:
            progress = _with_progress(value, build)
            if build.lifecycle_state is Lifecycle.OUTCOME_UNKNOWN:
                return progress, authorization
            try:
                service._require_authorization(
                    authorization.maintenance_authority_scope, storage=selected_storage
                )
            except RelevanceHostProjectionMaintenanceUnavailable:
                return replace(progress, state="permission_needed"), authorization
            if build.lifecycle_state is not Lifecycle.OUTCOME_UNKNOWN and changed_embedding_target(
                build, authorization
            ):
                progress = replace(
                    progress, state="settling", completed_revisions=None, total_revisions=None
                )
            return progress, authorization
        try:
            service._require_authorization(
                authorization.maintenance_authority_scope, storage=selected_storage
            )
        except RelevanceHostProjectionMaintenanceUnavailable:
            return replace(value, state="permission_needed"), authorization
        return replace(
            value,
            can_reindex=True,
            job_id=None if latest is None else latest.job_id,
            total_revisions=coordinate.corpus_revision if needs_reindex else None,
        ), authorization
    except RelevanceEmbeddingPermissionNeeded as exc:
        permission = exc.permission
        scope = permission.authority_scope.payload
        retained = permission.compatible_promoted_generation
        compatible_index = False
        if retained is not None:
            with read() as storage:
                previous = storage.projections.get(retained.job_id)
            compatible_index = (
                matches_promoted_vector_generation(
                    previous,
                    base_generation=retained,
                    vector_space_digest=scope["vector_space"]["digest"],
                )
                and previous.authorization.payload["source_plugin_id"] == source.source_plugin_id
            )
        value = replace(
            value,
            owner_plugin_id=permission.caller_plugin_id,
            embedding_provider_id=scope["provider"]["provider_id"],
            embedding_model_id=scope["model"]["model_id"],
            external_egress=scope["data_egress"]["class"] not in {"none", "local_process"},
            state="permission_needed",
            target_key=permission.binding_digest,
            needs_reindex=not compatible_index
            and latest is not None
            and (
                latest.authorization.payload["embedding_binding_digest"]
                != permission.binding_digest
            ),
        )
    except RelevanceHostProjectionMaintenanceUnavailable:
        pass
    # A frozen attempt must never be mistaken for a simple missing permission.
    if latest is not None and latest.lifecycle_state is Lifecycle.OUTCOME_UNKNOWN:
        with read() as storage:
            frozen = storage.projections.get_outcome_unknown_for_source(
                source_plugin_id=source.source_plugin_id,
                source_authority_id=latest.authorization.payload["source_authority_id"],
                source_corpus_id=latest.authorization.payload["source_corpus_id"],
            )
        if frozen is not None:
            value = _with_progress(value, frozen)
    return value, None


def project_index_work_progress(
    record: RelevanceHostProjectionCoordinationRecord,
) -> tuple[str, int, int]:
    """Read owner-defined stage and revision coverage without planning or execution."""
    lifecycle = record.lifecycle_state
    completed = record.checkpoint.indexed_through_revision
    total = record.checkpoint.target_corpus_revision
    stage = (
        "outcome_unknown"
        if lifecycle is Lifecycle.OUTCOME_UNKNOWN
        else "settling"
        if lifecycle in {Lifecycle.PROMOTED, Lifecycle.INVALIDATED}
        else "finalizing"
        if lifecycle is Lifecycle.PROMOTION_RESERVED or completed == total
        else "indexing"
        if completed > 0
        else "preparing"
    )
    return stage, completed, total


def _with_progress(value, record):
    stage, completed, total = project_index_work_progress(record)
    return replace(
        value,
        state=stage,
        can_reindex=False,
        job_id=record.job_id,
        completed_revisions=completed,
        total_revisions=total,
    )


def configure_message_space(service, authorization):
    from branespace.kernel.domain.relevance.message_source import (
        MESSAGE_SOURCE_AUTHORITY_ID,
        MESSAGE_SOURCE_CORPUS_ID,
        MESSAGE_SOURCE_PLUGIN_ID,
    )
    from branespace.kernel.ports.relevance.native_vector_layouts import supports_message_text_layout

    configure = getattr(service._native_vector_layouts, "configure_message_space", None)
    source = authorization.source_coordinate
    if (
        configure is None
        or source.source_authority_id != MESSAGE_SOURCE_AUTHORITY_ID
        or source.source_corpus_id != MESSAGE_SOURCE_CORPUS_ID
        or source.facet_set.source_plugin_id != MESSAGE_SOURCE_PLUGIN_ID
        or not supports_message_text_layout(source.facet_set)
    ):
        return
    space = authorization.embedding_preplan.document_embedding_child.binding.vector_space
    with service._read_storage() as storage:
        service._require_authorization(authorization.maintenance_authority_scope, storage=storage)
        capabilities = storage.source.session.message_vectors.native_index_capabilities()
    if any(capability.supports(space) for capability in capabilities):
        configure(space)


def start_reindex(
    service: RelevanceHostProjectionMaintenanceService,
    *,
    source_plugin_id: str,
    confirmation_digest: str,
    confirmed: bool,
) -> RelevanceIndexInspection:
    if confirmed is not True:
        raise RelevanceReindexConflict("Review and confirm this rebuild first.")
    sources, records = service._planner.source_catalogs()
    source = next((item for item in sources if item.source_plugin_id == source_plugin_id), None)
    if source is None:
        raise RelevanceReindexConflict("The selected source is no longer available.")
    value, authorization = _inspect_source(service, source, records.get(source_plugin_id, ()))
    if (
        not value.can_reindex
        or value.confirmation_digest != confirmation_digest
        or authorization is None
    ):
        raise RelevanceReindexConflict(
            "The index or selected target changed. Review its current status."
        )
    route = service._planner.complete_authorization_route(
        authorization=authorization,
        require_maintenance_authorization=service._require_authorization,
    )
    configure_message_space(service, authorization)
    # A full shadow generation, never seeded with embeddings from the previous model.
    # Generation CAS and the one-build-per-source constraint also fence lost-reply retries.
    record = service._job_custody.create_job(
        route=route,
        promoted=None,
        now=service._now(),
        operator_requested=True,
        expected_previous_job_id=value.job_id,
    )
    return _with_progress(replace(value, needs_reindex=False), record)
