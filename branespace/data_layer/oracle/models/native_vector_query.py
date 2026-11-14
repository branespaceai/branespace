"""Read-only native nomination over one exact promoted selected-DB generation."""

from contextlib import contextmanager

from branespace.data_layer.oracle.database.locks import _call, _lock_id
from branespace.data_layer.oracle.database.statements import row, rows
from branespace.data_layer.oracle.models.native_vector_indexes import (
    index_name,
    require_index_recipe,
)
from branespace.data_layer.oracle.models.native_vector_layout import (
    INDEX_DIGEST,
    INDEX_KIND,
    INDEX_RECIPE,
    layout_name,
)
from branespace.data_layer.oracle.models.native_vector_publication import (
    prepared_journal,
    slot_binding,
)
from branespace.data_layer.oracle.models.native_vector_values import to_native
from branespace.data_layer.relevance.vectors.artifact_values import digest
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


def _binding(connection, generation):
    return row(
        connection,
        "SELECT b.scope_digest,b.slot,b.serving_revision,s.current_job_id,s.ready,"
        "s.serving_revision AS current_revision,c.maintenance_route_digest AS lineage_route_digest,"
        "c.projection_space_digest,o.origin_job_id,g.scope_digest AS generation_scope_digest,"
        "g.published_epoch,g.retired,h.maintenance_route_digest,h.target_generation_digest "
        "FROM relevance_native_vector_bindings b "
        "JOIN relevance_native_vector_slot_state s ON s.scope_digest=b.scope_digest AND s.slot=b.slot "
        "JOIN relevance_native_vector_slots o ON o.scope_digest=b.scope_digest AND o.slot=b.slot "
        "JOIN relevance_artifact_scopes c ON c.scope_digest=b.scope_digest "
        "JOIN relevance_artifact_generations g ON g.job_id=b.job_id "
        "JOIN relevance_host_projection_coordination h ON h.job_id=b.job_id WHERE b.job_id=:job",
        {"job": generation.job_id},
    )


def _require_binding(binding, generation):
    # Compatible route handoffs preserve the original immutable artifact scope.
    # The current Job, not that lineage's original route, proves query identity.
    scope = digest(
        [
            "projection.artifact.scope.v1",
            binding["lineage_route_digest"],
            generation.projection_space_digest,
        ]
    )
    if (
        binding["scope_digest"] != scope
        or binding["generation_scope_digest"] != scope
        or binding["published_epoch"] != generation.generation
        or binding["retired"] != 0
        or binding["maintenance_route_digest"] != generation.maintenance_route_digest
        or binding["target_generation_digest"] != generation.target_generation_digest
        or binding["projection_space_digest"] != generation.projection_space_digest
        or binding["slot"] not in (0, 1)
        or binding["serving_revision"] < 1
        or binding["serving_revision"] != binding["current_revision"]
        or binding["current_job_id"] != generation.job_id
        or binding["ready"] != 1
    ):
        raise MessageVectorStorageError("Native serving generation is unavailable.")


