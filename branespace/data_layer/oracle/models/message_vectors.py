"""Native message-vector persistence in the selected session's transaction.

These bounded storage methods have no model, ranking, promotion or grant logic.
"""

from array import array
from contextlib import contextmanager

from oracledb import DB_TYPE_VECTOR

from branespace.data_layer.common.relevance.vectors.commands import vector_publication
from branespace.data_layer.common.relevance.vectors.records import (
    candidate_vectors_from_rows,
    lexical_document_from_row,
    lexical_terms_from_rows,
    message_from_row,
    require_candidates,
    require_facet_page,
    require_native_search,
    require_page,
    require_publication,
    space_from_row,
)
from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.data_layer.oracle.models.embedding_spaces import require_ready, table_name
from branespace.data_layer.oracle.models.native_vector_indexes import require_hnsw_recipe
from branespace.data_layer.oracle.models.native_vector_layout import (
    INDEX_CAPABILITY,
    INDEX_DIGEST,
    INDEX_KIND,
    INDEX_RECIPE,
    admitted_index_version,
)
from branespace.data_layer.oracle.models.native_vector_publication import (
    retain_artifacts,
)
from branespace.data_layer.oracle.models.native_vector_values import from_native, to_native
from branespace.data_layer.oracle.models.native_vector_values import from_payload as _vector_bytes
from branespace.data_layer.oracle.runtime.personal import _require_personal_namespace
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
    MessageVectorSearch,
    MessageVectorStorageError,
)


