"""Select only currently admitted members of the published snapshot before ANN top-k."""

from contextlib import contextmanager

from branespace.data_layer.oracle.database.statements import row, rows
from branespace.data_layer.oracle.models.embedding_spaces import require_ready, table_name
from branespace.data_layer.oracle.models.native_vector_indexes import require_hnsw_recipe
from branespace.data_layer.oracle.models.native_vector_layout import (
    INDEX_DIGEST,
    INDEX_KIND,
    INDEX_RECIPE,
)
from branespace.data_layer.oracle.models.native_vector_values import to_native
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.models.model_embedding_multimodal import (
    ModelMultimodalEmbeddingVectorSpace,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionBaseGeneration,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.relevance.message_vectors import (
    MessageVectorCandidate,
    MessageVectorStorageError,
)


@contextmanager
def projection_query_session(
    provider, *, generation, authorization_digest, vector_space, expected_history
):
    if (
        type(generation) is not RelevanceHostProjectionBaseGeneration
        or type(vector_space)
        not in (ModelEmbeddingVectorSpace, ModelMultimodalEmbeddingVectorSpace)
        or type(expected_history) is not CoreHistoryAdmission
        or type(authorization_digest) is not str
        or len(authorization_digest) != 71
        or not authorization_digest.startswith("sha256:")
        or any(char not in "0123456789abcdef" for char in authorization_digest[7:])
    ):
        raise MessageVectorStorageError("Projection query coordinates are unavailable.")
    with (
        provider.phase_session(readonly=True, expected_history=expected_history) as owner,
        owner.admitted_read() as (session, _),
    ):
        session.transactions._vector_query_binding = (
            generation,
            authorization_digest,
            vector_space,
        )
        try:
            yield session
        finally:
            session.transactions._vector_query_binding = None


def search_candidates(connection, transactions, request, record):
    if (
        record.ranking_descriptor.index_kind_id != INDEX_KIND
        or record.ranking_descriptor.index_kind_digest != INDEX_DIGEST
    ):
        raise MessageVectorStorageError("Selected native vector index recipe is unsupported.")
    if getattr(transactions, "_vector_query_binding", None) != (
        request.generation,
        request.authorization_digest,
        request.vector_space,
    ):
        raise MessageVectorStorageError("Native search requires its admitted serving snapshot.")
    space = request.vector_space
    from branespace.kernel.ports.relevance.native_vector_layouts import (
        NativeVectorLayoutUnavailable,
    )

    try:
        require_ready(connection, space)
    except NativeVectorLayoutUnavailable as exc:
        raise MessageVectorStorageError(
            "The configured conversation embedding index is unavailable."
        ) from exc
    metadata = row(
        connection,
        "SELECT SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS owner,definition "
        "FROM message_embedding_indexes WHERE space_digest=:1",
        (space.digest,),
    )
    if metadata is None:
        raise MessageVectorStorageError(
            "The configured conversation embedding index is unavailable."
        )
    require_hnsw_recipe(metadata["definition"], metadata["owner"], table_name(space))
    values = rows(
        connection,
        candidate_sql(space),
        {
            "job": record.job_id,
            "epoch": request.generation.generation,
            "query_vector": to_native(request.query_f32le),
            "candidate_count": request.limit,
        },
    )
    if len(values) > request.limit or len({item["message_id"] for item in values}) != len(values):
        raise MessageVectorStorageError("Native vector nomination exceeded its bound.")
    return tuple(
        MessageVectorCandidate(item["message_id"], ObjectId(item["content_object_id"]))
        for item in values
    )


def candidate_sql(space):
    table = table_name(space)
    return (
        f"SELECT /*+ VECTOR_INDEX_TRANSFORM(v {table}_A PRE_FILTER_WITHOUT_JOIN_BACK) */ "
        f'v.message_id,p.content_object_id FROM "{table}" v '
        "JOIN relevance_vector_payloads p ON p.artifact_digest=v.artifact_digest AND p.version_id=v.message_id "
        "JOIN conversation_relevance_messages s ON s.message_id=v.message_id "
        "AND s.content_object_id=p.content_object_id "
        "JOIN relevance_vector_memberships m ON m.artifact_digest=v.artifact_digest AND m.source_id=v.message_id "
        "JOIN relevance_artifact_generations g ON g.lineage_id=m.lineage_id AND g.job_id=:job "
        "WHERE s.eligible=1 AND g.retired=0 AND g.published_epoch=:epoch AND m.start_epoch<=g.published_epoch "
        "AND (m.finish_epoch IS NULL OR m.finish_epoch>g.published_epoch) "
        "ORDER BY VECTOR_DISTANCE(v.vector_data,:query_vector,COSINE) "
        "FETCH APPROXIMATE FIRST :candidate_count ROWS ONLY "
        f"WITH TARGET ACCURACY PARAMETERS(EFSEARCH {INDEX_RECIPE['ef_search']})"
    )
