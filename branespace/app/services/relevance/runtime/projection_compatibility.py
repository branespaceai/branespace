"""Positive host proof joining a retained projection to current execution."""

from dataclasses import replace

from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _capture_published_runtime_participant,
)
from branespace.app.services.models.embedding.bound_types import _scope_from_binding
from branespace.app.services.models.embedding.multimodal_binding import (
    _resolve_compatible_projection_embedding_binding,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionBaseGeneration,
)
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)

from ..maintenance.contracts import RelevanceHostProjectionMaintenanceUnavailable
from ..maintenance.planner_protocol import (
    RelevanceHostProjectionPlannerPhase,
    RelevanceHostProjectionRankingIncompatible,
)
from ..query.local_execution import promoted_record_matches_route


def can_retain_current_selection(
    *, selected, sealed_route, source_coordinate, reuse_record, reuse_source_proof
):
    """Retain only the current recipe; historical compatibility needs its own proof."""
    if (
        reuse_source_proof is not None
        or selected.compatible_promoted_generation is not None
        or selected.promoted_source_compatibility is not None
    ):
        return False
    return reuse_record is None or (
        _reuse_candidate(reuse_record, sealed_route, source_coordinate, None)
        and _same_current_recipe(selected, reuse_record, sealed_route, source_coordinate)
    )


def _same_current_recipe(selected, record, sealed_route, source_coordinate):
    payload = record.authorization.payload
    return (
        selected.target.digest == payload["embedding_target_digest"]
        and selected.binding.digest == payload["embedding_binding_digest"]
        and record.maintenance_route_digest
        == source_coordinate.maintenance_route_digest(sealed_route)
    )


def compatible_promoted_selection(
    *,
    resolver,
    selected,
    resolution,
    sealed_route,
    source_coordinate,
    reuse_record,
    reuse_source_proof=None,
):
    """Preserve vectors only after current metadata and the full recipe agree."""
    if reuse_record is None:
        return selected
    if not _reuse_candidate(reuse_record, sealed_route, source_coordinate, reuse_source_proof):
        raise RelevanceHostProjectionMaintenanceUnavailable("promoted source proof unavailable")
    if _same_current_recipe(selected, reuse_record, sealed_route, source_coordinate):
        return selected
    if _semantic_space_changed(
        resolver=resolver,
        selected=selected,
        record=reuse_record,
        source_proof=reuse_source_proof,
    ):
        return selected
    resolution = compatible_projection_binding(
        resolver=resolver,
        runtime_snapshot=selected.facts.runtime_snapshot,
        resolution=resolution,
        expected_vector_space_digest=reuse_record.ranking_descriptor.vector_space_digest,
    )
    compatible = replace(
        selected,
        binding=resolution.binding,
        authority_scope=_scope_from_binding(resolution.binding),
        compatible_promoted_generation=reuse_record.as_promoted_base_generation(),
        promoted_source_compatibility=reuse_source_proof,
    )
    request = resolver._ranking_request(
        phase=RelevanceHostProjectionPlannerPhase.REVALIDATE_RANKING,
        sealed_route=sealed_route,
        source_coordinate=source_coordinate,
        generation=reuse_record.authorization.target_generation.generation,
        selected=compatible,
        expected_descriptor=reuse_record.ranking_descriptor,
    )
    try:
        descriptor = resolver._embedding_bindings.describe_ranking(
            resolver=resolver, facts=selected.facts, request=request
        )
    except RelevanceHostProjectionRankingIncompatible:
        # Only the host can classify a closed, valid current recipe as different.
        # Missing provider or historical evidence remains unavailable.
        return selected
    if descriptor != reuse_record.ranking_descriptor:
        raise RelevanceHostProjectionMaintenanceUnavailable("promoted ranking proof unavailable")
    return compatible


def compatible_projection_binding(
    *, resolver, runtime_snapshot, resolution, expected_vector_space_digest
):
    """Selection and revalidation read provenance through their exact mounted owner."""
    publication = _capture_published_runtime_participant(
        home=resolver._app_home,
        plugin_source_roots=resolver._plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        selected_plugin_ids=(resolution.binding.provider_plugin_id,),
        mounted_runtime=resolver._mounted_runtime,
    )
    return _resolve_compatible_projection_embedding_binding(
        home=resolver._app_home,
        runtime_snapshot=runtime_snapshot,
        resolution=resolution,
        expected_vector_space_digest=expected_vector_space_digest,
        _history_reader=None if publication is None else publication._read_runtime_history,
    )


def selection_reuses_record(selected, record) -> bool:
    base = getattr(selected, "compatible_promoted_generation", None)
    return (
        type(base) is RelevanceHostProjectionBaseGeneration
        and type(record) is RelevanceHostProjectionCoordinationRecord
        and base == record.as_promoted_base_generation()
        and selected.binding.vector_space_digest == record.ranking_descriptor.vector_space_digest
    )


def _reuse_candidate(record, sealed_route, coordinate, source_proof):
    if type(record) is not RelevanceHostProjectionCoordinationRecord:
        return False
    if coordinate.corpus_revision < record.checkpoint.indexed_through_revision:
        return False
    if source_proof is not None:
        from ..sources.compatibility import RelevancePromotedSourceCompatibility

        return type(source_proof) is RelevancePromotedSourceCompatibility and source_proof.matches(
            sealed_route=sealed_route,
            source_coordinate=coordinate,
            promoted_record=record,
        )
    return promoted_record_matches_route(
        record,
        sealed_route=sealed_route,
        coordinate=replace(
            coordinate,
            corpus_revision=record.checkpoint.indexed_through_revision,
            maintenance_authority_scope_digest=(
                record.authorization.payload["maintenance_authority_scope_digest"]
            ),
        ),
    )


def _semantic_space_changed(*, resolver, selected, record, source_proof):
    from ..sources.compatibility import read_promoted_maintenance_scope

    if source_proof is not None:
        previous = source_proof.previous_scope
    else:
        with resolver._storage.read() as storage:
            previous = read_promoted_maintenance_scope(
                app_home=resolver._app_home, promoted_record=record, storage=storage
            )
    if (
        previous is None
        or previous.embedding_vector_space_digest != record.ranking_descriptor.vector_space_digest
    ):
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "promoted embedding evidence unavailable"
        )
    # The old artifact leaf is canonical historical evidence, never an
    # executable target. Changing just that leaf isolates declared semantics.
    current = selected.binding.vector_space
    historical_provenance = type(current).from_payload(
        dict(
            current.payload,
            provider_artifact_digest=previous.embedding_provider_artifact_digest,
        )
    )
    return historical_provenance.digest != previous.embedding_vector_space_digest