@contextmanager
def projection_query_session(
    provider, *, generation, authorization_digest, vector_space, expected_history
):
    """Acquire before the snapshot; physical cleanup releases shared custody last."""
    if (
        type(generation) is not RelevanceHostProjectionBaseGeneration
        or type(vector_space) not in (ModelEmbeddingVectorSpace, ModelMultimodalEmbeddingVectorSpace)
        or type(expected_history) is not CoreHistoryAdmission
        or type(authorization_digest) is not str
        or len(authorization_digest) != 71
        or not authorization_digest.startswith("sha256:")
        or any(char not in "0123456789abcdef" for char in authorization_digest[7:])
    ):
        raise MessageVectorStorageError("Projection query coordinates are unavailable.")
    with provider.phase_session(readonly=True, expected_history=expected_history) as owner:
        connection = owner._session._connection
        transactions = owner._session.transactions
        binding = _binding(connection, generation)
        if binding is not None:
            if type(vector_space) is not ModelEmbeddingVectorSpace:
                raise MessageVectorStorageError("Native vector space is unsupported.")
            _require_binding(binding, generation)
            key = _lock_id(
                provider.destination.namespace,
                "vector-slot:" + binding["scope_digest"] + ":" + str(binding["slot"]),
            )
            if _call(connection, "request", key, 4) != 0:
                raise MessageVectorStorageError("Native serving slot is being reused.")
            transactions._vector_query_lock_key = key
        # The preliminary lookup grants no authority and owns no writer. Settle
        # its native read before the separately admitted read-only snapshot.
        connection.rollback()
        with owner.admitted_read() as (session, _):
            if _binding(connection, generation) != binding:
                raise MessageVectorStorageError(
                    "Native serving binding changed before its snapshot."
                )
            session.transactions._vector_query_binding = binding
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
    selected = getattr(transactions, "_vector_query_binding", None)
    key = getattr(transactions, "_vector_query_lock_key", None)
    current = slot_binding(connection, record)
    if (
        selected is None
        or key is None
        or any(
            selected[name] != current[name]
            for name in (
                "scope_digest",
                "slot",
                "serving_revision",
                "current_revision",
                "current_job_id",
                "ready",
                "origin_job_id",
            )
        )
    ):
        raise MessageVectorStorageError("Native search requires its admitted serving snapshot.")
    # This existing shared lock predates the snapshot. Never reacquire custody
    # inside an old snapshot and mistake it for a current serving generation.
    if _call(connection, "convert", key, 4) != 0:
        raise MessageVectorStorageError("Native serving custody was lost.")
    journal = prepared_journal(
        connection, transactions, record, request.vector_space, binding=current
    )
    index = journal.read("index")
    if index is None or index["completion_event_id"] is None:
        raise MessageVectorStorageError("Native vector index construction has not settled.")
    namespace = row(connection, "SELECT SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS name FROM dual")[
        "name"
    ]
    require_query_index(connection, namespace, current["origin_job_id"])
    values = rows(
        connection,
        candidate_sql(current["origin_job_id"]),
        {
            "scope": current["scope_digest"],
            "query_vector": to_native(request.query_f32le),
            "candidate_count": request.limit,
        },
    )
    if _call(connection, "convert", key, 4) != 0:
        raise MessageVectorStorageError("Native serving custody was lost.")
    if len(values) > request.limit or len({item["message_id"] for item in values}) != len(values):
        raise MessageVectorStorageError("Native vector nomination exceeded its bound.")
    return tuple(
        MessageVectorCandidate(item["message_id"], ObjectId(item["content_object_id"]))
        for item in values
    )


def require_query_index(connection, namespace, job_id):
    name, table = index_name(job_id), layout_name(job_id)
    actual = row(
        connection,
        "SELECT table_owner,table_name,index_type,index_subtype,status,visibility,uniqueness,degree "
        "FROM all_indexes WHERE owner=:owner AND index_name=:name",
        {"owner": namespace, "name": name},
    )
    if (
        actual is None
        or {k: v for k, v in actual.items() if k != "degree"}
        != {
            "table_owner": namespace,
            "table_name": table,
            "index_type": "VECTOR",
            "index_subtype": "INMEMORY_NEIGHBOR_GRAPH_HNSW",
            "status": "VALID",
            "visibility": "VISIBLE",
            "uniqueness": "NONUNIQUE",
        }
        or actual["degree"].strip() != "1"
    ):
        raise MessageVectorStorageError("Exact native vector index is unavailable.")
    metadata = row(
        connection,
        "SELECT definition FROM relevance_vector_index_metadata WHERE job_id=:job",
        {"job": job_id},
    )
    if metadata is None:
        raise MessageVectorStorageError("Native vector index metadata is unavailable.")
    require_index_recipe(
        metadata["definition"],
        namespace,
        job_id,
    )


def candidate_sql(job_id):
    table, index = layout_name(job_id), index_name(job_id)
    # Source eligibility is filtered within native nomination, before its bound.
    # Both table and index names derive from the checked Job, never plugin SQL.
    return (
        f"SELECT /*+ VECTOR_INDEX_TRANSFORM(v {index} PRE_FILTER_WITHOUT_JOIN_BACK) */ "
        f'v.message_id,p.content_object_id FROM "{table}" v '
        "JOIN relevance_vector_payloads p ON p.artifact_digest=v.artifact_digest AND p.version_id=v.message_id "
        "JOIN conversation_relevance_messages s ON s.message_id=v.message_id "
        "AND s.content_object_id=p.content_object_id WHERE v.scope_digest=:scope AND s.eligible=1 "
        "ORDER BY VECTOR_DISTANCE(v.vector_data,:query_vector,COSINE) "
        "FETCH APPROXIMATE FIRST :candidate_count ROWS ONLY "
        f"WITH TARGET ACCURACY PARAMETERS(EFSEARCH {INDEX_RECIPE['ef_search']})"
    )
