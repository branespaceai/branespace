"""Bounded pgvector HNSW nomination under the caller's selected-DB snapshot."""

from contextlib import contextmanager

from psycopg import sql

from branespace.data_layer.common.relevance.vectors.artifact_values import digest
from branespace.data_layer.postgresql.models.native_vector_catalog import inspect_index
from branespace.data_layer.postgresql.models.native_vector_layout import (
    INDEX_DIGEST,
    INDEX_KIND,
    layout_name,
    object_lock_key,
    to_native,
)
from branespace.data_layer.postgresql.models.native_vector_publication import (
    exact_binding,
    prepared_journal,
)
from branespace.data_layer.postgresql.models.native_vector_scan import (
    query_settings,
    require_ordered_plan,
)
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
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutUnavailable


def _binding(connection, generation):
    return connection.execute(
        "SELECT b.scope_digest,b.slot,b.serving_revision,s.current_job_id,s.ready,"
        "s.serving_revision AS current_revision,c.maintenance_route_digest,"
        "c.projection_space_digest,o.origin_job_id "
        "FROM relevance_native_vector_bindings b "
        "JOIN relevance_native_vector_slot_state s USING(scope_digest,slot) "
        "JOIN relevance_native_vector_slots o USING(scope_digest,slot) "
        "JOIN relevance_artifact_scopes c USING(scope_digest) WHERE b.job_id=%s",
        (generation.job_id,),
    ).fetchone()


def _require_binding(binding, generation):
    scope = digest(
        [
            "projection.artifact.scope.v1",
            generation.maintenance_route_digest,
            generation.projection_space_digest,
        ]
    )
    if (
        binding["scope_digest"] != scope
        or binding["maintenance_route_digest"] != generation.maintenance_route_digest
        or binding["projection_space_digest"] != generation.projection_space_digest
        or binding["slot"] not in (0, 1)
        or binding["serving_revision"] < 1
        or binding["serving_revision"] != binding["current_revision"]
        or binding["current_job_id"] != generation.job_id
        or binding["ready"] is not True
    ):
        raise MessageVectorStorageError("Native serving generation is unavailable.")


@contextmanager
def projection_query_session(
    provider, *, generation, authorization_digest, vector_space, expected_history
):
    """Guard one callback before its snapshot; reset/close releases native custody.

    The first binding read grants no query authority. Its exact value is checked
    again after the shared session advisory lock and coherent admission. The
    owner retains that lock through rollback, cursor retirement and native reset;
    errors discard the physical connection rather than unlocking an active call.
    """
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
    with provider.phase_session(readonly=True, expected_history=expected_history) as owner:
        connection = owner._session._connection
        binding = _binding(connection, generation)
        if binding is not None:
            if type(vector_space) is not ModelEmbeddingVectorSpace:
                raise MessageVectorStorageError("Native vector space is unsupported.")
            _require_binding(binding, generation)
            key = object_lock_key(
                provider.destination.namespace,
                binding["scope_digest"] + ":" + str(binding["slot"]),
            )
            acquired = connection.execute(
                "SELECT pg_try_advisory_lock_shared(hashtextextended(%s,0)) AS acquired",
                (key,),
            ).fetchone()
            if acquired is None or acquired["acquired"] is not True:
                raise MessageVectorStorageError("Native serving slot is being reused.")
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
    observed = getattr(transactions, "_vector_query_binding", None)
    selected = exact_binding(connection, record)
    if (
        observed is None
        or not selected["ready"]
        or any(
            selected[key] != observed[key]
            for key in ("scope_digest", "slot", "serving_revision", "origin_job_id")
        )
    ):
        raise MessageVectorStorageError("Native query lacks whole-callback serving custody.")
    origin = selected["origin_job_id"]
    journal = prepared_journal(connection, transactions, record, request.vector_space)
    index = journal.read("index")
    if (
        index is None
        or index["completion_event_id"] is None
        or not inspect_index(connection, journal.request)
    ):
        raise MessageVectorStorageError("Native vector index construction has not settled.")
    statement = candidate_sql(origin, journal.facts["extension_schema"])
    parameters = (to_native(request.query_f32le), request.limit)
    with query_settings(connection):
        require_native_plan(connection, statement, parameters, origin)
        values = connection.execute(statement, parameters).fetchall()
    if len(values) > request.limit or len({v["message_id"] for v in values}) != len(values):
        raise MessageVectorStorageError("Native vector nomination exceeded its bound.")
    return tuple(
        MessageVectorCandidate(v["message_id"], ObjectId(v["content_object_id"])) for v in values
    )


def candidate_sql(job_id, extension_schema):
    # Current source eligibility is checked before the result bound. Iterative
    # HNSW scanning may return fewer candidates when its explicit work cap ends.
    return sql.SQL(
        "SELECT v.message_id,(SELECT m.content_object_id FROM relevance_vector_message_versions m "
        "WHERE m.message_id=v.message_id) AS content_object_id FROM {} v "
        "WHERE EXISTS (SELECT 1 FROM conversation_relevance_messages s "
        "JOIN relevance_vector_message_versions m ON m.message_id=s.message_id "
        "AND m.content_object_id=s.content_object_id WHERE s.message_id=v.message_id "
        "AND s.eligible OFFSET 0) "
        "ORDER BY v.vector_data OPERATOR({}.<=>) %s::real[]::{}.vector LIMIT %s"
    ).format(
        sql.Identifier(layout_name(job_id)),
        sql.Identifier(extension_schema),
        sql.Identifier(extension_schema),
    )


def require_native_plan(connection, statement, parameters, job_id):
    try:
        require_ordered_plan(connection, statement, parameters, layout_name(job_id))
    except NativeVectorLayoutUnavailable:
        raise MessageVectorStorageError(
            "The native vector query did not select its bounded, ordered HNSW index."
        ) from None
