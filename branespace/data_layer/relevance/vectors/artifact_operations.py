"""Finite selected-vector operation checks shared across native adapters."""

from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.models.model_embedding_multimodal import (
    ModelMultimodalEmbeddingVectorSpace,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionBaseGeneration,
    RelevanceHostProjectionOperation,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState as Lifecycle,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionOperationKind as Kind,
)
from branespace.kernel.ports.relevance.message_vectors import MessageVectorCandidate
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionGenerationError,
    ProjectionSourceTombstone,
)
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionPublicationState as Publication,
)
from branespace.kernel.ports.relevance.projection_journal import ProjectionOperationState as Journal
from branespace.kernel.ports.relevance.record_vectors import RecordVectorReference

from .artifact_values import digest, source_kind


def require_operation(parent, operation, journal, kind, state):
    if (
        type(operation) is not RelevanceHostProjectionOperation
        or operation.operation_kind is not kind
        or parent is None
        or parent.lifecycle_state is not Lifecycle.ACTIVE
        or parent.inflight_operation != operation
        or journal is None
        or journal.job_id != parent.job_id
        or journal.operation != operation
        or journal.state is not state
    ):
        raise ProjectionGenerationError("Exact vector operation is unavailable.")


def require_inheritance(
    *, parent, operation, base, vector_space, publication, base_parent, base_publication, journal
):
    require_operation(parent, operation, journal, Kind.SEED, Journal.RESERVED)
    if (
        type(base) is not RelevanceHostProjectionBaseGeneration
        or parent.base_generation != base
        or operation.base_generation_digest != base.digest
        or type(vector_space)
        not in (ModelEmbeddingVectorSpace, ModelMultimodalEmbeddingVectorSpace)
        or parent.ranking_descriptor.vector_space_digest != vector_space.digest
        or parent.ranking_descriptor.dimensions != vector_space.dimensions
        or publication is None
        or publication.base_job_id != base.job_id
        or publication.state is not Publication.BUILDING
        or publication.base_inheritance_complete
    ):
        raise ProjectionGenerationError("Exact published vector base is unavailable.")
    require_published_base(base=base, base_parent=base_parent, base_publication=base_publication)


def require_published_base(*, base, base_parent, base_publication):
    """Validate published facts without admitting an inheritance operation."""
    if (
        type(base) is not RelevanceHostProjectionBaseGeneration
        or base_parent is None
        or base_parent.lifecycle_state is not Lifecycle.PROMOTED
        or base_parent.as_promoted_base_generation() != base
        or base_publication is None
        or base_publication.state is not Publication.READY
        or base_publication.indexed_through_revision != base.indexed_through_revision
        or (
            base_publication.base_job_id is not None
            and not base_publication.base_inheritance_complete
        )
    ):
        raise ProjectionGenerationError("Exact published vector base is unavailable.")


def batch_inputs(*, parent, operation, journal, message_sources, record_sources, tombstones):
    require_operation(parent, operation, journal, Kind.APPLY, Journal.COMPLETED)
    if (
        type(message_sources) is not tuple
        or type(record_sources) is not tuple
        or type(tombstones) is not tuple
        or len(message_sources) + len(record_sources) > 64
        or len(tombstones) > 256
        or any(type(item) is not MessageVectorCandidate for item in message_sources)
        or any(type(item) is not RecordVectorReference for item in record_sources)
        or any(type(item) is not ProjectionSourceTombstone for item in tombstones)
    ):
        raise ProjectionGenerationError("Vector completion batch is invalid.")
    family = source_kind(parent)
    facets = {
        item.facet_declaration_digest: item.facet_id for item in parent.facet_set.declarations
    }
    positive = []
    if family == "message":
        text = tuple(key for key, value in facets.items() if value == "message.text")
        if record_sources or (message_sources and len(text) != 1):
            raise ProjectionGenerationError("Message completion sources differ.")
        for item in message_sources:
            image = item.image_facet
            facet = text[0] if image is None else image.facet_declaration_digest
            if image is not None and facets.get(facet) != image.facet_id:
                raise ProjectionGenerationError("Message completion facet differs.")
            positive.append((item.message_id, item.message_id, facet, item.content_object_id.value))
    else:
        if message_sources:
            raise ProjectionGenerationError("Record completion sources differ.")
        for item in record_sources:
            if facets.get(item.facet_declaration_digest) != item.facet_id:
                raise ProjectionGenerationError("Record completion facet differs.")
            positive.append(
                (
                    item.record_id,
                    item.version_id,
                    item.facet_declaration_digest,
                    item.content_object_id.value,
                )
            )
    for item in tombstones:
        item.__post_init__()
        if facets.get(item.facet_declaration_digest) != item.facet_id or (
            family == "message" and item.source_id != item.version_id
        ):
            raise ProjectionGenerationError("Vector tombstone facet differs.")
    positive_keys = [(item[0], item[2]) for item in positive]
    negative_keys = [item.key for item in tombstones]
    if (
        len(set(positive_keys)) != len(positive_keys)
        or len(set(negative_keys)) != len(negative_keys)
        or set(positive_keys) & set(negative_keys)
    ):
        raise ProjectionGenerationError("Vector completion sources conflict.")
    positive = tuple(sorted(positive))
    negative = tuple(
        sorted(
            (item.source_id, item.version_id, item.facet_declaration_digest) for item in tombstones
        )
    )
    return (
        family,
        positive,
        negative,
        digest(
            [operation.digest, [list(item) for item in positive], [list(item) for item in negative]]
        ),
    )