class OracleMessageVectorStore:
    def __init__(self, connection, transactions, *, coordination, generations, require_readable):
        self._connection, self._transactions = connection, transactions
        self._coordination, self._require_readable = coordination, require_readable
        self._generations = generations
        self._artifacts = generations._artifacts

    def native_index_capabilities(self):
        self._require_readable()
        _require_personal_namespace(self._connection)
        return (INDEX_CAPABILITY,) if admitted_index_version(self._connection.version) else ()

    def search_native(self, request):
        self._require_readable()
        if type(request) is not MessageVectorSearch:
            raise MessageVectorStorageError("Native message vector search is invalid.")
        record = self._coordination.get(request.generation.job_id)
        publication = self._generations.get(job_id=request.generation.job_id)
        require_native_search(request, record, publication)
        if self._coordination.get_promoted_for_route(record.maintenance_route_digest) != record:
            raise MessageVectorStorageError(
                "Selected message vector generation is no longer current."
            )
        return search_candidates(self._connection, self._transactions, request, record)

    def publish(self, *, job_id, vector_space, vectors, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        record = self._coordination.get(job_id)
        require_publication(job_id, vector_space, vectors, record)
        with vector_publication(self, scope), self._atomic():
            self._retain_generation(job_id, vector_space)
            # Read exact source and immutable version bindings in one bounded query.
            # No message body or physical file is materialized.
            markers = ",".join(":" + str(i) for i in range(1, len(vectors) + 1))
            source_rows = self._rows(
                "SELECT s.message_id,s.content_object_id,m.content_object_id AS stored_content_id "
                "FROM conversation_relevance_messages s "
                "JOIN structured_content_references r ON r.brane_id=s.message_id "
                "AND r.object_id=s.content_object_id "
                "LEFT JOIN relevance_vector_message_versions m ON m.message_id=s.message_id "
                "WHERE s.eligible=1 AND s.message_id IN (" + markers + ")",
                tuple(item.message_id for item in vectors),
            )
            sources = {item["message_id"]: item for item in source_rows}
            if {key: row["content_object_id"] for key, row in sources.items()} != {
                item.message_id: item.content_object_id.value for item in vectors
            }:
                raise MessageVectorStorageError("Exact eligible message content is unavailable.")
            native_table = None
            if INDEX_CAPABILITY.supports(vector_space):
                # Serialize cutover with writers that still see the old BLOB representation.
                self._row(
                    "SELECT space_digest FROM relevance_vector_spaces WHERE space_digest=:1 FOR UPDATE",
                    (vector_space.digest,),
                )
                saved = self._row(
                    "SELECT table_name FROM message_embedding_spaces "
                    "WHERE space_digest=:1 AND ready_event_id IS NOT NULL",
                    (vector_space.digest,),
                )
                if saved:
                    native_table = table_name(vector_space)
                    if saved["table_name"] != native_table:
                        raise MessageVectorStorageError("Stored embedding space conflicts.")
            if record.ranking_descriptor.index_kind_id == INDEX_KIND:
                if record.ranking_descriptor.index_kind_digest != INDEX_DIGEST:
                    raise MessageVectorStorageError("Native vector index recipe differs.")
                require_ready(self._connection, vector_space)
            self._retain_vectors(record, vector_space, vectors, sources, native_table)

    def _retain_generation(self, job_id, vector_space):
        self._artifacts.retain_generation(job_id, vector_space)

    def _retain_vectors(self, record, vector_space, vectors, sources, native_table):
        versions = []
        for item in vectors:
            existing = sources[item.message_id]
            if existing["stored_content_id"] is None:
                versions.append((item.message_id, item.content_object_id.value))
            elif existing["stored_content_id"] != item.content_object_id.value:
                raise MessageVectorStorageError("Message vector source version conflicts.")
        self._execute_many(
            "INSERT INTO relevance_vector_message_versions(message_id,content_object_id) VALUES (:1,:2)",
            list(dict.fromkeys(versions)),
        )
        requested_facets = {item.key[1] for item in vectors}
        facets = tuple(
            item.facet_declaration_digest
            for item in record.facet_set.declarations
            if item.facet_id in requested_facets
        )
        self._artifacts.retain_facets(record, facets)
        return retain_artifacts(
            self._connection,
            self._artifacts,
            record=record,
            vector_space=vector_space,
            vectors=vectors,
            native_table=native_table,
        )

    def _read_terms(self, job_id, message_ids):
        if not message_ids:
            return {}
        markers = ",".join(":" + str(i) for i in range(2, len(message_ids) + 2))
        return lexical_terms_from_rows(
            self._rows(
                "SELECT message_id,token,term_count FROM relevance_message_lexical_terms "
                "WHERE job_id=:1 AND message_id IN ("
                + markers
                + ")"
                + " ORDER BY message_id,token OFFSET 0 ROWS FETCH NEXT 65537 ROWS ONLY",
                (job_id, *message_ids),
            )
        )

    def _descriptor(self, job_id):
        return self._row(
            "SELECT s.*,e.table_name AS native_table FROM relevance_vector_generations g "
            "JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest "
            "LEFT JOIN message_embedding_spaces e ON e.space_digest=s.space_digest AND e.ready_event_id IS NOT NULL "
            "WHERE g.job_id=:1",
            (job_id,),
        )

    @staticmethod
    def _projection(descriptor):
        if descriptor is None or descriptor["native_table"] is None:
            return "relevance_message_vectors", _vector_bytes
        table = table_name(space_from_row(descriptor))
        if table != descriptor["native_table"]:
            raise MessageVectorStorageError("Stored embedding space conflicts.")
        return (
            f"(SELECT m.job_id,m.message_id,m.facet_id,m.facet_digest,m.material_evidence_digest,n.vector_data "
            f'FROM relevance_message_vectors m LEFT JOIN "{table}" n ON n.artifact_digest=m.artifact_digest)',
            from_native,
        )

    def count(self, *, job_id):
        self._require_readable()
        require_page(job_id, None, 1)
        projection, _ = self._projection(self._descriptor(job_id))
        result = self._row(
            "SELECT COUNT(*) AS vector_count,COUNT(CASE WHEN v.vector_data IS NULL THEN 1 END) AS missing_payloads "
            f"FROM {projection} v "
            "JOIN relevance_vector_message_versions m ON m.message_id=v.message_id "
            "JOIN conversation_relevance_messages s ON s.message_id=m.message_id "
            "AND s.content_object_id=m.content_object_id "
            "WHERE v.job_id=:1 AND s.eligible=1",
            (job_id,),
        )
        if result["missing_payloads"]:
            raise MessageVectorStorageError("Stored vector payload is unavailable.")
        return result["vector_count"]

    def read_candidates(self, *, job_id, vector_space, candidates):
        self._require_readable()
        require_candidates(job_id, vector_space, candidates)
        if not candidates:
            return ()
        descriptor = self._descriptor(job_id)
        projection, decode_vector = self._projection(descriptor)
        if descriptor is None or space_from_row(descriptor) != vector_space:
            raise MessageVectorStorageError(
                "Exact message vector generation or space is unavailable."
            )
        markers = ",".join(":" + str(i) for i in range(2, len(candidates) + 2))
        values = self._rows(
            f"SELECT v.message_id,m.content_object_id,v.vector_data FROM {projection} v "
            "JOIN relevance_vector_message_versions m ON m.message_id=v.message_id "
            "JOIN conversation_relevance_messages s ON s.message_id=m.message_id "
            "AND s.content_object_id=m.content_object_id WHERE v.job_id=:1 AND s.eligible=1 "
            "AND v.facet_id='message.text' "
            "AND v.message_id IN (" + markers + ")",
            (job_id, *(item.message_id for item in candidates)),
        )
        terms = self._read_terms(job_id, tuple(item["message_id"] for item in values))
        values = tuple(
            {**item, "vector_data": decode_vector(item["vector_data"])} for item in values
        )
        return candidate_vectors_from_rows(candidates, vector_space, values, terms)

    def read_lexical_page(self, *, job_id, after_message_id=None, limit=32):
        self._require_readable()
        require_page(job_id, after_message_id, limit)
        descriptor = self._descriptor(job_id)
        projection, decode_vector = self._projection(descriptor)
        if descriptor is None:
            raise MessageVectorStorageError("Message vector generation is unavailable.")
        comparison = ">=" if after_message_id is None else ">"
        values = self._rows(
            "SELECT v.message_id,m.content_object_id,"
            "CASE WHEN v.vector_data IS NULL THEN 1 ELSE 0 END AS missing_payload "
            f"FROM {projection} v "
            "JOIN relevance_vector_message_versions m ON m.message_id=v.message_id "
            "JOIN conversation_relevance_messages s ON s.message_id=m.message_id "
            "AND s.content_object_id=m.content_object_id WHERE v.job_id=:1 AND s.eligible=1 "
            "AND v.facet_id='message.text' "
            "AND v.message_id"
            + comparison
            + ":2 ORDER BY v.message_id OFFSET 0 ROWS FETCH NEXT :3 ROWS ONLY",
            (job_id, after_message_id or "00000000-0000-0000-0000-000000000000", limit),
        )
        if any(item["missing_payload"] for item in values):
            raise MessageVectorStorageError("Stored vector payload is unavailable.")
        terms = self._read_terms(job_id, tuple(item["message_id"] for item in values))
        return tuple(
            lexical_document_from_row(item, terms.get(item["message_id"], ())) for item in values
        )

    def read_page(self, *, job_id, after_message_id=None, limit=32):
        self._require_readable()
        require_page(job_id, after_message_id, limit)
        descriptor = self._descriptor(job_id)
        projection, decode_vector = self._projection(descriptor)
        if descriptor is None:
            raise MessageVectorStorageError("Message vector generation is unavailable.")
        vector_space = space_from_row(descriptor)
        comparison = ">=" if after_message_id is None else ">"
        values = self._rows(
            f"SELECT v.message_id,m.content_object_id,v.vector_data FROM {projection} v "
            "JOIN relevance_vector_message_versions m ON m.message_id=v.message_id "
            "JOIN conversation_relevance_messages s ON s.message_id=m.message_id "
            "AND s.content_object_id=m.content_object_id WHERE v.job_id=:1 AND s.eligible=1 "
            "AND v.facet_id='message.text' "
            "AND v.message_id"
            + comparison
            + ":2 ORDER BY v.message_id OFFSET 0 ROWS FETCH NEXT :3 ROWS ONLY",
            (job_id, after_message_id or "00000000-0000-0000-0000-000000000000", limit),
        )
        terms = self._read_terms(job_id, tuple(item["message_id"] for item in values))
        return tuple(
            message_from_row(
                {**item, "vector_data": decode_vector(item["vector_data"])},
                vector_space,
                terms.get(item["message_id"], ()),
            )
            for item in values
        )

    def read_facet_page(self, *, job_id, after=None, limit=32):
        self._require_readable()
        require_facet_page(job_id, after, limit)
        descriptor = self._descriptor(job_id)
        projection, decode_vector = self._projection(descriptor)
        if descriptor is None:
            raise MessageVectorStorageError("Message vector generation is unavailable.")
        space = space_from_row(descriptor)
        # Oracle treats an empty string as NULL. Every admitted facet sorts after "0".
        cursor = after or ("00000000-0000-0000-0000-000000000000", "0")
        values = self._rows(
            "SELECT v.message_id,m.content_object_id,v.vector_data,v.facet_id,"
            "v.facet_digest,v.material_evidence_digest "
            f"FROM {projection} v "
            "JOIN relevance_vector_message_versions m ON m.message_id=v.message_id "
            "JOIN conversation_relevance_messages s ON s.message_id=m.message_id "
            "AND s.content_object_id=m.content_object_id WHERE v.job_id=:1 AND s.eligible=1 "
            "AND (v.message_id>:2 OR (v.message_id=:3 AND v.facet_id>:4)) "
            "ORDER BY v.message_id,v.facet_id OFFSET 0 ROWS FETCH NEXT :5 ROWS ONLY",
            (job_id, cursor[0], cursor[0], cursor[1], limit),
        )
        terms = self._read_terms(
            job_id,
            tuple(item["message_id"] for item in values if item["facet_id"] == "message.text"),
        )
        return tuple(
            message_from_row(
                {**item, "vector_data": decode_vector(item["vector_data"])},
                space,
                terms.get(item["message_id"], ()) if item["facet_id"] == "message.text" else (),
            )
            for item in values
        )

    def _row(self, statement, parameters):
        return row(self._connection, statement, parameters)

    def _rows(self, statement, parameters):
        return rows(self._connection, statement, parameters)

    def _execute(self, statement, parameters=None):
        execute(self._connection, statement, parameters)

    def _execute_many(self, statement, values):
        if values:
            # Bind native float32 vectors directly, including the maximum-width
            # batch. No intermediate JSON, LOB or model-dependent schema is used.
            with self._connection.cursor() as cursor:
                cursor.setinputsizes(
                    *(DB_TYPE_VECTOR if type(value) is array else None for value in values[0])
                )
                cursor.executemany(statement, values)

    def _atomic(self):
        return self._transactions.savepoint()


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
